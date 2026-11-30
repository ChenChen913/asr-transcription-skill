#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""media_stream.py - read only the part of a stream you asked for.

The point of this module is cost control. A one-hour talk show is ~350 MB; a
two-minute ASR window is ~1-3 MB, and a single frame is ~1 MB. Everything here
works on that budget:

  * HLS: parse the playlist, download only the segments covering [start, end),
    decrypt AES-128 when the playlist says so, then let ffmpeg decode the small
    concatenation.
  * Progressive http (mp4 / DASH m4s): hand the URL to ffmpeg with -ss/-t; the
    server answers range requests, so only the window is transferred.
  * yt-dlp-only sources: one yt-dlp call with --download-sections (still much
    cheaper than a full download), then decode.
  * Local files: straight ffmpeg.

DRM (Widevine/PlayReady/FairPlay) is out of scope and is never bypassed: the one
encryption handled here is plain AES-128 from the playlist, which is the
standard, legitimate HLS scheme. If a playlist advertises anything else the
module refuses instead of guessing.
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from adapters import base, hls, net, registry, tools  # noqa: E402

AUDIO_RATE = 16000
AUDIO_CHANNELS = 1
MAX_WINDOW_SECONDS = 1800.0
MAX_WINDOW_SEGMENTS = 600
MAX_SEGMENT_BYTES = 64 * 1024 * 1024
MAX_WINDOW_BYTES = 512 * 1024 * 1024
DEFAULT_WORKERS = 4
RW_TIMEOUT_US = "20000000"          # ffmpeg network read timeout: 20 s


class StreamError(Exception):
    pass


def _opts(opts=None):
    return registry.merge_opts(opts)


def _worker_count(opts):
    try:
        n = int(opts.get("workers") or DEFAULT_WORKERS)
    except (TypeError, ValueError):
        n = DEFAULT_WORKERS
    return max(1, min(8, n))


# ---------------------------------------------------------------- probing ---
def probe(target, opts=None):
    """Resolve a target once. Reused by every caller so metadata is consistent."""
    return registry.resolve(target, _opts(opts))


def _need_usable(info):
    if info is None:
        raise StreamError("没有探测结果")
    if not base.is_usable(info):
        raise StreamError("不可用的来源：%s" % base.summary_line(info))


# -------------------------------------------------------------- playlists ---
_PLAYLIST_CACHE = {}
_BYTES_CACHE = {}
_CACHE_LOCK = threading.Lock()


def _headers_of(playlist, extra=None):
    headers = {"User-Agent": net.DEFAULT_UA}
    for src in (playlist or {}, extra or {}):
        for key, value in (src.get("headers") or {}).items():
            headers[str(key)] = str(value)
    return headers


def fetch_playlist(url, opts=None, headers=None):
    """Fetch + parse one m3u8. Cached per process: playlists are text and small."""
    o = _opts(opts)
    with _CACHE_LOCK:
        if url in _PLAYLIST_CACHE:
            return _PLAYLIST_CACHE[url]
    text = net.get_text(url, headers=headers or {"User-Agent": net.DEFAULT_UA},
                        timeout=o["timeout"], retries=o["retries"],
                        max_bytes=4 * 1024 * 1024)
    try:
        parsed = hls.parse_m3u8(text, url)
    except hls.PlaylistError as exc:
        raise StreamError("m3u8 解析失败：%s" % exc)
    with _CACHE_LOCK:
        _PLAYLIST_CACHE[url] = parsed
    return parsed


def media_playlist(info, opts=None, want="audio"):
    """The media playlist to read, unwrapping master playlists.

    For audio-only work an EXT-X-MEDIA audio rendition is preferred: it is
    usually far smaller than the muxed video variant.
    """
    o = _opts(opts)
    playlist = info.get("playlist") or {}
    url = playlist.get("url")
    if not url or playlist.get("type") != "hls":
        raise StreamError("这个来源没有 HLS 清单，无法按分片读取")
    headers = _headers_of(playlist)
    parsed = fetch_playlist(url, o, headers)
    if not hls.is_master(parsed):
        return parsed, url, headers
    variant = hls.select_variant(parsed, prefer_height=None,
                                 max_height=o.get("max_height"))
    if want == "audio":
        rend = hls.audio_rendition_for(parsed, variant)
        if rend and rend.get("url"):
            return (fetch_playlist(rend["url"], o, headers), rend["url"], headers)
    if variant and variant.get("url"):
        return fetch_playlist(variant["url"], o, headers), variant["url"], headers
    raise StreamError("master 清单里没有可读取的流")


def _get_bytes(url, opts, headers, byte_range=None, max_bytes=MAX_SEGMENT_BYTES):
    key = (url, byte_range)
    with _CACHE_LOCK:
        if key in _BYTES_CACHE:
            return _BYTES_CACHE[key]
    hdrs = dict(headers or {})
    if byte_range:
        offset, length = byte_range
        hdrs["Range"] = "bytes=%d-%d" % (offset, offset + int(length) - 1)
    try:
        res = net.request(url, headers=hdrs, timeout=opts["timeout"],
                          retries=opts["retries"], max_bytes=max_bytes)
    except (net.HttpError, net.FetchError) as exc:
        raise StreamError("下载失败 %s: %s" % (url[:90], base.redact(str(exc), 160)))
    data = res["body"]
    with _CACHE_LOCK:
        if byte_range and len(_BYTES_CACHE) > 64:
            _BYTES_CACHE.clear()
        _BYTES_CACHE[key] = data
    return data


def _key_bytes(uri, opts, headers):
    if not uri:
        raise StreamError("AES-128 播放列表没有给出 key URI")
    if uri.startswith("data:"):
        import base64
        return base64.b64decode(uri.split(",", 1)[1])
    return _get_bytes(uri, opts, headers, max_bytes=4096)


def _segment_bytes(seg, opts, headers):
    data = _get_bytes(seg["url"], opts, headers, byte_range=seg.get("range"))
    key = seg.get("key")
    if key:
        method = (key.get("method") or "NONE").upper()
        if method == "NONE":
            return data
        if method != "AES-128":
            raise StreamError("不支持的分片加密方式 %s（DRM 不在本工具范围）" % method)
        key_bytes = _key_bytes(key.get("uri"), opts, headers)
        iv = hls.iv_for_segment(key, seg)
        try:
            return hls.decrypt_segment(data, key_bytes, iv)
        except Exception as exc:      # noqa: BLE001
            raise StreamError("分片解密失败（key/iv 不匹配）：%s" % exc)
    return data


# ------------------------------------------------------ timeline helpers ---
def _map_key(seg):
    """Identity of the EXT-X-MAP that applies to a segment (None for TS)."""
    mp = seg.get("map") or {}
    url = mp.get("url")
    if not url:
        return None
    rng = mp.get("range")
    return (url, tuple(rng) if rng else None)


def _merge_intervals(intervals, eps=1e-3):
    """Sort + merge overlapping/touching [start, end) intervals."""
    out = []
    for s, e in sorted((float(s), float(e)) for s, e in intervals if float(e) - float(s) > eps):
        if out and s <= out[-1][1] + eps:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [[round(s, 3), round(e, 3)] for s, e in out]


def _spans_text(spans, limit=4):
    parts = ["%.1f-%.1f s" % (s, e) for s, e in list(spans)[:limit]]
    if len(spans) > limit:
        parts.append("等 %d 段" % len(spans))
    return "、".join(parts)


def _complement_intervals(covered, start, end, eps=1e-3):
    """Parts of [start, end) not covered by any decoded interval."""
    out = []
    t = float(start)
    for s, e in _merge_intervals(covered):
        s, e = max(float(start), s), min(float(end), e)
        if e <= t + eps:
            continue
        if s > t + eps:
            out.append([round(t, 3), round(s, 3)])
        t = max(t, e)
    if float(end) > t + eps:
        out.append([round(t, 3), round(float(end), 3)])
    return out

# ------------------------------------------------------------ hls window ---
def _fetch_maps(segs, opts, headers):
    """Fetch every distinct EXT-X-MAP once. Returns (bytes, errors) by key."""
    keys = []
    for seg in segs:
        key = _map_key(seg)
        if key and key not in keys:
            keys.append(key)
    data, errors = {}, {}
    for key in keys:
        url, rng = key
        try:
            data[key] = _get_bytes(url, opts, headers, byte_range=rng)
        except StreamError as exc:
            errors[key] = str(exc)
    return data, errors


def _hls_window(parsed, start, end, opts, headers, tmpdir):
    """Download the segments of [start, end) and group them into decodable runs.

    A run is one contiguous stretch of successfully downloaded segments. It is
    broken by a missing segment, an EXT-X-DISCONTINUITY, a changed EXT-X-MAP or
    a hole in the playlist timeline. The caller must decode every run on its
    own and place it at its playlist start: concatenating the readable pieces
    into one file saves a warning but silently compresses the timeline.
    """
    window = hls.segments_in_window(parsed, start, end)
    segs = window["segments"]
    if not segs:
        raise StreamError("时间段 %.1f-%.1f 没有对应分片（总时长 %.1f s）"
                          % (start, end, parsed.get("duration") or 0))
    if len(segs) > MAX_WINDOW_SEGMENTS:
        raise StreamError("窗口包含 %d 个分片，超过单次上限 %d；请缩小时间段"
                          % (len(segs), MAX_WINDOW_SEGMENTS))
    map_data, map_errors = _fetch_maps(segs, opts, headers)

    def load(seg):
        key = _map_key(seg)
        if key and key in map_errors:
            return seg, None, "初始化分片不可用：%s" % map_errors[key]
        try:
            return seg, _segment_bytes(seg, opts, headers), None
        except StreamError as exc:
            return seg, None, str(exc)

    results = [None] * len(segs)
    workers = _worker_count(opts)
    with __import__("concurrent.futures", fromlist=["ThreadPoolExecutor"]) \
            .ThreadPoolExecutor(max_workers=workers) as pool:
        for idx, (seg, data, err) in enumerate(pool.map(load, segs)):
            results[idx] = (seg, data, err)

    good = [(seg, data) for seg, data, err in results if data is not None]
    missing = [{"start": seg["start"], "end": seg["end"], "seq": seg.get("seq"),
                "error": err}
               for seg, data, err in results if data is None]
    if not good:
        first_err = missing[0]["error"] if missing else "未知错误"
        raise StreamError("窗口内分片全部下载失败：%s" % first_err)

    runs = []
    cur = None
    prev_end = None
    for seg, data in good:
        key = _map_key(seg)
        if cur is not None:
            gap = prev_end is None or seg["start"] > prev_end + 1e-6
            if gap or seg.get("discontinuity") or key != cur["map_key"]:
                cur = None
        if cur is None:
            cur = {"segments": [], "start": seg["start"], "end": seg["end"],
                   "map_key": key,
                   "discontinuity_before": bool(seg.get("discontinuity"))}
            runs.append(cur)
        cur["segments"].append((seg, data))
        cur["end"] = seg["end"]
        prev_end = seg["end"]

    total = 0
    parts = []
    for idx, run in enumerate(runs):
        map_bytes = map_data.get(run["map_key"], b"") if run["map_key"] else b""
        suffix = ".mp4" if map_bytes else ".ts"
        path = os.path.join(tmpdir, "hls_part%02d%s" % (idx, suffix))
        with open(path, "wb") as fh:
            if map_bytes:
                fh.write(map_bytes)
            for _seg, data in run["segments"]:
                fh.write(data)
        size = os.path.getsize(path)
        total += size
        if total > MAX_WINDOW_BYTES:
            raise StreamError("窗口体积超过 %d MB 上限"
                              % (MAX_WINDOW_BYTES // (1 << 20)))
        parts.append({"path": path, "start": run["start"], "end": run["end"],
                      "segments": len(run["segments"]),
                      "has_map": bool(map_bytes), "suffix": suffix,
                      "bytes": size,
                      "discontinuity_before": bool(run["discontinuity_before"])})

    warnings = []
    missing_intervals = _merge_intervals([(m["start"], m["end"]) for m in missing])
    if missing:
        lost = sum(e - s for s, e in missing_intervals)
        warnings.append("%d 个分片缺失（共 %.1f s）：%s；这些位置以静音占位，"
                        "时间轴仍按原片对齐，该窗口不完整"
                        % (len(missing), lost, _spans_text(missing_intervals)))
    disc_positions = [s["start"] for s in segs if s.get("discontinuity")]
    if disc_positions:
        warnings.append("窗口跨越 %d 处 EXT-X-DISCONTINUITY（首个在 %.1f s）；"
                        "已按段隔离解码，时间轴取自播放列表而非媒体 PTS"
                        % (len(disc_positions), disc_positions[0]))
    if len(map_data) > 1:
        warnings.append("窗口内 EXT-X-MAP 变更 %d 次，已按初始化段隔离解码"
                        % (len(map_data) - 1))
    return {
        "parts": parts,
        "covered_start": good[0][0]["start"],
        "covered_end": good[-1][0]["end"],
        "segments": len(good), "missing_segments": len(missing),
        "missing": missing, "missing_intervals": missing_intervals,
        "bytes": total, "warnings": warnings,
        "has_map": bool(map_data),
        "discontinuity_crossed": bool(disc_positions),
        "gap_note": ("缺失 %.1f-%.1f s" % (missing[0]["start"], missing[0]["end"]))
                    if missing else None,
    }


# ------------------------------------------------------------ ffmpeg i/o ---
def _ffmpeg(opts):
    exe = tools.find_ffmpeg(opts.get("ffmpeg"))
    if not exe:
        raise StreamError("找不到 ffmpeg：请安装后加入 PATH，或用 --ffmpeg 指定")
    return exe


def _run_ffmpeg(cmd, timeout):
    try:
        tools.run(cmd, timeout=timeout)
    except tools.ToolError as exc:
        tail = str(exc)
        raise StreamError("ffmpeg 处理失败：%s" % base.redact(tail, 240))


def _decode_to_wav(source, out_wav, opts, start=0.0, duration=None,
                   headers=None, is_url=False, timeout=None,
                   seek_after_input=False):
    """Decode a local path or http(s) URL into 16 kHz mono PCM WAV.

    seek_after_input matters for concatenated HLS windows: a TS segment keeps
    its original PTS (a window at 54 s starts at PTS 54), so an input-side
    -ss 11 seeks to timestamp 11 which is before the stream start and ffmpeg
    errors out. Output-side seeking stays in the file's own timeline.
    """
    ffmpeg = _ffmpeg(opts)
    cmd = [ffmpeg, "-hide_banner", "-v", "error", "-y"]
    if is_url:
        cmd += ["-rw_timeout", RW_TIMEOUT_US]
        # ffmpeg does not read HTTPS_PROXY. Measured 2026-11-30: the YouTube and
        # X manifests answered in ~1.5 s through the proxy and timed out when
        # ffmpeg connected directly, and the error was the useless "Output file
        # does not contain any stream". Pass the proxy through explicitly.
        proxy = opts.get("proxy")
        if proxy:
            cmd += ["-http_proxy", proxy]
        if headers:
            lines = "".join("%s: %s\r\n" % (k, v) for k, v in headers.items())
            cmd += ["-headers", lines]
    if not seek_after_input:
        cmd += ["-ss", "%.3f" % max(0.0, float(start))]
    cmd += ["-i", source]
    if seek_after_input:
        cmd += ["-ss", "%.3f" % max(0.0, float(start))]
    if duration:
        cmd += ["-t", "%.3f" % float(duration)]
    cmd += ["-vn", "-ac", str(AUDIO_CHANNELS), "-ar", str(AUDIO_RATE),
            "-c:a", "pcm_s16le", "-f", "wav", out_wav]
    budget = timeout if timeout else 120 + int((duration or 60) * 2)
    _run_ffmpeg(cmd, min(budget, 1800))
    if not os.path.isfile(out_wav) or os.path.getsize(out_wav) <= 44:
        raise StreamError("ffmpeg 没有产出有效 WAV")


def decode_file(path, out_wav, opts=None, start=0.0, duration=None):
    """Public helper: decode a LOCAL media file (any container ffmpeg reads)
    into a 16 kHz mono WAV. Used by transcribe.py so a video can be handed
    to it directly instead of going through batch_transcribe.py first."""
    if not os.path.isfile(path):
        raise StreamError("本地文件不存在：%s" % path)
    _decode_to_wav(path, out_wav, _opts(opts), start=start, duration=duration)


def _decode_parts_to_window(parts, start, end, opts, tmpdir, out_wav):
    """Decode each contiguous run and lay it back onto the requested timeline.

    Parts are decoded one by one (each run starts its own PTS/discontinuity/map
    domain) and copied into a silent buffer at its playlist position. A run that
    fails to decode leaves silence at its place instead of pulling the following
    audio earlier; every written interval is reported so the caller can mark the
    window incomplete and unreliable.
    """
    want = max(0.0, float(end) - float(start))
    total_frames = int(round(want * AUDIO_RATE))
    buf = bytearray(total_frames * 2)
    decoded, problems, issues = [], [], []
    for idx, part in enumerate(parts):
        ov_s = max(float(start), float(part["start"]))
        ov_e = min(float(end), float(part["end"]))
        if ov_e - ov_s <= 0.01:
            continue
        part_wav = os.path.join(tmpdir, "hls_dec%02d.wav" % idx)
        expect = int(round((ov_e - ov_s) * AUDIO_RATE))
        trim = max(0.0, ov_s - float(part["start"]))
        try:
            _decode_to_wav(part["path"], part_wav, opts, start=trim,
                           duration=ov_e - ov_s, seek_after_input=True)
            with wave.open(part_wav, "rb") as wf:
                channels = wf.getnchannels()
                width = wf.getsampwidth()
                rate = wf.getframerate()
                pcm = wf.readframes(wf.getnframes())
        except Exception as exc:  # noqa: BLE001 - report one run, keep others
            problems.append({"start": round(ov_s, 3), "end": round(ov_e, 3),
                             "error": base.redact(str(exc), 160)})
            continue
        if (channels, width, rate) != (AUDIO_CHANNELS, 2, AUDIO_RATE):
            problems.append({"start": round(ov_s, 3), "end": round(ov_e, 3),
                             "error": "解码结果不是 16 kHz 单声道 16 bit："
                                      "%d ch/%d bit/%d Hz"
                                      % (channels, width * 8, rate)})
            continue
        frames = len(pcm) // 2
        if abs(frames - expect) > AUDIO_RATE * 0.25:
            issues.append("%.1f-%.1f s 解码出 %.2f s，期望 %.2f s"
                          % (ov_s, ov_e, frames / float(AUDIO_RATE),
                             expect / float(AUDIO_RATE)))
        keep = min(frames, expect)
        dest_frame = max(0, int(round((ov_s - float(start)) * AUDIO_RATE)))
        keep = min(keep, max(0, total_frames - dest_frame))
        if keep <= 0:
            continue
        dest = dest_frame * 2
        buf[dest:dest + keep * 2] = pcm[:keep * 2]
        wrote_start = float(start) + dest_frame / float(AUDIO_RATE)
        wrote_end = float(start) + (dest_frame + keep) / float(AUDIO_RATE)
        # Encoder delay / rounding can shave a few milliseconds off an edge;
        # that is not a hole. Snap to the requested overlap when it is tiny.
        if ov_s - wrote_start <= 0.1:
            wrote_start = ov_s
        if ov_e - wrote_end <= 0.1:
            wrote_end = ov_e
        decoded.append([round(wrote_start, 3), round(wrote_end, 3)])
    if not decoded:
        detail = problems[0]["error"] if problems else "没有可解码的连续区间"
        raise StreamError("窗口内音频无法解码：%s" % detail)
    with wave.open(out_wav, "wb") as wf:
        wf.setnchannels(AUDIO_CHANNELS)
        wf.setsampwidth(2)
        wf.setframerate(AUDIO_RATE)
        wf.writeframes(bytes(buf))
    return decoded, problems, issues


def _ffmpeg_http_audio(url, headers, start, end, out_wav, opts, tmpdir):
    part = os.path.join(tmpdir, "http.wav")
    _decode_to_wav(url, part, opts, start=0.0, is_url=True, headers=headers,
                   timeout=90 + int((end - start) * 3))
    # ffmpeg already seeks with -ss before -i when called through _decode_to_wav
    os.replace(part, out_wav)


def _ytdlp_audio_window(info, start, end, out_wav, opts, tmpdir):
    exe = shutil.which("yt-dlp") or shutil.which("yt-dlp.exe")
    if not exe:
        raise StreamError("这个来源需要 yt-dlp 取流，但命令行 yt-dlp 不可用")
    url = (info.get("playlist") or {}).get("url") or info.get("url")
    tmpl = os.path.join(tmpdir, "section.%(ext)s")
    cmd = [exe, "-f", "bestaudio/best", "--no-playlist", "--no-warnings",
           "--no-progress", "--no-cache-dir", "-o", tmpl,
           "--socket-timeout", str(int(opts.get("timeout") or 20)),
           "--download-sections", "*%g-%g" % (start, end)]
    if opts.get("cookies"):
        cmd[1:1] = ["--cookies", opts["cookies"]]
    elif opts.get("cookies_from_browser"):
        cmd[1:1] = ["--cookies-from-browser", str(opts["cookies_from_browser"])]
    cmd.append(url)
    try:
        tools.run(cmd, timeout=120 + int((end - start) * 4))
    except tools.ToolError as exc:
        raise StreamError("yt-dlp 取窗口失败：%s" % base.redact(str(exc), 240))
    files = [os.path.join(tmpdir, n) for n in os.listdir(tmpdir) if n.startswith("section.")]
    if not files:
        raise StreamError("yt-dlp 没有产出文件")
    source = max(files, key=os.path.getsize)
    part = os.path.join(tmpdir, "section.wav")
    _decode_to_wav(source, part, opts, start=0.0, timeout=300)
    os.replace(part, out_wav)


# ------------------------------------------------------------------ audio ---
def _route(info, opts, want="audio"):
    playlist = info.get("playlist") or {}
    if info.get("adapter") == "local" or info.get("source_type") == base.SOURCE_LOCAL:
        return "local"
    if playlist.get("type") == "hls" and playlist.get("url"):
        # YouTube hands out HLS variants that are video-only (format 616 and
        # friends). Reading the playlist then yields a 6 MB video segment with
        # no audio track, and ffmpeg says "Output file does not contain any
        # stream". When the adapter found no audio-bearing HLS but did find an
        # audio-only progressive URL, take that one instead.
        extra = (info.get("extra") or {}).get("ytdlp") or {}
        if (want == "audio" and extra.get("direct_audio")
                and not extra.get("windowable_audio")):
            return "http"
        return "hls"
    extra = (info.get("extra") or {}).get("ytdlp") or {}
    if want == "audio":
        if extra.get("direct_audio") or extra.get("direct_video"):
            return "http"
    else:
        if extra.get("direct_video") or extra.get("direct_audio"):
            return "http"
    if playlist.get("type") in ("http", "direct", "dash") and playlist.get("url"):
        return "http"
    return "ytdlp"


def _direct_entry(info, want):
    extra = (info.get("extra") or {}).get("ytdlp") or {}
    if want == "audio":
        return extra.get("direct_audio") or extra.get("direct_video")
    return extra.get("direct_video") or extra.get("direct_audio")


def fetch_audio(info, start=0.0, end=None, out_wav=None, opts=None):
    """Extract [start, end) as 16 kHz mono WAV. Returns a provenance dict."""
    o = _opts(opts)
    _need_usable(info)
    info = base.normalize(info)
    started = time.time()
    duration = info.get("duration")
    start = max(0.0, float(start or 0.0))
    if end is None:
        end = duration if duration else start + 300.0
    end = float(end)
    if duration:
        end = min(end, float(duration))
    if end - start <= 0.2:
        raise StreamError("请求的时间段太短或超出视频长度（%.2f-%.2f）" % (start, end))
    if end - start > MAX_WINDOW_SECONDS:
        raise StreamError("单次窗口 %.0f s 超过上限 %.0f s；请分段处理"
                          % (end - start, MAX_WINDOW_SECONDS))
    if not out_wav:
        raise StreamError("缺少输出路径")
    out_dir = os.path.dirname(os.path.abspath(out_wav)) or "."
    os.makedirs(out_dir, exist_ok=True)
    route = _route(info, o, "audio")
    tmpdir = tempfile.mkdtemp(prefix="asr_window_")
    warnings = []
    result = {"method": route, "requested_start": round(start, 3),
              "requested_end": round(end, 3), "warnings": warnings}
    try:
        if route == "local":
            source = ((info.get("extra") or {}).get("path")
                      or (info.get("playlist") or {}).get("url"))
            if not source or not os.path.isfile(source):
                raise StreamError("本地文件不存在：%s" % source)
            part = os.path.join(tmpdir, "local.wav")
            _decode_to_wav(source, part, o, start=start, duration=end - start)
            result.update(covered_start=start, covered_end=end, segments=None,
                          missing_segments=0)
        elif route == "hls":
            parsed, used_url, headers = media_playlist(info, o, want="audio")
            window = _hls_window(parsed, start, end, o, headers, tmpdir)
            warnings.extend(window["warnings"])
            part = os.path.join(tmpdir, "hls.wav")
            # Decode each contiguous run separately and place it back on the
            # playlist timeline; holes stay silent. Concatenating the readable
            # segments and claiming one offset is what silently moved every
            # later sentence earlier after a failed middle segment.
            decoded, problems, issue_list = _decode_parts_to_window(
                window["parts"], start, end, o, tmpdir, part)
            for prob in problems:
                warnings.append("连续区间 %.1f-%.1f s 解码失败：%s"
                                % (prob["start"], prob["end"], prob["error"]))
            audio_intervals = _merge_intervals(decoded)
            missing_intervals = _complement_intervals(decoded, start, end)
            audio_seconds = round(sum(e - s for s, e in audio_intervals), 3)
            issues = list(issue_list)
            if problems:
                issues.append("%d 个连续区间解码失败" % len(problems))
            timeline = {
                "placement": "playlist",
                "reliable": not issues,
                "incomplete": bool(missing_intervals),
                "requested": [round(start, 3), round(end, 3)],
                "missing_intervals": missing_intervals,
                "audio_intervals": audio_intervals,
                "audio_seconds": audio_seconds,
                "missing_segments": window["missing_segments"],
                "discontinuity_crossed": window["discontinuity_crossed"],
                "issues": issues,
            }
            result.update(covered_start=start, covered_end=end,
                          segments=window["segments"],
                          missing_segments=window["missing_segments"],
                          missing_intervals=missing_intervals,
                          incomplete=bool(missing_intervals),
                          audio_intervals=audio_intervals,
                          audio_seconds=audio_seconds,
                          window_seconds=round(end - start, 3),
                          timeline=timeline,
                          missing_fragments=window["missing"][:100],
                          missing_fragments_truncated=
                          window["missing_segments"] > 100,
                          bytes=window["bytes"], playlist_url=used_url,
                          segment_start=window["covered_start"],
                          segment_end=window["covered_end"])
            if missing_intervals:
                warnings.append("窗口不完整：%.1f s 以静音占位（缺失 %s），"
                                "时间轴仍按原片对齐"
                                % (round(end - start - audio_seconds, 3),
                                   _spans_text(missing_intervals)))
            if not timeline["reliable"]:
                warnings.append("时间轴不可靠：%s" % "；".join(issues))
        elif route == "http":
            entry = _direct_entry(info, "audio") or {
                "url": (info.get("playlist") or {}).get("url"), "http_headers": {}}
            url = entry.get("url")
            if not url:
                raise StreamError("没有可用的直链")
            headers = {"User-Agent": net.DEFAULT_UA}
            headers.update(entry.get("http_headers") or {})
            part = os.path.join(tmpdir, "http.wav")
            _decode_to_wav(url, part, o, start=start, duration=end - start,
                           headers=headers, is_url=True,
                           timeout=120 + int((end - start) * 3))
            result.update(covered_start=start, covered_end=end, segments=None,
                          missing_segments=0, direct_url=url)
        else:
            part = os.path.join(tmpdir, "ytdlp.wav")
            _ytdlp_audio_window(info, start, end, part, o, tmpdir)
            result.update(covered_start=start, covered_end=end, segments=None,
                          missing_segments=0,
                          method="ytdlp-section")
        os.replace(part, out_wav)
    except Exception:
        try:
            if os.path.isfile(out_wav) and os.path.getsize(out_wav) == 0:
                os.remove(out_wav)
        except OSError:
            pass
        raise
    finally:
        if not o.get("keep_temp"):
            shutil.rmtree(tmpdir, ignore_errors=True)
        else:
            warnings.append("临时目录保留：%s" % tmpdir)
    result.setdefault("incomplete", False)
    result.setdefault("missing_intervals", [])
    result.setdefault("timeline", {
        "placement": result.get("method") or "unknown",
        "reliable": True,
        "incomplete": False,
        "requested": [round(start, 3), round(end, 3)],
        "missing_intervals": [],
        "audio_intervals": [[round(start, 3), round(end, 3)]],
        "audio_seconds": round(end - start, 3),
        "issues": [],
    })
    result["wav"] = os.path.abspath(out_wav)
    result["bytes"] = os.path.getsize(out_wav)
    result["elapsed"] = round(time.time() - started, 2)
    result["covered"] = round(result.get("covered_end", end) -
                              result.get("covered_start", start), 3)
    return result


# ----------------------------------------------------------------- frames ---
def _write_jpg(source, out_jpg, opts, ts_offset=0.0, width=960, duration=1.0,
               seek_after_input=False, headers=None, is_url=False):
    ffmpeg = _ffmpeg(opts)
    cmd = [ffmpeg, "-hide_banner", "-v", "error", "-y"]
    if is_url:
        cmd += ["-rw_timeout", RW_TIMEOUT_US]
        # ffmpeg does not read HTTPS_PROXY. Measured 2026-11-30: the YouTube and
        # X manifests answered in ~1.5 s through the proxy and timed out when
        # ffmpeg connected directly, and the error was the useless "Output file
        # does not contain any stream". Pass the proxy through explicitly.
        proxy = opts.get("proxy")
        if proxy:
            cmd += ["-http_proxy", proxy]
        if headers:
            lines = "".join("%s: %s\r\n" % (k, v) for k, v in headers.items())
            cmd += ["-headers", lines]
    if not seek_after_input:
        cmd += ["-ss", "%.3f" % max(0.0, ts_offset)]
    cmd += ["-i", source]
    if seek_after_input:
        cmd += ["-ss", "%.3f" % max(0.0, ts_offset)]
    cmd += ["-frames:v", "1", "-update", "1", "-q:v", "2"]
    if width:
        cmd += ["-vf", "scale=%d:-2" % int(width)]
    cmd += [out_jpg]
    _run_ffmpeg(cmd, 90 + int(duration * 5))
    if not os.path.isfile(out_jpg) or os.path.getsize(out_jpg) == 0:
        raise StreamError("没有抽到画面（时间点可能超出范围）")


def fetch_frame(info, ts, out_jpg, opts=None, width=960):
    """Grab one frame at ts (seconds). Returns provenance dict."""
    o = _opts(opts)
    _need_usable(info)
    info = base.normalize(info)
    ts = max(0.0, float(ts))
    duration = info.get("duration")
    if duration and ts >= float(duration):
        raise StreamError("时间点 %.1f s 超过视频长度 %.1f s" % (ts, float(duration)))
    out_dir = os.path.dirname(os.path.abspath(out_jpg)) or "."
    os.makedirs(out_dir, exist_ok=True)
    route = _route(info, o, "video")
    tmpdir = tempfile.mkdtemp(prefix="asr_frame_")
    warnings = []
    result = {"method": route, "time": round(ts, 3), "warnings": warnings}
    try:
        if route == "local":
            source = ((info.get("extra") or {}).get("path")
                      or (info.get("playlist") or {}).get("url"))
            if not (info.get("video_streams") or []):
                raise StreamError("这是音频文件，没有画面可抽")
            try:
                _write_jpg(source, out_jpg, o, ts_offset=ts, width=width)
            except StreamError:
                _write_jpg(source, out_jpg, o, ts_offset=ts, width=width,
                           seek_after_input=True)
        elif route == "hls":
            parsed, used_url, headers = media_playlist(info, o, want="video")
            window = _hls_window(parsed, ts, ts + 1.0, o, headers, tmpdir)
            warnings.extend(window["warnings"])
            part = next((p for p in window["parts"]
                         if p["start"] - 1e-6 <= ts < p["end"]), None)
            if part is None:
                # Never cut a neighbouring run and pretend it is this moment.
                raise StreamError(
                    "时间点 %.2f s 所在分片下载失败，无法可靠抽帧"
                    "（缺失 %s；不取相邻分片画面冒充）"
                    % (ts, _spans_text(window["missing_intervals"])))
            _write_jpg(part["path"], out_jpg, o,
                       ts_offset=ts - part["start"], width=width,
                       seek_after_input=True)
            result.update(segment_start=part["start"],
                          segment_end=part["end"],
                          segment_count=part["segments"],
                          missing_segments=window["missing_segments"],
                          missing_intervals=window["missing_intervals"])
            if window["missing_intervals"]:
                warnings.append("窗口含缺失分片（%s），本次取帧来自 %.1f s 所在分片"
                                % (_spans_text(window["missing_intervals"]),
                                   part["start"]))
        else:
            entry = None
            if route == "http":
                entry = _direct_entry(info, "video")
            if entry and entry.get("url"):
                headers = {"User-Agent": net.DEFAULT_UA}
                headers.update(entry.get("http_headers") or {})
                _write_jpg(entry["url"], out_jpg, o, ts_offset=ts, width=width,
                           headers=headers, is_url=True)
            else:
                section = os.path.join(tmpdir, "frame.wav")
                _ytdlp_audio_window(info, ts, ts + 2.0, section, o, tmpdir)
                raise StreamError("该来源只能按段下载，抽帧请先用 yt-dlp 下载片段")
        result["path"] = os.path.abspath(out_jpg)
        result["bytes"] = os.path.getsize(out_jpg)
    finally:
        if not o.get("keep_temp"):
            shutil.rmtree(tmpdir, ignore_errors=True)
    return result


# ------------------------------------------------------------------- list ---
def list_report(info, opts=None):
    """Everything a human needs to decide what to read next."""
    o = _opts(opts)
    info = base.normalize(info)
    rows = {
        "status": info.get("status"), "platform": info.get("platform"),
        "title": info.get("title"), "duration": info.get("duration"),
        "playlist": info.get("playlist"), "formats": info.get("formats") or [],
        "video_streams": info.get("video_streams") or [],
        "audio_streams": info.get("audio_streams") or [],
        "subtitles": info.get("subtitles") or [],
        "route": None, "variants": [], "segments": None, "notes": [],
    }
    try:
        rows["route"] = _route(info, o, "audio")
    except StreamError:
        rows["route"] = None
    playlist = info.get("playlist") or {}
    if playlist.get("type") == "hls" and playlist.get("url"):
        try:
            parsed = fetch_playlist(playlist["url"], o, _headers_of(playlist))
            rows["variants"] = parsed.get("variants") or []
            if hls.is_master(parsed):
                sub, _url, _h = media_playlist(info, o, want="audio")
                rows["segments"] = len(sub.get("segments") or [])
                rows["notes"].append("master 清单：%d 个清晰度，按需选择"
                                     % len(parsed.get("variants") or []))
            else:
                rows["segments"] = len(parsed.get("segments") or [])
        except StreamError as exc:
            rows["notes"].append("清单读取失败：%s" % exc)
    elif rows["route"] == "http":
        entry = _direct_entry(info, "audio")
        if entry:
            rows["notes"].append("直链可用 ffmpeg 按时间段取流（Range 请求）")
    elif rows["route"] == "ytdlp":
        rows["notes"].append("没有可窗口的 HLS/直链：窗口转录需 yt-dlp 按段下载")
    return rows


def describe(info, opts=None):
    report = list_report(info, opts)
    lines = [base.summary_line(info)]
    if report.get("route"):
        lines.append("读取路线：%s" % report["route"])
    dur = info.get("duration")
    if dur:
        lines.append("时长：%s（%.2f s）" % (base.hms(dur), float(dur)))
    pl = info.get("playlist") or {}
    if pl:
        lines.append("清单：type=%s master=%s segments=%s encrypted=%s" % (
            pl.get("type"), pl.get("master"), report.get("segments"),
            pl.get("encrypted")))
    if report.get("variants"):
        for v in report["variants"][:8]:
            lines.append("  清晰度：%s" % hls.variant_label(v))
    for kind in ("video_streams", "audio_streams"):
        for s in (report.get(kind) or [])[:5]:
            bits = [str(s.get("format_id") or "-")]
            for key in ("ext", "protocol", "resolution", "height", "tbr",
                        "acodec", "vcodec"):
                if s.get(key) not in (None, ""):
                    bits.append("%s=%s" % (key, s[key]))
            lines.append("  %s: %s" % ("视频" if kind == "video_streams" else "音频",
                                       " ".join(bits)))
    if report.get("subtitles"):
        lines.append("字幕：%d 条（%s）" % (
            len(report["subtitles"]), ", ".join(
                "%s/%s" % (s.get("lang"), s.get("kind")) for s in report["subtitles"][:6])))
    for note in report.get("notes") or []:
        lines.append("提示：" + note)
    return "\n".join(lines)


# -------------------------------------------------------------------- cli ---
def build_parser():
    p = argparse.ArgumentParser(
        description="按需读取在线流/本地媒体的片段：列流、取音频窗口、抽一帧")
    p.add_argument("target", help="URL 或本地文件")
    p.add_argument("--list", action="store_true", help="只列流和读取路线")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.add_argument("--audio", metavar="OUT.wav", help="把窗口音频导出为 16k 单声道 WAV")
    p.add_argument("--start", type=float, default=0.0, help="窗口起点秒")
    p.add_argument("--end", type=float, default=None, help="窗口终点秒")
    p.add_argument("--probe-json", metavar="PATH", help="把探测到的 MediaInfo 写到文件")
    p.add_argument("--prefer-height", type=int, default=None)
    p.add_argument("--max-height", type=int, default=None)
    p.add_argument("--defn", choices=["sd", "hd", "shd", "fhd", "uhd"], default=None)
    p.add_argument("--cookies")
    p.add_argument("--cookies-from-browser")
    p.add_argument("--timeout", type=float, default=None)
    p.add_argument("--workers", type=int, default=None, help="分片并发数（默认 4，上限 8）")
    p.add_argument("--proxy", default=None,
                   help="ffmpeg 用的 HTTP 代理；默认取 HTTPS_PROXY/HTTP_PROXY/ALL_PROXY")
    p.add_argument("--no-proxy", action="store_true",
                   help="即使环境变量里有代理也不传给 ffmpeg（本地/内网源用）")
    p.add_argument("--keep-temp", action="store_true", help="保留临时目录（排障用）")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    opts = registry.default_opts()
    for key, value in (("prefer_height", args.prefer_height),
                       ("max_height", args.max_height),
                       ("defn", args.defn), ("cookies", args.cookies),
                       ("cookies_from_browser", args.cookies_from_browser),
                       ("workers", args.workers)):
        if value is not None:
            opts[key] = value
    if args.timeout:
        opts["timeout"] = args.timeout
    if args.no_proxy:
        opts["proxy"] = ""
    elif args.proxy:
        opts["proxy"] = args.proxy
    if args.keep_temp:
        opts["keep_temp"] = True
    opts["ffmpeg"] = tools.find_ffmpeg()
    opts["ffprobe"] = tools.find_ffprobe()
    try:
        info = probe(args.target, opts)
    except Exception as exc:      # noqa: BLE001
        print("探测失败：%s" % base.redact(str(exc), 300), file=sys.stderr)
        return 2
    if args.probe_json:
        with open(args.probe_json, "w", encoding="utf-8") as fh:
            json.dump(info, fh, ensure_ascii=False, indent=2)
    if args.audio:
        if not base.is_usable(info):
            print("不可用：%s" % base.summary_line(info), file=sys.stderr)
            return 1
        try:
            out = fetch_audio(info, args.start, args.end, args.audio, opts)
        except StreamError as exc:
            print("取窗口音频失败：%s" % base.redact(str(exc), 400), file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
        else:
            print("已写入 %s（%.1f-%.1f s，%s，%d 字节，%.1f s）" % (
                out["wav"], out["covered_start"], out["covered_end"],
                out["method"], out["bytes"], out["elapsed"]))
            for w in out["warnings"]:
                print("提示：" + w)
        return 0
    if args.list:
        if args.json:
            print(json.dumps(list_report(info, opts), ensure_ascii=False,
                             indent=2, default=str))
        else:
            print(describe(info, opts))
        return 0 if base.is_usable(info) else 1
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        print(describe(info, opts))
    return 0 if base.is_usable(info) else 1


if __name__ == "__main__":
    sys.exit(main())

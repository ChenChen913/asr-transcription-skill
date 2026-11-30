# -*- coding: utf-8 -*-
"""Direct media URLs: .m3u8 / .mpd / .mp4 and friends.

These are the "someone pasted a stream URL" inputs. No platform logic applies, so
this adapter is also the fallback that keeps working when every extractor breaks.

HLS is parsed (windowed access needs the segment index). DASH is NOT parsed: the
spec is large, ffmpeg/yt-dlp already implement it well, and a half-correct parser
here would be worse than none - so we hand the URL over and only probe metadata.
"""
import re

from . import base, hls, net, tools

PLATFORM = "direct"
LABEL = "直链 / HLS / DASH"
ADAPTER_ID = "direct"

DIRECT_EXTS = ("m3u8", "mpd", "mp4", "m4v", "mov", "mkv", "webm", "flv", "ts",
               "mp3", "m4a", "aac", "ogg", "opus", "wav", "flac", "3gp")
EXT_RE = re.compile(r"\.(" + "|".join(DIRECT_EXTS) + r")(?:$|[?#&])", re.I)


def matches(target):
    if not isinstance(target, str) or not net.looks_like_url(target):
        return False
    return bool(EXT_RE.search(target.strip()))


def _ext_of(url):
    m = EXT_RE.search(url)
    return m.group(1).lower() if m else ""


def _probe_ffprobe(url, opts, warnings):
    if opts.get("no_network"):
        return {}
    try:
        return tools.ffprobe_json(url, opts.get("ffprobe"), timeout=40,
                                  extra=["-rw_timeout", "20000000"])
    except tools.ToolError as exc:
        warnings.append("ffprobe 无法读取该直链（不影响 ffmpeg 直接下载）: %s"
                        % base.redact(str(exc), 160))
        return {}


def _streams_from_ffprobe(meta):
    video, audio = [], []
    for st in meta.get("streams") or []:
        kind = st.get("codec_type")
        if kind == "video":
            video.append({"index": st.get("index"), "codec": st.get("codec_name"),
                          "width": st.get("width"), "height": st.get("height"),
                          "protocol": "http"})
        elif kind == "audio":
            audio.append({"index": st.get("index"), "codec": st.get("codec_name"),
                          "channels": st.get("channels"),
                          "sample_rate": st.get("sample_rate"),
                          "protocol": "http"})
    return video, audio


def probe(target, opts=None):
    opts = opts or {}
    url = target.strip()
    ext = _ext_of(url)
    warnings = []
    title = url.split("/")[-1].split("?")[0] or url
    if ext == "m3u8":
        return _probe_hls(url, opts, warnings, title)
    if ext == "mpd":
        meta = _probe_ffprobe(url, opts, warnings)
        fmt = meta.get("format") or {}
        video, audio = _streams_from_ffprobe(meta)
        warnings.append("DASH 清单不做自研解析：取流交给 ffmpeg / yt-dlp")
        return base.media_info(
            platform=PLATFORM, platform_label=LABEL, adapter=ADAPTER_ID,
            source_type=base.SOURCE_URL, url=url, title=title,
            duration=(float(fmt["duration"]) if fmt.get("duration") else None),
            formats=[{"format_id": "dash", "ext": "mpd", "protocol": "dash"}],
            video_streams=video, audio_streams=audio, status=base.STATUS_PARTIAL,
            warnings=warnings,
            playlist={"type": "dash", "url": url},
            extra={"direct_url": url, "container": fmt.get("format_name")})
    meta = _probe_ffprobe(url, opts, warnings)
    fmt = meta.get("format") or {}
    video, audio = _streams_from_ffprobe(meta)
    try:
        hr = net.head(url, timeout=opts.get("timeout", 15))
        ctype = hr["headers"].get("content-type")
        clen = hr["headers"].get("content-length")
        size = int(clen) if clen and clen.isdigit() else None
    except Exception as exc:      # noqa: BLE001 - HEAD is a nicety
        ctype, size = None, None
        warnings.append("HEAD 失败: %s" % base.redact(str(exc), 120))
    return base.media_info(
        platform=PLATFORM, platform_label=LABEL, adapter=ADAPTER_ID,
        source_type=base.SOURCE_URL, url=url, title=title,
        duration=(float(fmt["duration"]) if fmt.get("duration") else None),
        formats=[{"format_id": "direct", "ext": ext, "protocol": "http",
                  "note": ctype, "size": size}],
        video_streams=video, audio_streams=audio,
        status=base.STATUS_OK if (video or audio or fmt) else base.STATUS_PARTIAL,
        warnings=warnings, playlist={"type": "http", "url": url},
        extra={"direct_url": url, "container": fmt.get("format_name"),
               "content_type": ctype, "size_bytes": size})


def _probe_hls(url, opts, warnings, title):
    try:
        text = net.get_text(url, headers={"User-Agent": net.MOBILE_UA},
                            timeout=opts.get("timeout", net.DEFAULT_TIMEOUT))
        parsed = hls.parse_m3u8(text, url)
    except (net.HttpError, net.FetchError, hls.PlaylistError) as exc:
        return base.media_info(
            platform=PLATFORM, platform_label=LABEL, adapter=ADAPTER_ID,
            source_type=base.SOURCE_URL, url=url, title=title,
            status=base.STATUS_ERROR,
            error="m3u8 读取失败: %s" % base.redact(str(exc), 200))
    variants = parsed.get("variants") or []
    media = parsed
    if hls.is_master(parsed):
        pick = hls.select_variant(parsed, prefer_height=opts.get("prefer_height"),
                                  max_height=opts.get("max_height"))
        if pick and not opts.get("no_network"):
            try:
                sub = net.get_text(pick["url"], headers={"User-Agent": net.MOBILE_UA},
                                   timeout=opts.get("timeout", net.DEFAULT_TIMEOUT))
                media = hls.parse_m3u8(sub, pick["url"])
            except Exception as exc:      # noqa: BLE001
                warnings.append("选中清晰度的子清单读取失败: %s"
                                % base.redact(str(exc), 120))
    warnings.extend(parsed.get("warnings") or [])
    if parsed.get("encrypted"):
        warnings.append("播放列表含 AES-128 加密分片；解密密钥在清单里给出")
    duration = media.get("duration") or parsed.get("duration")
    formats = []
    for v in variants or ([{"url": url, "bandwidth": None,
                            "width": None, "height": None}]
                          if not variants else []):
        formats.append({"format_id": "hls", "ext": "m3u8", "protocol": "hls",
                        "width": v.get("width"), "height": v.get("height"),
                        "tbr": (int(v["bandwidth"] // 1000) if v.get("bandwidth") else None),
                        "note": hls.variant_label(v)})
    video_streams = [{"format_id": "hls", "codec": v.get("codecs"),
                      "width": v.get("width"), "height": v.get("height"),
                      "protocol": "hls"} for v in variants]
    audio_renditions = [r for r in (parsed.get("renditions") or [])
                        if r.get("type") == "AUDIO"]
    audio_streams = [{"format_id": "hls-audio-%d" % i,
                      "group_id": r.get("group_id"), "language": r.get("language"),
                      "name": r.get("name"), "protocol": "hls",
                      "url": r.get("url")}
                     for i, r in enumerate(audio_renditions)]
    playlist = {"type": "hls", "url": url, "master": hls.is_master(parsed),
                "segment_count": len(media.get("segments") or []),
                "encrypted": bool(parsed.get("encrypted")),
                "duration": duration}
    return base.media_info(
        platform=PLATFORM, platform_label=LABEL, adapter=ADAPTER_ID,
        source_type=base.SOURCE_URL, url=url, title=title, duration=duration,
        formats=formats, video_streams=video_streams,
        audio_streams=audio_streams, status=base.STATUS_OK,
        warnings=warnings, playlist=playlist,
        extra={"direct_url": url, "variants": variants,
               "media_sequence": media.get("media_sequence"),
               "endlist": media.get("endlist")})

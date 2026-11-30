#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline unit tests for scripts/media_stream.py (no network, no ffmpeg).

HTTP, segment downloads and ffmpeg decoding are monkeypatched, so these tests
exercise routing, windowing, provenance and failure isolation only.

Run: python tests/run_stream_unit.py
"""
import contextlib
import os
import re
import struct
import sys
import tempfile
import wave
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for p in (ROOT, os.path.join(ROOT, "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import adapters.base as base
import adapters.hls as hls
import adapters.net as net
import media_stream as ms

PASS = 0
FAILS = []


def check(cond, msg):
    global PASS
    if cond:
        PASS += 1
    else:
        FAILS.append(msg)


def eq(got, want, label):
    check(got == want, "%s\n    got:  %r\n    want: %r" % (label, got, want))


def raises(fn, exc, label, contains=None):
    try:
        fn()
    except exc as got:
        if contains is not None and contains not in str(got):
            check(False, "%s: message %r does not contain %r"
                  % (label, str(got), contains))
        else:
            check(True, label)
        return
    except Exception as other:  # noqa: BLE001
        check(False, "%s raised %r instead of %r" % (label, other, exc))
        return
    check(False, "%s did not raise" % label)


MEDIA = """#EXTM3U
#EXT-X-VERSION:3
#EXT-X-TARGETDURATION:10
#EXT-X-MEDIA-SEQUENCE:100
#EXTINF:4.0,
seg100.ts
#EXTINF:6.0,
seg101.ts
#EXT-X-MAP:URI="init.mp4"
#EXTINF:5.0,
seg102.m4s
"""

MASTER = """#EXTM3U
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud",NAME="\u4e2d\u6587",LANGUAGE="zh",URI="audio/zh.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=1200000,RESOLUTION=1280x720,AUDIO="aud"
v720/index.m3u8
"""


def make_info(**kw):
    data = {"platform": "test", "platform_label": "Test", "adapter": "ytdlp",
            "source_type": base.SOURCE_URL, "url": "https://e/x",
            "status": base.STATUS_OK, "duration": 100.0}
    data.update(kw)
    return base.media_info(**data)


def local_info(path, duration=12.0):
    return base.media_info(platform="local", platform_label="\u672c\u5730",
                           adapter="local", source_type=base.SOURCE_LOCAL,
                           status=base.STATUS_OK, duration=duration,
                           playlist={"type": "file", "url": path},
                           extra={"path": path})


def fake_decode_factory(store):
    def fake_decode(source, out_wav, opts, start=0.0, duration=None,
                    headers=None, is_url=False, timeout=None,
                    seek_after_input=False):
        store.append({"source": source, "start": start, "duration": duration,
                      "is_url": is_url, "seek_after_input": seek_after_input})
        with open(out_wav, "wb") as fh:
            fh.write(b"RIFF" + b"\x00" * 60)
    return fake_decode


TIMELINE_DURS = [4.0, 6.0, 5.0, 3.0, 7.0, 5.0]  # starts 0,4,10,15,18,25


def playlist(durs, seq=100, discontinuity_at=(), maps=None):
    lines = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:10",
             "#EXT-X-MEDIA-SEQUENCE:%d" % seq]
    for i, dur in enumerate(durs):
        if i in discontinuity_at:
            lines.append("#EXT-X-DISCONTINUITY")
        if maps and i in maps:
            lines.append('#EXT-X-MAP:URI="%s"' % maps[i])
        lines.append("#EXTINF:%.1f," % float(dur))
        lines.append("seg%d.ts" % (seq + i))
    return "\n".join(lines) + "\n"


def segment_marker(seg):
    return b"SEG%07.3f_%05.1f" % (float(seg["start"]), float(seg["dur"]))


def fake_decode_timeline(calls, fail_parts=(), shave=None):
    """Decode mock that turns SEG markers into constant-amplitude PCM.

    A frame written at second t carries int(segment_start)+1 of the segment
    that covers t (0 = silence), so the final WAV reveals where each piece of
    audio was actually placed on the playlist timeline.
    """
    fail_parts = set(fail_parts)
    shave = shave or {}

    def fake(source, out_wav, opts, start=0.0, duration=None,
             headers=None, is_url=False, timeout=None,
             seek_after_input=False):
        with open(source, "rb") as fh:
            data = fh.read()
        marks = [(float(a), float(b)) for a, b in
                 re.findall(rb"SEG([0-9.]+)_([0-9.]+)", data)]
        if not marks:
            raise RuntimeError("no segment markers")
        part_start = marks[0][0]
        calls.append({"source": source, "start": start,
                      "duration": duration, "part_start": part_start,
                      "seek_after_input": seek_after_input})
        if part_start in fail_parts:
            raise RuntimeError("decode boom at %.1f" % part_start)
        span = float(duration or 0.0)
        if part_start in shave:
            span = max(0.0, span - shave[part_start])
        frames = int(round(span * ms.AUDIO_RATE))
        pcm = bytearray()
        for i in range(frames):
            t = part_start + float(start) + i / float(ms.AUDIO_RATE)
            val = 0
            for seg_start, seg_dur in marks:
                if seg_start - 1e-6 <= t < seg_start + seg_dur - 1e-6:
                    val = int(round(seg_start)) + 1
                    break
            pcm += struct.pack("<h", val)
        with wave.open(out_wav, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(ms.AUDIO_RATE)
            wf.writeframes(bytes(pcm))

    return fake


def hls_patches(parsed, decode, failures=(), get_bytes=None):
    """Patch an HLS fetch: playlist, segment download and ffmpeg decode."""
    failures = set(failures)

    def fake_seg(seg, opts, headers):
        if float(seg["start"]) in failures:
            raise ms.StreamError("boom")
        return segment_marker(seg)

    stack = contextlib.ExitStack()
    stack.enter_context(mock.patch.object(
        ms, "media_playlist",
        lambda info, opts, want="audio":
        (parsed, "https://h/p/media.m3u8", {"User-Agent": "u"})))
    stack.enter_context(mock.patch.object(ms, "_segment_bytes", fake_seg))
    stack.enter_context(mock.patch.object(ms, "_decode_to_wav", decode))
    if get_bytes is not None:
        stack.enter_context(mock.patch.object(ms, "_get_bytes", get_bytes))
    return stack


def wav_frames(path):
    with wave.open(path, "rb") as wf:
        return wf.getnframes()


def wav_samples(path):
    with wave.open(path, "rb") as wf:
        return struct.unpack("<%dh" % wf.getnframes(),
                             wf.readframes(wf.getnframes()))


def sample_at(samples, wav_start, t):
    return samples[int(round((t - wav_start) * ms.AUDIO_RATE))]


def fake_window_factory(tmpdir, parts=((54.0, 78.0),), missing_intervals=()):
    def fake_window(parsed, start, end, opts, headers, _tmpdir):
        made = []
        for i, (p_start, p_end) in enumerate(parts):
            path = os.path.join(tmpdir, "win%d.ts" % i)
            with open(path, "wb") as fh:
                fh.write(b"0" * 4096)
            made.append({"path": path, "start": p_start, "end": p_end,
                         "segments": 1, "has_map": False, "suffix": ".ts",
                         "bytes": 4096, "discontinuity_before": False})
        return {"parts": made,
                "covered_start": made[0]["start"],
                "covered_end": max(p["end"] for p in made),
                "segments": len(made), "missing_segments": 0,
                "missing": [], "missing_intervals":
                [list(x) for x in missing_intervals],
                "bytes": 4096 * len(made), "warnings": [],
                "has_map": False, "discontinuity_crossed": False,
                "gap_note": None}
    return fake_window


def test_helpers():
    eq(ms._worker_count({"workers": 0}), 4, "worker count 0 falls back to default")
    eq(ms._worker_count({"workers": 3}), 3, "worker count explicit")
    eq(ms._worker_count({"workers": 99}), 8, "worker count ceiling 8")
    eq(ms._worker_count({"workers": "bad"}), 4, "worker count fallback")
    eq(ms._worker_count({}), 4, "worker count default")

    opts = ms._opts({"timeout": 7.5})
    eq(opts["timeout"], 7.5, "_opts merges overrides")
    check(opts.get("retries", 0) >= 0, "_opts keeps retries")

    headers = ms._headers_of({"headers": {"Referer": "https://r/"}},
                             {"headers": {"X-Extra": "1"}})
    eq(headers["User-Agent"], net.DEFAULT_UA, "default UA header")
    eq(headers["Referer"], "https://r/", "playlist headers merged")
    eq(headers["X-Extra"], "1", "extra headers merged")

    info_audio = make_info(extra={"ytdlp": {
        "direct_audio": {"url": "https://a/audio.m4a"},
        "direct_video": {"url": "https://a/video.mp4"}}})
    eq(ms._direct_entry(info_audio, "audio")["url"], "https://a/audio.m4a",
       "direct audio preferred for audio")
    eq(ms._direct_entry(info_audio, "video")["url"], "https://a/video.mp4",
       "direct video preferred for video")
    eq(ms._direct_entry(make_info(), "audio"), None, "no direct entry")


def test_route():
    eq(ms._route(local_info("C:/x.mp4"), {}, "audio"), "local", "route local")
    eq(ms._route(make_info(playlist={"type": "hls",
                                     "url": "https://h/m.m3u8"}), {}, "audio"),
       "hls", "route hls")
    http_audio = make_info(extra={"ytdlp": {"direct_audio": {"url": "https://a/a.m4a"}}})
    eq(ms._route(http_audio, {}, "audio"), "http", "route http direct audio")
    http_video = make_info(extra={"ytdlp": {"direct_video": {"url": "https://a/v.mp4"}}})
    eq(ms._route(http_video, {}, "video"), "http", "route http direct video")
    eq(ms._route(make_info(playlist={"type": "ytdlp"}), {}, "audio"), "ytdlp",
       "route ytdlp fallback")
    eq(ms._route(make_info(playlist={"type": "http", "url": "https://a/x.mp4"}),
                 {}, "audio"), "http", "route playlist http")


def test_need_usable():
    raises(lambda: ms._need_usable(None), ms.StreamError, "no probe result rejected")
    bad = base.media_info(platform="x", status=base.STATUS_UNSUPPORTED)
    raises(lambda: ms._need_usable(bad), ms.StreamError,
           "unusable source rejected", contains="\u4e0d\u53ef\u7528")
    try:
        ms._need_usable(local_info("C:/x.mp4"))
        check(True, "usable source passes")
    except Exception:  # noqa: BLE001
        check(False, "usable source passes")


def test_fetch_audio_validation(tmpdir):
    fd, path = tempfile.mkstemp(suffix=".mp4", dir=tmpdir)
    os.close(fd)
    wav = os.path.join(tmpdir, "out.wav")
    raises(lambda: ms.fetch_audio(make_info(status=base.STATUS_UNSUPPORTED),
                                 start=0, end=10, out_wav=wav),
           ms.StreamError, "fetch_audio rejects unusable info")
    raises(lambda: ms.fetch_audio(local_info(path), start=10, end=10.1,
                                 out_wav=wav),
           ms.StreamError, "fetch_audio rejects tiny window", contains="\u592a\u77ed")
    raises(lambda: ms.fetch_audio(local_info(path, duration=3000), start=0,
                                 end=ms.MAX_WINDOW_SECONDS + 1, out_wav=wav),
           ms.StreamError, "fetch_audio rejects oversized window",
           contains="\u4e0a\u9650")
    raises(lambda: ms.fetch_audio(local_info(path), start=0, end=10, out_wav=None),
           ms.StreamError, "fetch_audio requires out_wav")


def test_fetch_audio_local(tmpdir):
    fd, path = tempfile.mkstemp(suffix=".mp4", dir=tmpdir)
    os.close(fd)
    wav = os.path.join(tmpdir, "local.wav")
    store = []
    ok = local_info(path, duration=12.0)
    with mock.patch.object(ms, "_decode_to_wav", fake_decode_factory(store)):
        got = ms.fetch_audio(ok, start=2.0, end=7.0, out_wav=wav)
    eq(got["method"], "local", "local fetch method")
    eq((got["covered_start"], got["covered_end"]), (2.0, 7.0),
       "local fetch covered span")
    eq(store[0]["duration"], 5.0, "local decode duration")
    check(os.path.isfile(wav) and got["bytes"] == 64, "local fetch wrote wav")
    eq(got["segments"], None, "local fetch has no segments")
    eq(got["missing_segments"], 0, "local fetch reports no missing segments")

    # unknown duration / long request is clamped by --end
    store2 = []
    with mock.patch.object(ms, "_decode_to_wav", fake_decode_factory(store2)):
        got2 = ms.fetch_audio(local_info(path, duration=30.0), start=20, end=60,
                              out_wav=os.path.join(tmpdir, "clamp.wav"))
    eq(got2["requested_end"], 30.0, "requested end clamped to duration")
    eq(store2[0]["duration"], 10.0, "clamped decode duration")


def test_fetch_audio_hls(tmpdir):
    parsed = hls.parse_m3u8(playlist(TIMELINE_DURS),
                           "https://h/p/media.m3u8")
    info = make_info(playlist={"type": "hls", "url": "https://h/master.m3u8"})
    wav = os.path.join(tmpdir, "hls_all.wav")
    calls = []
    with hls_patches(parsed, fake_decode_timeline(calls)):
        got = ms.fetch_audio(info, start=5.0, end=23.0, out_wav=wav)
    eq(got["method"], "hls", "hls fetch method")
    eq((got["covered_start"], got["covered_end"]), (5.0, 23.0),
       "hls covered span is the requested span")
    eq(got["missing_intervals"], [], "clean window has no holes")
    eq(got["incomplete"], False, "clean window is complete")
    eq(got["missing_segments"], 0, "clean window has no missing segments")
    eq(got["timeline"]["placement"], "playlist", "timeline placed by playlist")
    eq(got["timeline"]["reliable"], True, "clean window timeline reliable")
    eq(got["timeline"]["incomplete"], False, "clean window timeline complete")
    eq(got["timeline"]["requested"], [5.0, 23.0], "timeline records request")
    eq(got["timeline"]["audio_intervals"], [[5.0, 23.0]],
       "single contiguous run covers the request")
    eq(got["timeline"]["audio_seconds"], 18.0, "audio seconds = window")
    eq(got["audio_seconds"], 18.0, "audio seconds mirrored")
    eq(got["window_seconds"], 18.0, "window seconds recorded")
    eq(len(calls), 1, "one contiguous run decodes once")
    eq(calls[0]["start"], 1.0, "run is trimmed from its playlist start")
    eq(calls[0]["duration"], 18.0, "run decode duration matches overlap")
    eq(calls[0]["seek_after_input"], True, "run decode seeks after input")
    eq(wav_frames(wav), 18 * ms.AUDIO_RATE,
       "WAV keeps exactly the requested length")
    pcm = wav_samples(wav)
    eq(sample_at(pcm, 5.0, 5.5), 5, "first sample comes from segment 4-10")
    eq(sample_at(pcm, 5.0, 9.9), 5, "segment before the cut is not shifted")
    eq(sample_at(pcm, 5.0, 10.5), 11, "second segment starts at its own time")
    eq(sample_at(pcm, 5.0, 16.0), 16, "third segment starts at its own time")
    eq(sample_at(pcm, 5.0, 22.9), 19, "last segment placed correctly")


def test_hls_timeline_missing(tmpdir):
    parsed = hls.parse_m3u8(playlist(TIMELINE_DURS),
                           "https://h/p/media.m3u8")
    info = make_info(playlist={"type": "hls", "url": "https://h/master.m3u8"})

    # a failed middle segment must become silence, not move later audio earlier
    wav = os.path.join(tmpdir, "hls_mid.wav")
    calls = []
    with hls_patches(parsed, fake_decode_timeline(calls), failures={10.0}):
        got = ms.fetch_audio(info, start=5.0, end=23.0, out_wav=wav)
    eq(got["missing_intervals"], [[10.0, 15.0]], "middle hole interval reported")
    eq(got["incomplete"], True, "window with a hole is incomplete")
    eq(got["timeline"]["incomplete"], True, "timeline flags the hole")
    eq(got["timeline"]["reliable"], True,
       "download holes are known; decode itself is reliable")
    eq(got["audio_seconds"], 13.0, "audio seconds exclude the hole")
    eq(got["missing_fragments"][0]["start"], 10.0,
       "missing fragment records its start")
    eq(got["missing_fragments"][0]["end"], 15.0,
       "missing fragment records its end")
    eq(got["missing_fragments_truncated"], False, "fragment list not truncated")
    eq([c["start"] for c in calls], [1.0, 0.0],
       "both surviving runs are decoded separately")
    eq([c["duration"] for c in calls], [5.0, 8.0],
       "each run decodes exactly its own overlap")
    eq(wav_frames(wav), 18 * ms.AUDIO_RATE, "hole does not shrink the WAV")
    pcm = wav_samples(wav)
    eq(sample_at(pcm, 5.0, 5.5), 5, "audio before the hole kept")
    eq(sample_at(pcm, 5.0, 9.9), 5, "audio just before the hole kept")
    eq(sample_at(pcm, 5.0, 10.2), 0, "hole starts on time (no early shift)")
    eq(sample_at(pcm, 5.0, 14.9), 0, "hole stays silent to its end")
    eq(sample_at(pcm, 5.0, 15.2), 16, "audio after the hole is not shifted early")
    eq(sample_at(pcm, 5.0, 22.9), 19, "tail of the window placed correctly")

    # missing first segment: the front is silent, the rest stays put
    wav2 = os.path.join(tmpdir, "hls_first.wav")
    calls2 = []
    with hls_patches(parsed, fake_decode_timeline(calls2), failures={0.0}):
        got2 = ms.fetch_audio(info, start=0.0, end=12.0, out_wav=wav2)
    eq(got2["missing_intervals"], [[0.0, 4.0]], "leading hole interval")
    eq([c["duration"] for c in calls2], [8.0],
       "leading hole: the surviving run is decoded once")
    pcm2 = wav_samples(wav2)
    eq(sample_at(pcm2, 0.0, 1.0), 0, "leading hole is silent")
    eq(sample_at(pcm2, 0.0, 3.9), 0, "leading hole ends where expected")
    eq(sample_at(pcm2, 0.0, 4.5), 5, "first surviving segment keeps its time")
    eq(sample_at(pcm2, 0.0, 10.5), 11, "later segment keeps its time")

    # missing last segment: trailing silence, no tail shift
    wav3 = os.path.join(tmpdir, "hls_last.wav")
    calls3 = []
    with hls_patches(parsed, fake_decode_timeline(calls3), failures={25.0}):
        got3 = ms.fetch_audio(info, start=18.5, end=30.0, out_wav=wav3)
    eq(got3["missing_intervals"], [[25.0, 30.0]], "trailing hole interval")
    eq([c["duration"] for c in calls3], [6.5],
       "trailing hole decoded once for the readable run")
    pcm3 = wav_samples(wav3)
    eq(sample_at(pcm3, 18.5, 19.0), 19, "audio before trailing hole kept")
    eq(sample_at(pcm3, 18.5, 24.9), 19, "audio up to trailing hole kept")
    eq(sample_at(pcm3, 18.5, 26.0), 0, "trailing hole is silent")

    # two consecutive failed segments: one bigger hole
    wav4 = os.path.join(tmpdir, "hls_consec.wav")
    calls4 = []
    with hls_patches(parsed, fake_decode_timeline(calls4), failures={4.0, 10.0}):
        got4 = ms.fetch_audio(info, start=2.0, end=22.0, out_wav=wav4)
    eq(got4["missing_intervals"], [[4.0, 15.0]], "consecutive holes merged")
    eq(len(calls4), 2, "surviving runs on each side of the hole decoded separately")
    eq([c["duration"] for c in calls4], [2.0, 7.0],
       "each surviving run decodes exactly its own overlap")
    pcm4 = wav_samples(wav4)
    eq(sample_at(pcm4, 2.0, 3.0), 1, "early audio kept")
    eq(sample_at(pcm4, 2.0, 4.5), 0, "merged hole silent")
    eq(sample_at(pcm4, 2.0, 10.5), 0, "merged hole silent to its end")
    eq(sample_at(pcm4, 2.0, 15.5), 16, "audio after merged hole not shifted")
    eq(sample_at(pcm4, 2.0, 21.9), 19, "tail placed correctly")


def test_hls_timeline_discontinuity_and_map(tmpdir):
    info = make_info(playlist={"type": "hls", "url": "https://h/master.m3u8"})

    parsed = hls.parse_m3u8(playlist(TIMELINE_DURS, discontinuity_at={4}),
                           "https://h/p/disc.m3u8")
    wav = os.path.join(tmpdir, "hls_disc.wav")
    calls = []
    with hls_patches(parsed, fake_decode_timeline(calls)):
        got = ms.fetch_audio(info, start=5.0, end=23.0, out_wav=wav)
    eq(got["timeline"]["discontinuity_crossed"], True,
       "discontinuity crossing recorded")
    check(any("DISCONTINUITY" in w for w in got["warnings"]),
          "discontinuity crossing warned")
    eq(len(calls), 2, "discontinuity splits decoding into two runs")
    eq([c["start"] for c in calls], [1.0, 0.0],
       "each side of the discontinuity is trimmed from its own start")
    eq([c["duration"] for c in calls], [13.0, 5.0],
       "each side decodes its own overlap")
    pcm = wav_samples(wav)
    eq(sample_at(pcm, 5.0, 17.9), 16, "audio before discontinuity kept")
    eq(sample_at(pcm, 5.0, 18.1), 19, "audio after discontinuity keeps its time")
    eq(wav_frames(wav), 18 * ms.AUDIO_RATE, "discontinuity does not change length")

    parsed_map = hls.parse_m3u8(playlist(TIMELINE_DURS, maps={2: "init.mp4"}),
                                "https://h/p/map.m3u8")
    wav2 = os.path.join(tmpdir, "hls_map.wav")
    calls2 = []

    def init_get(url, opts, headers, byte_range=None, max_bytes=None):
        return b"INITMAP"

    with hls_patches(parsed_map, fake_decode_timeline(calls2),
                     get_bytes=init_get):
        got2 = ms.fetch_audio(info, start=5.0, end=23.0, out_wav=wav2)
    eq(len(calls2), 2, "map change splits decoding into two runs")
    eq([c["part_start"] for c in calls2], [4.0, 10.0],
       "map change starts a fresh run")
    pcm2 = wav_samples(wav2)
    eq(sample_at(pcm2, 5.0, 10.5), 11, "audio across map change placed correctly")
    eq(sample_at(pcm2, 5.0, 22.9), 19, "mp4 run tail placed correctly")


def test_hls_decode_isolation(tmpdir):
    parsed = hls.parse_m3u8(playlist(TIMELINE_DURS),
                           "https://h/p/media.m3u8")
    info = make_info(playlist={"type": "hls", "url": "https://h/master.m3u8"})

    # one run fails to decode: its place stays silent, later audio does not move
    wav = os.path.join(tmpdir, "hls_decode_fail.wav")
    calls = []
    with hls_patches(parsed, fake_decode_timeline(calls, fail_parts={15.0}),
                     failures={10.0}):
        got = ms.fetch_audio(info, start=5.0, end=23.0, out_wav=wav)
    eq(got["audio_seconds"], 5.0, "only the decoded run counts as audio")
    eq(got["missing_intervals"], [[10.0, 23.0]],
       "undecodable run reported as a hole")
    eq(got["timeline"]["reliable"], False,
       "undecodable run marks the timeline unreliable")
    check(any("解码失败" in w for w in got["warnings"]),
          "decode failure warned")
    eq(wav_frames(wav), 18 * ms.AUDIO_RATE, "WAV stays full length")
    pcm = wav_samples(wav)
    eq(sample_at(pcm, 5.0, 5.5), 5, "decoded run kept")
    eq(sample_at(pcm, 5.0, 10.5), 0, "failed run silent, not shifted")
    eq(sample_at(pcm, 5.0, 20.0), 0, "failed run silent tail")

    # every run failing means there is nothing usable to return
    with hls_patches(parsed, fake_decode_timeline([], fail_parts={4.0, 15.0}),
                     failures={10.0}):
        raises(lambda: ms.fetch_audio(info, start=5.0, end=23.0,
                                     out_wav=os.path.join(tmpdir, "dead.wav")),
               ms.StreamError, "all runs undecodable raises",
               contains="无法解码")

    # a run that decodes short makes the window incomplete and unreliable
    wav2 = os.path.join(tmpdir, "hls_short.wav")
    with hls_patches(parsed, fake_decode_timeline([], shave={4.0: 1.0})):
        got2 = ms.fetch_audio(info, start=5.0, end=23.0, out_wav=wav2)
    eq(got2["timeline"]["audio_intervals"], [[5.0, 22.0]],
       "short decode reported on its real interval")
    eq(got2["missing_intervals"], [[22.0, 23.0]],
       "short decode leaves a reported hole")
    eq(got2["timeline"]["reliable"], False,
       "duration mismatch marks timeline unreliable")
    check(any("解码出" in i for i in got2["timeline"]["issues"]),
          "duration mismatch explained")


def test_fetch_audio_http_and_ytdlp(tmpdir):
    store = []
    http_info = make_info(playlist={"type": "ytdlp"},
                          extra={"ytdlp": {"direct_audio": {
                              "url": "https://a/a.m4a",
                              "http_headers": {"Referer": "https://r/"}}}})
    with mock.patch.object(ms, "_decode_to_wav", fake_decode_factory(store)):
        got = ms.fetch_audio(http_info, start=5.0, end=15.0,
                             out_wav=os.path.join(tmpdir, "http.wav"))
    eq(got["method"], "http", "http fetch method")
    eq(got["direct_url"], "https://a/a.m4a", "http direct url recorded")
    eq((got["covered_start"], got["covered_end"]), (5.0, 15.0), "http covered span")
    eq(store[0]["is_url"], True, "http decode reads a URL")
    eq(store[0]["duration"], 10.0, "http decode duration")

    called = {}

    def fake_ytdlp(info, start, end, out_wav, opts, tmpdir2):
        called["args"] = (start, end)
        with open(out_wav, "wb") as fh:
            fh.write(b"RIFF" + b"\x00" * 20)

    ytdlp_info = make_info(playlist={"type": "ytdlp"}, duration=300.0)
    with mock.patch.object(ms, "_ytdlp_audio_window", fake_ytdlp):
        got2 = ms.fetch_audio(ytdlp_info, start=100.0, end=110.0,
                              out_wav=os.path.join(tmpdir, "section.wav"))
    eq(got2["method"], "ytdlp-section", "ytdlp fallback method")
    eq(called["args"], (100.0, 110.0), "ytdlp fallback passes the section")
    eq(got2["bytes"], 24, "ytdlp fallback bytes")

    # a decoder failure must not leave a half-written output behind
    def broken_decode(source, out_wav, opts, **kw):
        with open(out_wav, "wb"):
            pass
        raise RuntimeError("boom")

    out = os.path.join(tmpdir, "broken.wav")
    fd, broken_src = tempfile.mkstemp(suffix=".mp4", dir=tmpdir)
    os.close(fd)
    with mock.patch.object(ms, "_decode_to_wav", broken_decode):
        try:
            ms.fetch_audio(local_info(broken_src), start=0, end=5, out_wav=out)
        except RuntimeError:
            pass
    check(not os.path.exists(out), "failed decode leaves no output file")


def test_hls_window(tmpdir):
    parsed = hls.parse_m3u8(MEDIA, "https://h/p/media.m3u8")
    opts = ms._opts()

    def fake_get(url, opts, headers, byte_range=None, max_bytes=None):
        if url.endswith("init.mp4"):
            return b"INIT"
        return b"S" * 1000

    with mock.patch.object(ms, "_get_bytes", fake_get):
        win = ms._hls_window(parsed, 4.5, 12.0, opts, {}, tmpdir)
    eq(win["segments"], 2, "window includes two segments")
    eq(win["missing_segments"], 0, "window has no missing segments")
    eq((win["covered_start"], win["covered_end"]), (4.0, 15.0),
       "window covered span follows segments")
    eq(len(win["parts"]), 2, "ts run and fmp4 run are separate parts")
    eq(win["parts"][0]["has_map"], False, "first part is plain ts")
    eq(win["parts"][1]["has_map"], True, "second part carries init segment")
    eq(win["parts"][1]["suffix"], ".mp4", "fmp4 part gets .mp4 suffix")
    eq(os.path.getsize(win["parts"][0]["path"]), 1000,
       "first part = its segments only")
    eq(os.path.getsize(win["parts"][1]["path"]), 1004,
       "second part = init + its segments")
    eq(win["has_map"], True, "window saw an init segment")
    eq(win["missing"], [], "no missing fragments")
    eq(win["missing_intervals"], [], "no missing intervals")
    eq(win["discontinuity_crossed"], False, "no discontinuity crossed")
    eq(win["warnings"], [], "clean window has no warnings")

    def flaky_get(url, opts, headers, byte_range=None, max_bytes=None):
        if "seg101" in url:
            raise ms.StreamError("boom")
        if url.endswith("init.mp4"):
            return b"INIT"
        return b"S" * 1000

    with mock.patch.object(ms, "_get_bytes", flaky_get):
        win2 = ms._hls_window(parsed, 4.5, 12.0, opts, {}, tmpdir)
    eq(win2["missing_segments"], 1, "missing segment counted")
    eq(win2["segments"], 1, "readable segments kept")
    eq(win2["missing"][0]["start"], 4.0, "missing fragment start recorded")
    eq(win2["missing"][0]["end"], 10.0, "missing fragment end recorded")
    eq(win2["missing_intervals"], [[4.0, 10.0]], "missing interval merged")
    eq(len(win2["warnings"]), 1, "missing segment warned, not silent")
    eq(win2["covered_start"], 10.0, "coverage shrinks to readable part")
    eq(len(win2["parts"]), 1, "only the readable run is written")

    def dead_get(url, opts, headers, byte_range=None, max_bytes=None):
        raise ms.StreamError("down")

    with mock.patch.object(ms, "_get_bytes", dead_get):
        # window 0-4 has no EXT-X-MAP, so this only exercises the segments
        raises(lambda: ms._hls_window(parsed, 0.0, 4.0, opts, {}, tmpdir),
               ms.StreamError, "all-segments-failed window raises",
               contains="全部下载失败")

    segs = [{"url": "https://h/s%d.ts" % i, "dur": 1.0, "seq": i,
             "start": float(i), "end": float(i + 1), "range": None,
             "map": None, "key": None, "discontinuity": False}
            for i in range(601)]
    big = {"type": "media", "duration": 700.0, "segments": segs}

    def no_network(*a, **kw):
        raise AssertionError("segment download must not start past the guard")

    with mock.patch.object(ms, "_get_bytes", no_network):
        raises(lambda: ms._hls_window(big, 0.0, 700.0, opts, {}, tmpdir),
               ms.StreamError, "too many segments raises", contains="超过")

    # EXT-X-DISCONTINUITY must split the window into independently decodable parts
    disc = hls.parse_m3u8(playlist(TIMELINE_DURS, discontinuity_at={4}),
                          "https://h/p/disc.m3u8")
    with mock.patch.object(ms, "_segment_bytes",
                           lambda seg, o, h: segment_marker(seg)):
        wd = ms._hls_window(disc, 5.0, 23.0, opts, {}, tmpdir)
    eq(len(wd["parts"]), 2, "discontinuity splits the window into two parts")
    eq(wd["parts"][1]["discontinuity_before"], True,
       "second part is marked as starting after a discontinuity")
    eq(wd["discontinuity_crossed"], True,
       "window knows it crosses a discontinuity")
    check(any("DISCONTINUITY" in w for w in wd["warnings"]),
          "discontinuity crossing warned")

    # an EXT-X-MAP change must split the window too (fMP4 init segment per run)
    parsed_map = hls.parse_m3u8(
        playlist(TIMELINE_DURS, maps={2: "https://h/init.mp4"}),
        "https://h/p/map.m3u8")

    def map_get(url, opts, headers, byte_range=None, max_bytes=None):
        return b"INITMAP"

    with mock.patch.object(ms, "_segment_bytes",
                           lambda seg, o, h: segment_marker(seg)), \
         mock.patch.object(ms, "_get_bytes", map_get):
        wm = ms._hls_window(parsed_map, 5.0, 23.0, opts, {}, tmpdir)
    eq(len(wm["parts"]), 2, "map change splits the window into two parts")
    eq(wm["parts"][1]["has_map"], True,
       "second part carries its own init segment")
    eq(wm["parts"][0]["has_map"], False, "first part needs no init segment")

def test_media_playlist():
    master = hls.parse_m3u8(MASTER, "https://h/master.m3u8")
    media = hls.parse_m3u8(MEDIA, "https://h/audio/zh.m3u8")
    calls = []

    def fake_fetch(url, opts=None, headers=None):
        calls.append(url)
        return master if url.endswith("master.m3u8") else media

    info = make_info(playlist={"type": "hls", "url": "https://h/master.m3u8"})
    with mock.patch.object(ms, "fetch_playlist", fake_fetch):
        parsed, used, headers = ms.media_playlist(info, None, want="audio")
    eq(used, "https://h/audio/zh.m3u8", "master audio rendition selected")
    eq(parsed["type"], "media", "unwrapped to media playlist")
    eq(len(calls), 2, "master then rendition fetched")
    check("User-Agent" in headers, "headers include UA")

    bad = make_info(playlist={"type": "ytdlp"})
    raises(lambda: ms.media_playlist(bad, None), ms.StreamError,
           "non-HLS playlist rejected", contains="\u6ca1\u6709 HLS")


def test_fetch_frame(tmpdir):
    fd, media_path = tempfile.mkstemp(suffix=".mp4", dir=tmpdir)
    os.close(fd)
    wav = os.path.join(tmpdir, "tone.mp4")
    fd, wav = tempfile.mkstemp(suffix=".mp4", dir=tmpdir)
    os.close(fd)
    audio_only = base.media_info(platform="local", adapter="local",
                                 source_type=base.SOURCE_LOCAL,
                                 status=base.STATUS_OK, duration=12.0,
                                 playlist={"type": "file", "url": wav},
                                 extra={"path": wav}, video_streams=[])
    raises(lambda: ms.fetch_frame(audio_only, 3.0,
                                 os.path.join(tmpdir, "f.jpg")),
           ms.StreamError, "audio-only file has no frame", contains="\u97f3\u9891")

    video = base.media_info(platform="local", adapter="local",
                            source_type=base.SOURCE_LOCAL,
                            status=base.STATUS_OK, duration=12.0,
                            playlist={"type": "file", "url": media_path},
                            extra={"path": media_path},
                            video_streams=[{"codec": "h264"}])
    out = os.path.join(tmpdir, "f.jpg")

    def fake_write(source, out_jpg, opts, ts_offset=0.0, width=960,
                   duration=1.0, seek_after_input=False, headers=None,
                   is_url=False):
        with open(out_jpg, "wb") as fh:
            fh.write(b"JPG")
        fake_write.calls.append(ts_offset)

    fake_write.calls = []
    with mock.patch.object(ms, "_write_jpg", fake_write):
        got = ms.fetch_frame(video, 3.0, out)
    eq(got["method"], "local", "local frame method")
    eq(got["bytes"], 3, "local frame bytes")
    eq(fake_write.calls, [3.0], "local frame seeks by absolute ts")
    raises(lambda: ms.fetch_frame(video, 12.0, out), ms.StreamError,
           "frame after duration rejected", contains="\u8d85\u8fc7")

    parsed = hls.parse_m3u8(MEDIA, "https://h/p/media.m3u8")
    info = make_info(playlist={"type": "hls", "url": "https://h/master.m3u8"})
    seen = {}

    def fake_write_hls(source, out_jpg, opts, ts_offset=0.0, width=960,
                       duration=1.0, seek_after_input=False, headers=None,
                       is_url=False):
        seen["offset"] = ts_offset
        seen["seek_after"] = seek_after_input
        with open(out_jpg, "wb") as fh:
            fh.write(b"JPG")

    with mock.patch.object(ms, "media_playlist",
                           lambda info, opts, want="audio":
                           (parsed, "https://h/m.m3u8", {"User-Agent": "u"})), \
         mock.patch.object(ms, "_hls_window", fake_window_factory(tmpdir)), \
         mock.patch.object(ms, "_write_jpg", fake_write_hls):
        got2 = ms.fetch_frame(info, 65.0, os.path.join(tmpdir, "h.jpg"))
    eq(got2["method"], "hls", "hls frame method")
    eq(got2["segment_start"], 54.0, "hls frame segment start recorded")
    eq(seen["offset"], 11.0, "hls frame offset inside window")
    eq(seen["seek_after"], True, "hls frame seeks after input")
    eq(got2["segment_end"], 78.0, "hls frame segment end recorded")

    # if the segment containing the requested moment is missing, refuse to
    # cut a neighbouring run and present it as that moment
    with mock.patch.object(ms, "media_playlist",
                           lambda info, opts, want="audio":
                           (parsed, "https://h/m.m3u8", {"User-Agent": "u"})), \
         mock.patch.object(ms, "_hls_window",
                           fake_window_factory(
                               tmpdir, parts=((54.0, 60.0),),
                               missing_intervals=((60.0, 78.0),))), \
         mock.patch.object(ms, "_write_jpg", fake_write_hls):
        raises(lambda: ms.fetch_frame(info, 65.0,
                                     os.path.join(tmpdir, "miss.jpg")),
               ms.StreamError, "missing frame segment is refused",
               contains="无法可靠抽帧")


def main():
    with tempfile.TemporaryDirectory(prefix="asr_stream_test_") as tmpdir:
        test_helpers()
        test_route()
        test_need_usable()
        test_fetch_audio_validation(tmpdir)
        test_fetch_audio_local(tmpdir)
        test_fetch_audio_hls(tmpdir)
        test_hls_timeline_missing(tmpdir)
        test_hls_timeline_discontinuity_and_map(tmpdir)
        test_hls_decode_isolation(tmpdir)
        test_fetch_audio_http_and_ytdlp(tmpdir)
        test_hls_window(tmpdir)
        test_media_playlist()
        test_fetch_frame(tmpdir)
    print("\nrun_stream_unit: %d passed, %d failed" % (PASS, len(FAILS)))
    if FAILS:
        for f in FAILS:
            print("FAIL: " + f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

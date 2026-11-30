#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline unit tests for scripts/media_stream.py (no network, no ffmpeg).

HTTP, segment downloads and ffmpeg decoding are monkeypatched, so these tests
exercise routing, windowing, provenance and failure isolation only.

Run: python tests/run_stream_unit.py
"""
import os
import sys
import tempfile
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


def fake_window_factory(tmpdir, covered_start=54.0, covered_end=78.0):
    def fake_window(parsed, start, end, opts, headers, _tmpdir):
        path = os.path.join(tmpdir, "win.ts")
        with open(path, "wb") as fh:
            fh.write(b"0" * 4096)
        return {"path": path, "suffix": ".ts",
                "covered_start": covered_start, "covered_end": covered_end,
                "segments": 2, "missing_segments": 0, "bytes": 4096,
                "warnings": [], "has_map": False, "gap_note": None}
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
    parsed = hls.parse_m3u8(MEDIA, "https://h/p/media.m3u8")
    wav = os.path.join(tmpdir, "hls.wav")
    store = []
    info = make_info(playlist={"type": "hls", "url": "https://h/master.m3u8"})
    with mock.patch.object(ms, "media_playlist",
                           lambda info, opts, want="audio":
                           (parsed, "https://h/p/media.m3u8", {"User-Agent": "u"})), \
         mock.patch.object(ms, "_hls_window", fake_window_factory(tmpdir)), \
         mock.patch.object(ms, "_decode_to_wav", fake_decode_factory(store)):
        got = ms.fetch_audio(info, start=60.0, end=75.0, out_wav=wav)
    eq(got["method"], "hls", "hls fetch method")
    eq((got["covered_start"], got["covered_end"]), (60.0, 75.0),
       "hls covered span is the requested span")
    eq(got["segment_start"], 54.0, "hls window starts earlier than request (segment atomicity)")
    eq(got["segment_end"], 78.0, "hls window ends later than request")
    eq((got["segments"], got["missing_segments"]), (2, 0), "hls window segment counts")
    eq(store[0]["start"], 6.0, "hls decode seeks into the window")
    eq(store[0]["duration"], 15.0, "hls decode cuts exactly the request")
    eq(store[0]["seek_after_input"], True, "hls decode seeks after input")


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
    eq(win["has_map"], True, "window keeps init segment")
    eq(win["suffix"], ".mp4", "fmp4 window gets .mp4 suffix")
    check(os.path.getsize(win["path"]) == 2004,
          "window file = init + segments (%d bytes)" % os.path.getsize(win["path"]))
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
    eq(len(win2["warnings"]), 1, "missing segment warned, not silent")
    eq(win2["covered_start"], 10.0, "coverage shrinks to readable part")

    def dead_get(url, opts, headers, byte_range=None, max_bytes=None):
        raise ms.StreamError("down")

    with mock.patch.object(ms, "_get_bytes", dead_get):
        # window 0-4 has no EXT-X-MAP, so this only exercises the segments
        raises(lambda: ms._hls_window(parsed, 0.0, 4.0, opts, {}, tmpdir),
               ms.StreamError, "all-segments-failed window raises",
               contains="\u5168\u90e8\u4e0b\u8f7d\u5931\u8d25")

    segs = [{"url": "https://h/s%d.ts" % i, "dur": 1.0, "seq": i,
             "start": float(i), "end": float(i + 1), "range": None,
             "map": None, "key": None, "discontinuity": False}
            for i in range(601)]
    big = {"type": "media", "duration": 700.0, "segments": segs}

    def no_network(*a, **kw):
        raise AssertionError("segment download must not start past the guard")

    with mock.patch.object(ms, "_get_bytes", no_network):
        raises(lambda: ms._hls_window(big, 0.0, 700.0, opts, {}, tmpdir),
               ms.StreamError, "too many segments raises", contains="\u8d85\u8fc7")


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


def main():
    with tempfile.TemporaryDirectory(prefix="asr_stream_test_") as tmpdir:
        test_helpers()
        test_route()
        test_need_usable()
        test_fetch_audio_validation(tmpdir)
        test_fetch_audio_local(tmpdir)
        test_fetch_audio_hls(tmpdir)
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

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline unit tests for adapters/ (no network, no ffmpeg, no models).

Run: python tests/run_adapters_unit.py
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for p in (ROOT, os.path.join(ROOT, "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import adapters
import adapters.base as base
import adapters.crypto as crypto
import adapters.direct_adapter as direct
import adapters.hls as hls
import adapters.local_adapter as local
import adapters.net as net
import adapters.registry as registry
import adapters.ytdlp_adapter as ytdlp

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


def raises(fn, exc, label):
    try:
        fn()
    except exc:
        check(True, label)
        return
    except Exception as other:  # noqa: BLE001
        check(False, "%s raised %r instead of %r" % (label, other, exc))
        return
    check(False, "%s did not raise" % label)


MASTER = """#EXTM3U
#EXT-X-VERSION:6
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud",NAME="\u4e2d\u6587",LANGUAGE="zh",URI="audio/zh.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=1200000,RESOLUTION=1280x720,AUDIO="aud"
v720/index.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=640x360
v360/index.m3u8
"""

MEDIA = """#EXTM3U
#EXT-X-VERSION:3
#EXT-X-TARGETDURATION:10
#EXT-X-MEDIA-SEQUENCE:100
#EXT-X-KEY:METHOD=AES-128,URI="key.bin",IV=0x000102030405060708090a0b0c0d0e0f
#EXTINF:4.0,
seg100.ts
#EXT-X-BYTERANGE:1000@0
#EXTINF:6.0,
seg101.ts
#EXT-X-DISCONTINUITY
#EXT-X-MAP:URI="init.mp4"
#EXTINF:5.0,
seg102.m4s
"""


def test_crypto():
    key = bytes.fromhex("2b7e151628aed2a6abf7158809cf4f3c")
    iv = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
    pt = bytes.fromhex("6bc1bee22e409f96e93d7e117393172a")
    ct = crypto.encrypt_cbc(key, iv, pt, pad=False)
    eq(ct.hex(), "7649abac8119b246cee98e9b12e9197d", "AES-128-CBC NIST SP800-38A vector")
    eq(crypto.decrypt_cbc(key, iv, ct, unpad=False), pt, "CBC decrypt NIST vector")
    body = "\u4e2d\u6587 hello".encode("utf-8")
    eq(crypto.decrypt_cbc(key, iv, crypto.encrypt_cbc(key, iv, body)), body,
       "CBC pad+unpad roundtrip")
    padded = crypto.pkcs7_pad(b"abc")
    eq(len(padded), 16, "pkcs7_pad fills one block")
    eq(padded[-1], 13, "pkcs7_pad pad byte = 16 - 3")
    eq(crypto.pkcs7_unpad(crypto.pkcs7_pad(b"1234567890123456")), b"1234567890123456",
       "pkcs7 full-block roundtrip")
    hexed = crypto.encrypt_cbc_hex_upper("00" * 16, "11" * 16, "abc")
    check(isinstance(hexed, str) and len(hexed) == 32 and hexed == hexed.upper(),
          "encrypt_cbc_hex_upper returns 32 uppercase hex chars")
    check(hexed == crypto.encrypt_cbc_hex_upper("00" * 16, "11" * 16, "abc"),
          "encrypt_cbc_hex_upper is deterministic")


def test_base():
    eq(len(base.KEYS), 26, "MediaInfo has 26 keys")
    eq(base.SCHEMA_VERSION, 1, "schema version is int 1")
    raises(lambda: base.media_info(bogus_key=1), ValueError, "unknown MediaInfo key rejected")
    info = base.media_info(platform="bilibili", status=base.STATUS_OK,
                           url="https://example.com/x", title="t")
    eq(set(info), set(base.KEYS), "media_info fills every contract key")
    eq(info["platform_label"], None, "platform_label unset unless adapter provides it")
    eq(base.media_info(platform="bilibili", platform_label="B站")["platform_label"],
       "B站", "explicit platform_label kept")
    eq(info["login_required"], False, "login_required defaults False")
    eq(info["warnings"], [], "warnings defaults to empty list")
    check("成功" in base.STATUS_LABELS[base.STATUS_OK],
          "STATUS_LABELS gives a Chinese label for ok")
    check(base.STATUS_LABELS[base.STATUS_NEEDS_COOKIE] !=
          base.STATUS_LABELS[base.STATUS_UNSUPPORTED],
          "distinct labels for cookie vs unsupported")
    check(base.STATUS_OK in base.STATUSES, "STATUS_OK is a known status")

    usable = base.normalize(base.media_info(
        platform="local", status=base.STATUS_OK,
        playlist={"type": "file", "url": "C:/a.mp4"}))
    check(base.is_usable(usable), "local file info with playlist is usable")
    check(not base.is_usable(base.media_info(platform="x", status=base.STATUS_OK,
                                            url="https://e/x")),
          "online status ok without playlist/direct is not usable")
    check(not base.is_usable(base.media_info(platform="x",
                                            status=base.STATUS_NEEDS_COOKIE,
                                            url="https://e/x")),
          "needs_cookie is not usable")
    check(not base.is_usable(base.media_info(platform="x",
                                            status=base.STATUS_UNSUPPORTED,
                                            url="https://e/x")),
          "unsupported is not usable")
    check(base.is_usable(base.media_info(
        platform="ytdlp", status=base.STATUS_PARTIAL, url="https://e/x",
        extra={"direct_url": "https://e/audio.m4a"})),
        "partial + extra.direct_url is usable")

    eq(base.hms(0), "0:00", "hms 0")
    eq(base.hms(5.9), "0:06", "hms rounds seconds")
    eq(base.hms(65), "1:05", "hms minutes")
    eq(base.hms(3723), "1:02:03", "hms hours")
    eq(base.hms(None), "", "hms None")
    line = base.summary_line(usable)
    check("ok" in line and "local" in line and "0v/0a" in line,
          "summary_line reports status/platform/stream counts: %r" % line)

    eq(base.redact("Cookie: SESSDATA=abc; bili_jct=xyz"), "Cookie: ***",
       "redact cookie header")
    eq(base.redact("token=deadbeef&x=1"), "token=***&x=1", "redact token query")
    eq(base.redact("key=secret123"), "key=***", "redact key query")
    eq(base.redact("Fresh cookies (not necessarily logged in) are needed"),
       "Fresh cookies (not necessarily logged in) are needed",
       "redact keeps non-secret cookie prose")


def test_net():
    eq(json.loads(net.strip_jsonp('cb({"a": 1})')), {"a": 1}, "strip_jsonp callback")
    eq(net.strip_jsonp('{"a":1}'), '{"a":1}', "strip_jsonp plain json untouched")
    eq(net.host_of("https://x:8080/a?b=1"), "x", "host_of strips port")
    eq(net.host_of("https://x:8080/a?b=1"), "x", "host_of is stable")
    eq(net.origin("https://x:8080/a?"), "https://x:8080", "origin includes port")
    eq(net.urljoin("https://h/a/b.m3u8", "seg.ts"), "https://h/a/seg.ts",
       "urljoin relative segment")
    eq(net.urljoin("https://h/a/b.m3u8", "https://o/s.ts"), "https://o/s.ts",
       "urljoin absolute segment")
    eq(net.looks_like_url("www.x.com/a"), False, "looks_like_url needs scheme")
    eq(net.looks_like_url("https://x"), True, "looks_like_url accepts https")
    eq(net._lower({"Content-Type": "X"}), {"content-type": "X"}, "headers lowercased")
    check("Mozilla" in net.DEFAULT_UA, "DEFAULT_UA is a browser UA")
    check(503 in net.RETRY_STATUS and 429 in net.RETRY_STATUS,
          "RETRY_STATUS covers transient HTTP codes")
    eq(net.MAX_BYTES, 32 * 1024 * 1024, "net MAX_BYTES is 32 MiB")


def test_hls():
    attrs = hls.parse_attributes('CODECS="avc1.4d401f,mp4a.40.2",BANDWIDTH=1200')
    eq(attrs["CODECS"], "avc1.4d401f,mp4a.40.2", "quoted attribute keeps commas")
    eq(attrs["BANDWIDTH"], "1200", "unquoted attribute parsed")

    master = hls.parse_m3u8(MASTER, "https://h/p/master.m3u8")
    eq(master["type"], "master", "master playlist type")
    eq(len(master["variants"]), 2, "master variant count")
    eq(len(master["renditions"]), 1, "master audio rendition count")
    eq(master["variants"][0]["url"], "https://h/p/v720/index.m3u8",
       "variant URL resolved against base")
    eq(master["renditions"][0]["language"], "zh", "rendition language")
    check(hls.is_master(master), "is_master true for master")
    v720 = hls.select_variant(master, prefer_height=720)
    eq(v720["url"], "https://h/p/v720/index.m3u8", "select_variant prefers 720")
    v360 = hls.select_variant(master, max_height=400)
    eq(v360["url"], "https://h/p/v360/index.m3u8", "select_variant honours max_height")
    eq(hls.variant_label(v720), "1280x720 1200kbps", "variant_label")
    rend = hls.audio_rendition_for(master, v720)
    eq(rend["url"], "https://h/p/audio/zh.m3u8", "audio rendition URL")
    eq(rend["language"], "zh", "audio rendition language")

    media = hls.parse_m3u8(MEDIA, "https://h/p/media.m3u8")
    eq(media["type"], "media", "media playlist type")
    eq(media["duration"], 15.0, "media playlist duration")
    eq(media["encrypted"], True, "AES-128 detected")
    eq(media["has_map"], True, "EXT-X-MAP detected")
    eq(len(media["segments"]), 3, "segment count")
    seg0, seg1, seg2 = media["segments"]
    eq(seg0["url"], "https://h/p/seg100.ts", "segment URL resolved")
    eq(seg0["seq"], 100, "media sequence first number")
    eq((seg0["start"], seg0["end"]), (0.0, 4.0), "segment timeline")
    eq(seg1["range"], (1000, 0), "EXT-X-BYTERANGE parsed")
    eq(seg2["map"]["url"], "https://h/p/init.mp4", "map URL resolved")
    eq(seg2["discontinuity"], True, "discontinuity flag")
    check(not hls.is_master(media), "is_master false for media")
    eq(hls.total_duration(media), 15.0, "total_duration")

    win = hls.segments_in_window(media, 4.5, 12)
    eq(win["covered_start"], 4.0, "window covered_start")
    eq(win["covered_end"], 15.0, "window covered_end")
    eq(win["covered"], 11.0, "window covered seconds")
    eq([(s["start"], s["end"]) for s in win["segments"]], [(4.0, 10.0), (10.0, 15.0)],
       "window segment list")
    eq(hls.segments_in_window(media, 60, 70)["segments"], [], "window outside playlist")
    eq(hls.iv_for_segment(seg0["key"], seg0).hex(),
       "000102030405060708090a0b0c0d0e0f", "explicit IV wins")
    eq(hls.iv_for_segment({}, {"seq": 5}).hex(),
       "00000000000000000000000000000005", "sequence-number IV fallback")
    eq(hls.parse_byterange("1000@0"), (1000, 0), "byterange with offset")
    eq(hls.parse_byterange("1000"), (1000, None), "byterange without offset")
    eq(hls.parse_byterange("x"), None, "bad byterange")
    eq(hls.parse_hex_iv("0x0aff").hex(),
       "00000000000000000000000000000aff", "IV hex left-padded")
    eq(hls.parse_hex_iv("zz"), None, "bad IV rejected")
    eq(hls.resolution_of("1280x720"), (1280, 720), "resolution_of")
    eq(hls.resolution_of("bad"), (None, None), "bad resolution")
    raises(lambda: hls.parse_m3u8("not a playlist"), hls.PlaylistError,
           "invalid playlist rejected")
    raises(lambda: hls.parse_m3u8(""), hls.PlaylistError, "empty playlist rejected")


def test_registry():
    platforms = registry.list_platforms()
    eq(len(platforms), 15, "platform catalog size")
    eq([p["id"] for p in platforms][:5],
       ["local", "douyin", "bilibili", "kuaishou", "weibo"], "platform id order")
    check(all("label" in p and "note" in p for p in platforms),
          "every platform entry has label/note")
    opts = registry.default_opts()
    for key in ("timeout", "retries", "prefer_height", "max_height"):
        check(key in opts, "default_opts has %s" % key)
    merged = registry.merge_opts({"timeout": 99})
    eq(merged["timeout"], 99, "merge_opts overrides")
    check(merged["retries"] == opts["retries"], "merge_opts keeps other defaults")

    label, note = registry.manual_hint("https://channels.weixin.qq.com/x")
    eq(label, "\u5fae\u4fe1\u89c6\u9891\u53f7", "manual hint for channels")
    check("\u5f55\u5c4f" in note or "\u672c\u5730\u6587\u4ef6" in note,
          "channels hint explains manual import")
    label2, note2 = registry.manual_hint("https://www.kuaishou.com/short-video/1")
    eq(label2, "\u5feb\u624b", "manual hint for kuaishou")
    check("yt-dlp" in note2, "kuaishou hint mentions yt-dlp gap")
    eq(registry.manual_hint("https://www.bilibili.com/video/BV1"), (None, None),
       "no manual hint for supported platform")

    eq(registry.detect_kind("https://x/a"), "url", "detect_kind url")
    eq(registry.detect_kind(r"C:\a.mp4"), "path", "detect_kind path")
    eq(registry.detect_kind(123), "unknown", "detect_kind non-string")
    eq(len(registry.ADAPTERS), 5, "five adapters registered")


def test_ytdlp_adapter():
    eq(ytdlp._classify("Fresh cookies needed"), "needs_cookie", "classify cookie")
    eq(ytdlp._classify("Unsupported URL: x"), "unsupported", "classify unsupported")
    eq(ytdlp._classify("not available in your country"), "geo", "classify geo")
    eq(ytdlp._classify("Video not found"), "notfound", "classify notfound")
    eq(ytdlp._classify("HTTP Error 500"), "error", "classify generic error")
    kept = ytdlp._safe_headers({"http_headers": {"User-Agent": "u", "Cookie": "c",
                                                 "Authorization": "a", "Referer": "r"}})
    eq(kept, {"User-Agent": "u", "Referer": "r"}, "safe headers drop secrets")
    pick = ytdlp._pick_direct([{"url": "https://x/a.m4s", "protocol": "https",
                                "acodec": "aac", "vcodec": "none", "abr": 128,
                                "format_id": "30280"}], False)
    eq(pick["url"], "https://x/a.m4s", "pick_direct audio URL")
    eq(pick["format_id"], "30280", "pick_direct format id")
    eq(pick["http_headers"], {}, "pick_direct keeps only safe headers")
    check(ytdlp.matches("https://www.bilibili.com/video/BV1Xf1xzoEiG"),
          "ytdlp matches web URL")
    check(not ytdlp.matches(r"C:\Users\x\a.mp4"), "ytdlp rejects local path")


def test_local_direct():
    eq(local.matches(r"C:\definitely\missing.mp4"), False,
       "local adapter rejects missing file")
    fd, path = tempfile.mkstemp(suffix=".mp4")
    os.close(fd)
    try:
        check(local.matches(path), "local adapter accepts existing media file")
        eq(local.matches(path[:-4] + ".txt"), False, "local adapter rejects txt")
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    check(".mkv" in local.MEDIA_EXTS and ".srt" in local.SUB_EXTS,
          "local adapter extension sets")
    check(direct.matches("https://x/a.m3u8"), "direct adapter matches m3u8")
    check(direct.matches("https://x/a.mp4"), "direct adapter matches mp4 URL")
    check(not direct.matches(r"C:\a.mp4"), "direct adapter rejects local path")
    check(not direct.matches("https://x/page"), "direct adapter rejects page URL")


def main():
    test_crypto()
    test_base()
    test_net()
    test_hls()
    test_registry()
    test_ytdlp_adapter()
    test_local_direct()
    print("\nrun_adapters_unit: %d passed, %d failed" % (PASS, len(FAILS)))
    if FAILS:
        for f in FAILS:
            print("FAIL: " + f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

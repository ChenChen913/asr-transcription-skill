# -*- coding: utf-8 -*-
"""Regression tests for the 2026-11-30 eight-platform fixes (no network, no model).

Covers exactly the P0-P3 items in docs/实测报告_20261130_八平台在线读取.md:

  P0 language     --language auto -> None, and no Chinese prompt is injected
  P1 ffmpeg proxy proxy_from_env() surfaces HTTPS_PROXY and reaches default_opts
  P1 cookie       "Could not copy Chrome cookie database" gets an actionable fix
  P2 short link   only known hosts expand; the weibo visitor wrapper unwraps
  P2 summary      unpunctuated segments get a terminal mark (punct == segment)
  P3 tail         an overrunning sign-off is dropped, real text is clamped

Run: python tests/run_fixes_unit.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, ROOT)

import text_norm as tn            # noqa: E402
import transcribe as tr           # noqa: E402
import media_stream as ms         # noqa: E402
from adapters import registry     # noqa: E402
from adapters import ytdlp_adapter as ya   # noqa: E402

checks = [0]
failures = []


def ok(cond, label):
    checks[0] += 1
    if not cond:
        failures.append(label)
        print("FAIL: %s" % label)


class NS(object):
    def __init__(self, **kw):
        self.__dict__.update(kw)


# ---------------------------------------------------------------- P0 language ---
ok(tr.resolve_language("auto") is None, "auto resolves to detect (None)")
ok(tr.resolve_language("") is None, "empty resolves to detect (None)")
ok(tr.resolve_language(None) is None, "None resolves to detect (None)")
ok(tr.resolve_language("AUTO") is None, "AUTO is case-insensitive")
ok(tr.resolve_language("EN") == "en", "explicit code is lowercased")
ok(tr.resolve_language("zh") == "zh", "explicit zh is kept")

prompt, vocab = tr.build_prompt(NS(language=None, no_prompt=False, vocab=None))
ok(prompt is None, "auto injects no Chinese prompt")
ok(vocab == {"file": None, "terms": 0}, "auto reports an empty vocab block")

prompt, _ = tr.build_prompt(NS(language="zh", no_prompt=False, vocab=None))
ok(bool(prompt), "explicit zh still gets the Chinese prompt")

prompt, _ = tr.build_prompt(NS(language="zh", no_prompt=True, vocab=None))
ok(prompt is None, "--no-prompt still wins over an explicit language")

# ------------------------------------------------------------- P1 ffmpeg proxy ---
_KEEP = ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy",
         "ALL_PROXY", "all_proxy")
saved = dict((k, os.environ.get(k)) for k in _KEEP)
try:
    for key in _KEEP:
        os.environ.pop(key, None)
    ok(registry.proxy_from_env() is None, "no proxy variable -> None")
    ok(registry.default_opts()["proxy"] is None, "default_opts has no proxy either")
    os.environ["HTTPS_PROXY"] = "http://127.0.0.1:10811"
    ok(registry.proxy_from_env() == "http://127.0.0.1:10811",
       "HTTPS_PROXY is read")
    ok(registry.default_opts()["proxy"] == "http://127.0.0.1:10811",
       "default_opts carries the environment proxy")
    os.environ.pop("HTTPS_PROXY")
    os.environ["HTTP_PROXY"] = "http://10.0.0.1:3128"
    ok(registry.proxy_from_env() == "http://10.0.0.1:3128", "HTTP_PROXY is the fallback")
    merged = registry.merge_opts({"proxy": ""})
    ok(merged["proxy"] == "", "an explicit empty proxy disables it")
finally:
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value

# --------------------------------------------------------------- P1 cookie hint ---
fix = ya._cookie_fix("ERROR: Could not copy Chrome cookie database. See  yt-dlp/yt-dlp#7271")
ok(fix and "Chrome" in fix, "Chrome cookie-db lock gets a Chrome-specific fix")
fix = ya._cookie_fix("ERROR: Failed to decrypt with DPAPI. See  yt-dlp/yt-dlp#10927")
ok(fix and "cookies.txt" in fix, "DPAPI failure points at cookies.txt")
ok(ya._cookie_fix("Sign in to confirm your age") is None,
   "a real login wall gets no cookie-reader advice")

# ------------------------------------------------- P0 video-only HLS variant ---
# YouTube hands out HLS variants with no audio track. Reading that playlist
# yielded a 6 MB video segment and ffmpeg said "no stream". The audio-only
# progressive URL must win whenever no audio-bearing HLS exists.
_video_only = {"adapter": "ytdlp", "source_type": "url",
               "playlist": {"type": "hls", "url": "https://x/master.m3u8"},
               "extra": {"ytdlp": {"windowable_audio": False,
                                   "direct_audio": {"url": "https://x/a.m4a"}}}}
ok(ms._route(_video_only, {}, "audio") == "http",
   "video-only HLS falls back to the audio-only progressive URL")

_audio_hls = {"adapter": "ytdlp", "source_type": "url",
              "playlist": {"type": "hls", "url": "https://x/master.m3u8"},
              "extra": {"ytdlp": {"windowable_audio": True,
                                  "direct_audio": {"url": "https://x/a.m4a"}}}}
ok(ms._route(_audio_hls, {}, "audio") == "hls",
   "audio-bearing HLS still wins over a progressive URL")

_local = {"adapter": "local", "source_type": "local", "playlist": {}}
ok(ms._route(_local, {}, "audio") == "local", "local source still routes to local")

# ---------------------------------------------------------------- P2 short link ---
orig, final, hops = registry.expand_shortlink("https://example.com/watch?v=1")
ok(orig == final and not hops, "a normal URL is not touched and no request is made")
ok(registry.expand_shortlink("not a url")[0] == "not a url", "non-URL passes through")

wrapped = ("https://passport.weibo.com/visitor/visitor?entry=miniblog"
           "&url=https%3A%2F%2Fweibo.com%2Ftv%2Fshow%2F1034%3A5370664362901526")
ok(registry._unwrap_visitor(wrapped).startswith("https://weibo.com/tv/show/"),
   "the weibo visitor wrapper unwraps to the real page")
ok(registry._unwrap_visitor("https://weibo.com/tv/show/1") == "https://weibo.com/tv/show/1",
   "a plain weibo URL is left alone")

# ------------------------------------------------------------ P2 summary grains ---
items = [{"s": 0.0, "e": 2.0, "t": "第一段已经有句号。"},
         {"s": 2.0, "e": 4.0, "t": "第二段也有句号。"},
         {"s": 4.0, "e": 6.0, "t": "第三段没有句末标点"}]
report = tn.normalize_items(items, "zh", simplified=False, punct="auto")
ok(report["punct"] == "segment", "punctuated transcript still closes bare segments")
ok(report.get("seg_terminals") == 1, "exactly one terminal mark was added")
ok(items[2]["t"].endswith("。"), "the bare segment now ends with 。")
ok(items[0]["t"] == "第一段已经有句号。", "already-closed segments are untouched")

short_items = [{"s": 0.0, "e": 1.0, "t": "好"}]
report = tn.normalize_items(short_items, "en", simplified=False, punct="auto")
ok(report["punct"] == "none", "non-Chinese output is not touched")

# ----------------------------------------------------------------- P3 tail ---
kept, dropped = tn.trim_overrun(
    [{"s": 0.0, "e": 3.0, "t": "正常内容"},
     {"s": 55.0, "e": 60.6, "t": "谢谢大家"},
     {"s": 58.0, "e": 62.0, "t": "这句话被窗口截断了"}], 60)
ok(len(dropped) == 1 and dropped[0]["t"] == "谢谢大家",
   "an overrunning sign-off is dropped")
ok(len(kept) == 2 and kept[1]["e"] == 60.0,
   "overrunning real speech is clamped, not dropped")

kept, dropped = tn.trim_overrun([{"s": 50.0, "e": 59.0, "t": "谢谢大家"}], 60)
ok(not dropped and len(kept) == 1, "a real closing 谢谢大家 inside the file is kept")

ok(tn.is_tail_hallucination("請不吝點贊訂閱轉發打賞支持明鏡與點點欄目"),
   "the traditional-character variant is recognised")
ok(not tn.is_tail_hallucination("谢谢大家收看今天的节目，我们下期再见"),
   "a longer real sentence is not a sign-off")

kept, dropped = tn.trim_overrun([], 60)
ok(kept == [] and dropped == [], "empty input is safe")

# -------------------------------------------------------------------- report ---
print("run_fixes_unit: %d passed, %d failed" % (checks[0] - len(failures), len(failures)))
if failures:
    for name in failures:
        print("  FAILED: %s" % name)
    sys.exit(1)
print("All assertions passed. No network / model / ffmpeg required.")

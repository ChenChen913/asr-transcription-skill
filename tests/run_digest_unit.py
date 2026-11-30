#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline unit tests for scripts/video_digest.py (no network, no models).

Subtitle download/extraction is monkeypatched. Everything else is pure logic:
subtitle parsing, text trust assessment, extractive summary, digest assembly,
and the QC window rules the online transcript relies on.

Run: python tests/run_digest_unit.py
"""
import json
import os
import sys
import tempfile
from types import SimpleNamespace
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for p in (ROOT, os.path.join(ROOT, "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import adapters.base as base
import adapters.registry as registry
import qc_check as qc
import video_digest as vd

PASS = 0
FAILS = []


def check(cond, msg):
    global PASS
    if cond:
        PASS += 1
    else:
        FAILS.append(msg)


def eq(got, want, label):
    check(got == want, "%s\n    got:  %r\n    want:  %r" % (label, got, want))


def check_near(got, want, tol, label):
    check(got is not None and abs(got - want) <= tol,
          "%s\n    got: %r want: %r +/- %r" % (label, got, want, tol))


def make_info(subtitles=None):
    return base.media_info(
        platform="bilibili", platform_label="B\u7ad9", adapter="ytdlp",
        source_type=base.SOURCE_URL, url="https://www.bilibili.com/video/BV1",
        title="test video", duration=120.0, status=base.STATUS_OK,
        subtitles=subtitles or [], playlist={"type": "ytdlp"})


def digest_args(tmpdir, **kw):
    data = {"target": "https://x", "out_dir": tmpdir, "tag": "t",
            "mode": "auto", "language": "zh", "model": "", "device": "cpu",
            "compute": "int8", "chunk": 600.0, "frames": 4, "width": 960,
            "no_dedup": False, "scene": False, "interval": None, "at": None,
            "summary_chars": 600, "summary_sentences": 6, "start": 10.0,
            "end": 40.0, "subtitle_lang": "zh", "allow_auto_captions": False}
    data.update(kw)
    return SimpleNamespace(**data)


def test_parse_json_subtitles():
    bili = json.dumps({"body": [
        {"from": 0.0, "to": 2.5, "content": "\u4f60\u597d"},
        {"from": 2.5, "to": 4.0, "content": "\u4e16\u754c"}]})
    segs = vd.parse_json_subtitles(bili)
    eq(len(segs), 2, "bili json subtitle segment count")
    eq((segs[0]["s"], segs[0]["e"]), (0.0, 2.5), "bili json subtitle timeline")
    eq(segs[1]["t"], "\u4e16\u754c", "bili json subtitle text")

    yt = json.dumps({"events": [
        {"tStartMs": 0, "dDurationMs": 1500, "segs": [{"utf8": "hello "}]},
        {"tStartMs": 1500, "dDurationMs": 2000, "segs": [{"utf8": "world"}]}]})
    segs2 = vd.parse_json_subtitles(yt)
    eq(len(segs2), 2, "youtube json3 segment count")
    check_near(segs2[1]["s"], 1.5, 0.001, "youtube json3 start seconds")
    check("hello" in " ".join(s["t"] for s in segs2), "youtube json3 text kept")

    generic = json.dumps([{"start": 1.0, "end": 2.0, "text": "a"}])
    segs3 = vd.parse_json_subtitles(generic)
    eq(len(segs3), 1, "generic json subtitle list")
    eq(segs3[0]["t"], "a", "generic json subtitle text")

    eq(vd.parse_json_subtitles("not json at all"), None,
       "garbage json yields no segments")


def test_parse_ttml_ass():
    ttml = ('<tt xmlns="http://www.w3.org/ns/ttml"><body><div>'
            '<p begin="00:00:01.000" end="00:00:03.000">\u4f60\u597d</p>'
            '<p begin="00:00:03.000" end="00:00:05.500">\u4e16\u754c</p>'
            '</div></body></tt>')
    segs = vd.parse_ttml_subtitles(ttml)
    eq(len(segs), 2, "ttml segment count")
    eq((segs[0]["s"], segs[0]["e"]), (1.0, 3.0), "ttml timeline")
    eq(segs[1]["t"], "\u4e16\u754c", "ttml text")

    ass = "\n".join([
        "[Script Info]", "ScriptType: v4.00+", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, "
        "MarginV, Effect, Text",
        "Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,{\\b1}\u4f60\u597d",
        "Dialogue: 0,0:00:03.00,0:00:04.50,Default,,0,0,0,,<i>\u4e16\u754c</i>",
    ])
    segs2 = vd.parse_ass_subtitles(ass)
    eq(len(segs2), 2, "ass segment count")
    eq(segs2[0]["t"], "\u4f60\u597d", "ass override tags stripped")
    eq(segs2[1]["t"], "\u4e16\u754c", "ass html-ish tags stripped")

    srt = "1\n00:00:01,000 --> 00:00:02,000\n\u4f60\u597d\n\n" \
          "2\n00:00:02,000 --> 00:00:04,000\n\u4e16\u754c\n"
    segs3, err = vd.parse_subtitle_text(srt, "srt")
    eq(err, "", "srt parses cleanly")
    eq(len(segs3), 2, "srt segment count")
    eq(segs3[1]["e"], 4.0, "srt timeline")
    empty, err2 = vd.parse_subtitle_text("garbage without times", "srt")
    eq(empty, None, "unparsable subtitle yields no segments")
    check(bool(err2), "unparsable subtitle reports error")


def test_pick_subtitle():
    subs = [{"url": "u-en", "lang": "en", "kind": "official"},
            {"url": "u-zh", "lang": "zh-CN", "kind": "official"}]
    eq(vd.pick_subtitle(subs, "zh")["url"], "u-zh", "picks requested language")
    eq(vd.pick_subtitle(subs, "en-US")["url"], "u-en", "picks language prefix")
    eq(vd.pick_subtitle([{"url": "u", "lang": "fr"}], "zh")["url"], "u",
       "falls back to first usable entry")
    eq(vd.pick_subtitle([], "zh"), None, "no subtitles")
    eq(vd.pick_subtitle(None, "zh"), None, "None subtitles")


def test_assess_text():
    full = vd.assess_text("x" * 200, [{"s": 0.0, "e": 10.0, "t": "x"},
                                      {"s": 10.0, "e": 20.0, "t": "x"}],
                          20.0, "platform-subtitle")
    eq(full["time_aligned"], True, "aligned subtitle detected")
    eq(full["coverage"], 1.0, "full subtitle coverage")
    eq(full["confidence"], "high", "full platform subtitle is high confidence")
    eq(full["reliable_full_text"], True, "full platform subtitle is reliable")

    partial = vd.assess_text("x" * 200, [{"s": 2.0, "e": 4.0, "t": "x"}],
                             100.0, "platform-subtitle")
    eq(partial["reliable_full_text"], False, "partial subtitle is not reliable")
    check(any("coverage" in w.lower() or "\u8986\u76d6" in w
              for w in partial["warnings"]),
          "partial coverage warned: %r" % partial["warnings"])

    user = vd.assess_text("x" * 300, [], 100.0, "user-file")
    eq(user["time_aligned"], False, "user file has no timeline")
    eq(user["reliable_full_text"], False, "user file is never reliable")
    eq(user["confidence"], "medium", "long user file is medium confidence")
    check(any("\u672a\u4e0e\u89c6\u9891" in w for w in user["warnings"]),
          "user file warning says it was not compared with the video")

    auto = vd.assess_text("x" * 200, [{"s": 0.0, "e": 20.0, "t": "x"}],
                          20.0, "platform-auto")
    eq(auto["confidence"], "low", "auto captions are low confidence")
    check(any("\u673a\u5668" in w or "auto" in w.lower()
              for w in auto["warnings"]),
          "auto caption warning present")

    windowed = vd.assess_text("x" * 100, [{"s": 10.0, "e": 20.0, "t": "x"}],
                              2511.0, "asr", span=20.0)
    eq(windowed["coverage"], 0.5, "window span used as coverage basis")
    eq(windowed["chars_per_second"], round(100 / 20.0, 3),
       "window span used as density basis")

    asr = vd.assess_text("x" * 200, [{"s": 0.0, "e": 20.0, "t": "x"}],
                         20.0, "asr")
    eq(asr["confidence"], "high", "asr text confidence high")
    eq(asr["reliable_full_text"], True, "aligned asr counts as trustworthy")


def test_summary():
    text = ("\u6210\u90fd\u7684\u73ed\u9a6c\u7ebf\u6709\u4e09\u5341\u56db\u7c73\u3002"
            "\u7eff\u706f\u53ea\u6709\u5341\u4e8c\u79d2\u3002"
            "\u7231\u8001\u5e74\u4eba\u7684\u51fa\u884c\u9700\u8981\u66f4\u591a\u65f6\u95f4\u3002"
            "\u57ce\u5e02\u89c4\u5212\u8981\u8003\u8651\u8001\u5e74\u4eba\u3002"
            "\u4e09\u5341\u56db\u7c73\u7684\u73ed\u9a6c\u7ebf\u662f\u4e2a\u5178\u578b\u4f8b\u5b50\u3002")
    summ = vd.extractive_summary(text, max_chars=600, max_sentences=3)
    check(bool(summ["text"]), "extractive summary is not empty")
    check(len(summ["text"]) <= 600, "summary honours max_chars")
    check(len(summ.get("sentences") or []) <= 3, "summary honours max_sentences")
    check(isinstance(summ.get("keywords"), list) and summ["keywords"],
          "summary returns keywords")

    parts = vd.split_sentences(
        "\u7b2c\u4e00\u53e5\u8bdd\u5df2\u7ecf\u8db3\u591f\u957f\u4e86\u3002"
        "\u7b2c\u4e8c\u53e5\u8bdd\u4e5f\u540c\u6837\u8db3\u591f\u957f\u3002")
    eq(len(parts), 2, "split_sentences splits CJK punctuation")
    eq(vd.split_sentences(""), [], "split_sentences empty input")

    block = {"count": 3, "index": "C:/frames/index.json"}
    built = vd.build_summary(
        "\u4f60\u597d\u3002\u4e16\u754c\u3002",
        "\u5b98\u65b9\u7a3f\u7b2c\u4e00\u53e5\u8db3\u591f\u957f\u3002"
        "\u5b98\u65b9\u7a3f\u7b2c\u4e8c\u53e5\u8db3\u591f\u957f\u3002",
        "\u5f55\u97f3\u7a3f\u7b2c\u4e00\u53e5\u8db3\u591f\u957f\u3002"
        "\u5f55\u97f3\u7a3f\u7b2c\u4e8c\u53e5\u8db3\u591f\u957f\u3002", block)
    eq(built["visual"]["available"], False, "no visual understanding claimed")
    check(bool(built["visual"]["reason"]), "visual reason explains why")
    eq(built["visual"]["frames"], 3, "visual block reports frame count")
    check(built["combined"]["available"], "combined summary available")
    check(str(built["combined"]["basis"]).startswith("text-only"),
          "combined summary is text-only")
    check("speech" in built and built["speech"], "speech summary present")


def test_summary_quality():
    # A repeated line must not fill the summary (frequency scoring used to let
    # it boost itself); near-duplicates are collapsed and counted.
    body = ("\u6210\u90fd\u7684\u65ad\u9a6c\u7ebf\u6709\u4e09\u5341\u56db\u7c73\u3002"
            "\u7eff\u706f\u53ea\u6709\u5341\u4e8c\u79d2\u3002"
            "\u8001\u5e74\u4eba\u7684\u51fa\u884c\u9700\u8981\u66f4\u591a\u65f6\u95f4\u3002"
            "\u57ce\u5e02\u89c4\u5212\u8981\u8003\u8651\u8001\u5e74\u4eba\u3002"
            "\u65b0\u95fb\u5468\u520a\u672c\u5468\u5173\u6ce8\u517b\u8001\u95ee\u9898\u3002"
            "\u519c\u6751\u98df\u5802\u7684\u83dc\u8c31\u8d34\u5728\u5899\u4e0a\u3002"
            "\u767d\u5ca9\u677e\u5728\u6f14\u64ad\u5ba4\u5f00\u573a\u3002"
            "\u8282\u76ee\u7ec4\u8d70\u8bbf\u4e86\u4e09\u4e2a\u7701\u4efd\u3002"
            "\u53d7\u8bbf\u8005\u8bb2\u8ff0\u4e86\u65e5\u5e38\u56f0\u96be\u3002"
            "\u4e0b\u5468\u8282\u76ee\u5c06\u7ee7\u7eed\u8ffd\u8e2a\u3002")
    ad = "\u5e7f\u544a\u5185\u5bb9\u5341\u5206\u91cd\u8981\u3002"
    summ = vd.extractive_summary(body + ad * 20, max_chars=600, max_sentences=6)
    eq(len(set(summ["sentences"])), len(summ["sentences"]),
       "summary contains no repeated sentence")
    check(summ["coverage"]["duplicates_dropped"] > 0,
          "duplicate sentences are counted")
    check(summ["text"].count("\u5e7f\u544a\u5185\u5bb9") <= 1,
          "repeated promo line quoted at most once")

    # With a real segment timeline the picks carry original seconds and spread
    # over the whole video instead of only its opening.
    seg_texts = ["\u57ce\u5e02\u91cc\u7684\u65ad\u9a6c\u7ebf\u9700\u8981\u66f4\u5bbd\u3002",
                 "\u8001\u5e74\u4eba\u8fc7\u8857\u53ea\u6709\u5341\u4e8c\u79d2\u3002",
                 "\u519c\u6751\u98df\u5802\u4e00\u5468\u83dc\u8c31\u5f20\u8d34\u3002",
                 "\u767d\u5ca9\u677e\u4ecb\u7ecd\u672c\u5468\u89c6\u70b9\u3002",
                 "\u8282\u76ee\u7ec4\u8d70\u8bbf\u4e09\u4e2a\u7701\u4efd\u3002",
                 "\u53d7\u8bbf\u8005\u8bb2\u8ff0\u65e5\u5e38\u56f0\u96be\u3002",
                 "\u5730\u65b9\u8d22\u653f\u8865\u8d34\u517b\u8001\u670d\u52a1\u3002",
                 "\u4e0b\u5468\u7ee7\u7eed\u8ffd\u8e2a\u8fd9\u4e2a\u8bdd\u9898\u3002"]
    segs = [{"s": i * 5.0, "e": (i + 1) * 5.0, "t": t}
            for i, t in enumerate(seg_texts)]
    joined = "".join(s["t"] for s in segs)
    timed = vd.extractive_summary(joined, max_sentences=3, segs=segs)
    eq(timed["coverage"]["time_mapped"], True, "segment timeline is mapped")
    eq(timed["coverage"]["first_s"], 0.0, "coverage starts at the first segment")
    eq(timed["coverage"]["last_s"], 40.0, "coverage spans the whole timeline")
    check(all(p["s"] is not None and p["e"] is not None
              for p in timed["picked"]), "every pick carries original seconds")
    starts = [p["s"] for p in timed["picked"]]
    eq(starts, sorted(starts), "picks keep original order")
    check(max(starts) >= 25.0, "picks reach the later part of the video")

    # Text that does not match the segment texts gets no invented timestamps.
    other = "\u8fd9\u662f\u53e6\u4e00\u4efd\u6587\u5b57\u7a3f\u3002"
    mismatch = vd.extractive_summary(other * 3, segs=segs)
    eq(mismatch["coverage"]["time_mapped"], False,
       "mismatched text is not given timestamps")
    eq(mismatch["picked"][0]["s"], None, "no fabricated start time")

    # A single sentence longer than the budget is cut, not allowed to overrun.
    long_text = "\u8fd9\u662f\u4e00\u53e5\u975e\u5e38\u957f\u7684\u53e5\u5b50" * 20 + "\u3002"
    cut = vd.extractive_summary(long_text, max_chars=50, max_sentences=6)
    check(len(cut["text"]) <= 50, "long sentence stays inside max_chars")
    eq(cut["coverage"]["truncated"], 1, "truncation is reported")
    check(cut["text"].endswith("\u2026"), "truncation is marked with ellipsis")

    # Provenance is labelled, and a combined summary identical to the speech
    # summary says so instead of being printed twice.
    speech_text = ("\u5f55\u97f3\u7a3f\u7b2c\u4e00\u53e5\u5df2\u7ecf\u8db3\u591f\u957f\u4e86\u3002"
                   "\u5f55\u97f3\u7a3f\u7b2c\u4e8c\u53e5\u4e5f\u8db3\u591f\u957f\u3002")
    built = vd.build_summary(speech_text, "", speech_text, {"count": 0},
                             primary_kind="asr")
    eq(built["speech"]["source"], "asr", "speech summary is labelled asr")
    eq(built["combined"]["duplicate_of"], "speech",
       "combined summary marks the speech duplicate")
    check("speech" in [s["block"] for s in built["combined"]["sources"]],
          "combined summary lists its sources")
    official_text = ("\u5b98\u65b9\u7a3f\u7b2c\u4e00\u53e5\u8db3\u591f\u957f\u4e86\u3002"
                     "\u5b98\u65b9\u7a3f\u7b2c\u4e8c\u53e5\u4e5f\u8db3\u591f\u957f\u3002")
    both = vd.build_summary(speech_text, official_text, speech_text,
                            {"count": 0}, primary_kind="asr")
    eq(both["official"]["source"], "official", "official summary is labelled")
    eq(both["combined"]["duplicate_of"], "speech",
       "combined summary stays tied to the displayed text")


def test_platform_subtitle():
    args = SimpleNamespace(subtitle_lang="zh", allow_auto_captions=False)
    opts = registry.merge_opts({})
    bili = json.dumps([{"from": 0.0, "to": 2.0, "content": "\u4f60\u597d"}])

    info = make_info([{"kind": "official", "url": "https://e/zh.json",
                       "ext": "json", "lang": "zh", "name": "\u4e2d\u6587"}])
    with mock.patch.object(vd, "_fetch_text", lambda url, opts, referer="": bili):
        got, err = vd.platform_subtitle(info, args, opts)
    eq(err, "", "official subtitle fetch has no error")
    eq(got["kind"], "platform-subtitle", "official subtitle kind")
    check("\u4f60\u597d" in got["text"], "official subtitle text parsed")
    eq(got["detail"]["lang"], "zh", "subtitle detail language")
    check("url" not in got["detail"], "signed subtitle URL not stored in output")

    auto_only = make_info([{"kind": "auto", "url": "https://e/auto.json",
                            "ext": "json", "lang": "zh"}])
    got2, err2 = vd.platform_subtitle(auto_only, args, opts)
    eq(got2, None, "auto captions refused by default")
    check("allow-auto-captions" in err2, "refusal tells how to opt in")

    args_allow = SimpleNamespace(subtitle_lang="zh", allow_auto_captions=True)
    with mock.patch.object(vd, "_fetch_text",
                           lambda url, opts, referer="": bili):
        got3, err3 = vd.platform_subtitle(auto_only, args_allow, opts)
    eq(err3, "", "allowed auto caption fetch ok")
    eq(got3["kind"], "platform-auto", "auto caption kind recorded")

    no_subs = make_info([])
    got4, err4 = vd.platform_subtitle(no_subs, args, opts)
    eq(got4, None, "no subtitle tracks")
    check(bool(err4), "no subtitle track explains why")

    with mock.patch.object(vd, "_fetch_text",
                           lambda url, opts, referer="": "garbage"):
        got5, err5 = vd.platform_subtitle(info, args, opts)
    eq(got5, None, "unparsable subtitle rejected")
    check("parse" in err5.lower() or "\u89e3\u6790" in err5,
          "unparsable subtitle error mentions parsing")

    def boom(url, opts, referer=""):
        raise RuntimeError("network down")

    with mock.patch.object(vd, "_fetch_text", boom):
        got6, err6 = vd.platform_subtitle(info, args, opts)
    eq(got6, None, "subtitle download failure isolated")
    check("down" in err6.lower() or "\u4e0b\u8f7d" in err6,
          "download failure error is human readable")


def test_local_and_user_text(tmpdir):
    src = os.path.join(tmpdir, "a.mp4")
    open(src, "wb").close()
    info = base.media_info(platform="local", adapter="local",
                           source_type=base.SOURCE_LOCAL,
                           status=base.STATUS_OK, duration=10.0,
                           playlist={"type": "file", "url": src},
                           extra={"path": src})
    srt = "1\n00:00:01,000 --> 00:00:02,000\n\u4f60\u597d\n"
    args = SimpleNamespace(subtitle_lang="zh")
    with mock.patch.object(vd.es, "obtain_text",
                           lambda path, tmp, opts:
                           (srt, {"index": 1}, "a.srt", {"duration": 10.0}, "")):
        got, err = vd.local_subtitle(info, tmpdir, args, "ffmpeg", "ffprobe")
    eq(err, "", "local subtitle read has no error")
    eq(got["kind"], "local-subtitle", "local subtitle kind")
    check("\u4f60\u597d" in got["text"], "local subtitle text")
    eq(got["detail"]["sidecar"], "a.srt", "local sidecar recorded")

    with mock.patch.object(vd.es, "obtain_text",
                           lambda path, tmp, opts: ("", None, None, None, "none")):
        got2, err2 = vd.local_subtitle(info, tmpdir, args, "ffmpeg", "ffprobe")
    eq(got2, None, "no local subtitle track")
    check(bool(err2), "no local subtitle explains why")

    plain = os.path.join(tmpdir, "official.txt")
    with open(plain, "w", encoding="utf-8") as fh:
        fh.write("\u5b98\u65b9\u6587\u5b57\u7a3f\u3002")
    got3, err3 = vd.user_official_text(plain)
    eq(err3, "", "user official text readable")
    eq(got3["kind"], "user-file", "user file kind")
    eq(got3["detail"]["parsed_as"], "plain-text", "plain text recognised")
    eq(got3["segs"], [], "plain text has no timeline")

    timed = os.path.join(tmpdir, "official.srt")
    with open(timed, "w", encoding="utf-8") as fh:
        fh.write(srt)
    got4, _err4 = vd.user_official_text(timed)
    eq(got4["detail"]["parsed_as"], "timed-cues", "timed cues recognised")
    eq(len(got4["segs"]), 1, "timed cue parsed for user file")

    empty = os.path.join(tmpdir, "empty.txt")
    open(empty, "w", encoding="utf-8").close()
    got5, err5 = vd.user_official_text(empty)
    eq(got5, None, "empty user file rejected")
    check(bool(err5), "empty user file explains why")


def test_resolve_text_source():
    eq(vd.resolve_text_source(SimpleNamespace(text_source=None, mode="official"),
                              "official"), "file", "official mode -> file")
    eq(vd.resolve_text_source(SimpleNamespace(text_source=None,
                                             mode="transcript"),
                              "transcript"), "asr", "transcript mode -> asr")
    eq(vd.resolve_text_source(SimpleNamespace(text_source=None, mode="auto"),
                              "auto"), "auto", "auto mode -> auto")
    eq(vd.resolve_text_source(SimpleNamespace(text_source="subtitle",
                                             mode="official"), "official"),
       "subtitle", "explicit --text-source wins")


def test_qc_window_regression(tmpdir):
    windowed = os.path.join(tmpdir, "windowed.json")
    with open(windowed, "w", encoding="utf-8") as fh:
        json.dump({"duration": 80.0,
                   "window": {"start": 60.0, "end": 80.0, "seconds": 20.0},
                   "timestamps": True,
                   "segments": [{"s": 60.0, "e": 79.54, "t": "\u6d4b\u8bd5"}],
                   "text": "\u6d4b\u8bd5"}, fh, ensure_ascii=False)
    row = qc.check(windowed, qc.DEFAULT_GAP, qc.DEFAULT_TAIL)
    eq(row["status"], "OK", "windowed transcript passes QC")
    check(any("window" in w for w in row["warn"]),
          "short window density warning recorded, not a failure")

    legacy = os.path.join(tmpdir, "legacy.json")
    with open(legacy, "w", encoding="utf-8") as fh:
        json.dump({"duration": 20.0, "timestamps": True,
                   "segments": [{"s": 60.0, "e": 79.54, "t": "\u6d4b\u8bd5"}],
                   "text": "\u6d4b\u8bd5"}, fh, ensure_ascii=False)
    row2 = qc.check(legacy, qc.DEFAULT_GAP, qc.DEFAULT_TAIL)
    eq(row2["status"], "REVIEW", "legacy relative duration with absolute segments fails")
    check(row2["red"], "legacy timestamp mismatch is a red flag")
    check("TAIL" in " ".join(row2["red"]), "negative tail gap reported")

    plain = os.path.join(tmpdir, "plain.json")
    with open(plain, "w", encoding="utf-8") as fh:
        json.dump({"duration": 20.0, "timestamps": True,
                   "segments": [{"s": 0.0, "e": 10.0, "t": "x"}],
                   "text": "x"}, fh, ensure_ascii=False)
    eq(qc.check(plain, qc.DEFAULT_GAP, qc.DEFAULT_TAIL)["status"], "OK",
       "ordinary transcript unaffected by window code")


def test_build_digest(tmpdir):
    args = digest_args(tmpdir)
    info = make_info()
    primary = {"text": "\u4f60\u597d\u3002\u4e16\u754c\u3002",
               "segs": [{"s": 10.0, "e": 12.0, "t": "\u4f60\u597d"},
                        {"s": 12.0, "e": 14.0, "t": "\u4e16\u754c"}],
               "kind": "asr", "detail": {"lang": "zh"}}
    transcript = {"text": "\u5f55\u97f3\u7a3f\u7b2c\u4e00\u53e5\u8db3\u591f\u957f\u3002"
                            "\u5f55\u97f3\u7a3f\u7b2c\u4e8c\u53e5\u8db3\u591f\u957f\u3002",
                  "segments": []}
    frames = {"count": 2, "index": "C:/frames/index.json",
              "items": [{"time": 13.0, "file": "f_0013.jpg"}]}
    data = vd.build_digest(args, info, 120.0, 10.0, 40.0, primary, None,
                           transcript, "C:/t.json", {"status": "OK"}, frames, [])
    eq(data["schema_version"], "digest-1", "digest schema version")
    eq(data["target"], "https://x", "digest target")
    eq(data["duration"], 120.0, "digest full duration")
    eq(data["range"]["seconds"], 30.0, "digest range seconds")
    eq(data["range"]["timeline"], "original", "digest keeps original timeline")
    eq(data["text_source"]["kind"], "asr", "digest text source kind")
    eq(data["timestamps"], True, "digest timestamps flag")
    eq(data["transcript_path"], "C:/t.json", "digest transcript path")
    eq(data["qc"]["asr"], {"status": "OK"}, "digest carries ASR QC")
    eq(data["error"], None, "digest has no error")
    eq(data["summary"]["visual"]["available"], False,
       "digest does not pretend to understand frames")
    check(data["summary"]["combined"]["available"], "digest combined summary")
    eq(data["frames"]["count"], 2, "digest frame count")

    lines = vd.build_md(data)
    check(isinstance(lines, list) and lines, "build_md returns lines")
    text = "".join(lines)
    check("# t" in text, "markdown has tag heading")
    check("\u8bed\u97f3\u6458\u8981" in text, "markdown has speech summary section")
    check("\u4e0d\u91cd\u590d\u5217\u51fa" in text,
          "markdown does not repeat an identical combined summary")
    check("\u753b\u9762\u6458\u8981\u4e0d\u53ef\u7528" in text,
          "markdown says frame understanding is unavailable")
    check("f_0013" in text or "index.json" in text, "markdown references frames")


def main():
    with tempfile.TemporaryDirectory(prefix="asr_digest_test_") as tmpdir:
        test_parse_json_subtitles()
        test_parse_ttml_ass()
        test_pick_subtitle()
        test_assess_text()
        test_summary()
        test_summary_quality()
        test_platform_subtitle()
        test_local_and_user_text(tmpdir)
        test_resolve_text_source()
        test_qc_window_regression(tmpdir)
        test_build_digest(tmpdir)
    print("\nrun_digest_unit: %d passed, %d failed" % (PASS, len(FAILS)))
    if FAILS:
        for f in FAILS:
            print("FAIL: " + f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
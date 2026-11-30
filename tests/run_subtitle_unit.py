# -*- coding: utf-8 -*-
"""Offline tests for scripts/to_subtitle.py (no media, no network).

The exporter is pure JSON in / text out, so every rule can be checked directly:
millisecond rounding, >99 h timestamps, cue-text collapsing, WebVTT escaping,
invalid-segment skipping (never silent repair), no overwrite of an existing
subtitle, and the source JSON staying byte-identical.

Run: python tests/run_subtitle_unit.py
"""
import contextlib
import hashlib
import io
import json
import math
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for path in (ROOT, os.path.join(ROOT, "scripts")):
    if path not in sys.path:
        sys.path.insert(0, path)

import to_subtitle as ts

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


def sample_doc(segments=None, **extra):
    doc = {"tag": "demo", "duration": 12.5,
           "task_status": "completed", "task_reasons": [],
           "segments": segments if segments is not None else [
               {"s": 0.0, "e": 1.234, "t": "第一句。"},
               {"s": 2.0, "e": 3.5, "t": "第二句，带标点。"},
           ]}
    doc.update(extra)
    return doc


def write_json(tmp, name, data):
    path = os.path.join(tmp, name)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    return path


def digest(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def test_ms_rounding():
    eq(ts.to_ms(0), 0, "zero seconds")
    eq(ts.to_ms(1.234), 1234, "1.234 s")
    eq(ts.to_ms(12.345), 12345, "12.345 s keeps .345")
    eq(ts.to_ms(1.2345), 1234, "round() is used, not truncation/format")
    for bad in ("1.5", None, True, False, -1.0, float("nan"), float("inf"),
                float("-inf"), [1]):
        eq(ts.to_ms(bad), None, "unrepresentable value %r -> None" % (bad,))


def test_stamp():
    eq(ts.stamp(0), "00:00:00,000", "SRT zero")
    eq(ts.stamp(0, vtt=True), "00:00:00.000", "VTT zero")
    eq(ts.stamp(3723456), "01:02:03,456", "SRT one hour")
    eq(ts.stamp(3723456, vtt=True), "01:02:03.456", "VTT one hour")
    eq(ts.stamp(360000000), "100:00:00,000", "hours are not capped at 99")
    eq(ts.stamp(59999), "00:00:59,999", "last millisecond of a minute")
    try:
        ts.stamp(-1)
        check(False, "negative stamp must raise")
    except ValueError:
        check(True, "negative stamp raises")


def test_clean_text():
    eq(ts.clean_text(None), "", "None text is empty")
    eq(ts.clean_text("a\r\nb\n\nc"), "a b c", "line breaks collapse to spaces")
    eq(ts.clean_text("  前后空白  "), "前后空白", "outer whitespace stripped")
    eq(ts.clean_text("中文，标点！保留"), "中文，标点！保留", "Chinese punctuation kept")
    eq(ts.clean_text("a\tb"), "a\tb", "tabs are not a cue break")
    eq(ts.escape_vtt("a<b>&c --> d"), "a&lt;b&gt;&amp;c --&gt; d",
       "VTT escaping neutralises markup and the cue separator")


def test_load_segments_valid():
    doc = sample_doc([{"s": 0.0, "e": 1.0, "t": "x"},
                      {"start": 2.0, "end": 3.0, "text": "y"}])
    cues, skipped = ts.load_segments(doc)
    eq(skipped, [], "valid segments are not skipped")
    eq(len(cues), 2, "start/end/text aliases are accepted")
    eq(cues[1], {"s": 2000, "e": 3000, "t": "y"}, "aliases become ms cues")
    check("c" not in cues[1], "confidence is not invented")


def test_load_segments_invalid():
    doc = sample_doc([
        {"s": 0.0, "e": 1.0, "t": "ok"},
        {"s": 2.0, "e": 3.0, "t": "also ok"},
        {"s": -1.0, "e": 1.0, "t": "negative"},
        {"s": 1.0, "e": float("nan"), "t": "nan end"},
        {"s": 4.0, "e": 3.0, "t": "end before start"},
        {"s": 3.0001, "e": 3.0002, "t": "zero length after rounding"},
        {"s": 4.0, "e": 5.0, "t": "   "},
        {"s": 1.5, "e": 2.5, "t": "start goes backwards"},
        "not a dict",
    ])
    cues, skipped = ts.load_segments(doc)
    eq(len(cues), 2, "only the representable cues survive")
    eq(len(skipped), 7, "every bad segment is counted, none repaired")
    reasons = " ".join(item["reason"] for item in skipped)
    for word in ("negative", "non-finite", "end <= start", "empty cue text",
                 "out of order", "not an object"):
        check(word in reasons, "skip reason mentions %r" % word)


def test_load_segments_does_not_mutate():
    doc = sample_doc()
    before = json.dumps(doc, ensure_ascii=False, sort_keys=True)
    ts.load_segments(doc)
    eq(json.dumps(doc, ensure_ascii=False, sort_keys=True), before,
       "source document is not modified")


def test_build_srt():
    cues = [{"s": 0, "e": 1234, "t": "第一句。"},
            {"s": 2000, "e": 3500, "t": "第二句。"}]
    text = ts.build_srt(cues)
    eq(text.split("\n")[0], "1", "SRT cue numbering starts at 1")
    check("00:00:00,000 --> 00:00:01,234" in text, "SRT start/end line")
    check("2\n00:00:02,000 --> 00:00:03,500" in text, "second cue numbered 2")
    check("\n\n3\n" not in text, "no phantom third cue")
    check(text.endswith("\n"), "SRT ends with a newline")


def test_build_vtt():
    cues = [{"s": 0, "e": 1500, "t": "a<b>&c --> d"}]
    text = ts.build_vtt(cues)
    check(text.startswith("WEBVTT\n"), "VTT starts with the WEBVTT header")
    check("00:00:00.000 --> 00:00:01.500" in text, "VTT timestamps use dots")
    check("&lt;b&gt;&amp;c --&gt; d" in text, "VTT payload is escaped")
    check("<b>" not in text, "no raw markup leaks into VTT")


def test_export_and_no_overwrite():
    with tempfile.TemporaryDirectory(prefix="subunit_") as tmp:
        path = write_json(tmp, "demo.json", sample_doc())
        original = digest(path)
        opts = {"out_dir": "", "force": False, "formats": ("srt", "vtt")}
        rec = ts.export_one(path, opts)
        eq(rec["error"], "", "clean export has no error")
        eq(rec["cues"], 2, "both cues exported")
        srt = os.path.join(tmp, "demo.srt")
        vtt = os.path.join(tmp, "demo.vtt")
        check(os.path.isfile(srt) and os.path.isfile(vtt), "both files written")
        eq(digest(path), original, "source JSON bytes are untouched")
        check(not os.path.exists(srt + ".tmp"), "atomic write leaves no .tmp")

        with open(srt, "w", encoding="utf-8") as fh:
            fh.write("SOURCE SIDECAR")
        rec = ts.export_one(path, opts)
        eq(rec["outputs"], [], "existing subtitle is not overwritten by default")
        with open(srt, encoding="utf-8") as fh:
            eq(fh.read(), "SOURCE SIDECAR", "sidecar content survived")
        opts_force = dict(opts, force=True)
        rec = ts.export_one(path, opts_force)
        eq(len(rec["outputs"]), 2, "--force replaces both files")
        with open(srt, encoding="utf-8") as fh:
            check("00:00:00,000 --> 00:00:01,234" in fh.read(),
                  "--force wrote the real subtitles")


def test_export_partial_and_notes():
    with tempfile.TemporaryDirectory(prefix="subunit_") as tmp:
        doc = sample_doc([{"s": 0.0, "e": 1.0, "t": "ok"},
                          {"s": -1.0, "e": 2.0, "t": "bad"}],
                         task_status="partial",
                         task_reasons=["窗口不完整"])
        path = write_json(tmp, "part.json", doc)
        opts = {"out_dir": "", "force": False, "formats": ("srt",)}
        rec = ts.export_one(path, opts)
        eq(len(rec["skipped"]), 1, "one bad segment skipped")
        notes = " | ".join(rec["notes"])
        check("partial" in notes, "source task_status is surfaced")
        check("窗口不完整" in notes, "source task reason is surfaced")
        eq(ts.fail_count([rec]), 1, "a skipped segment makes the run non-clean")
        eq(ts.fail_count([]), 2, "nothing written is exit 2")
        eq(ts.fail_count([{"error": "", "skipped": [], "outputs": ["x"]}]), 0,
           "clean single export is exit 0")


def test_out_dir_and_cli():
    with tempfile.TemporaryDirectory(prefix="subunit_") as tmp:
        path = write_json(tmp, "online.json", sample_doc())
        out_dir = os.path.join(tmp, "subs")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = ts.main([path, "--format", "vtt", "--out-dir", out_dir])
        eq(code, 0, "CLI export exits 0")
        check(os.path.isfile(os.path.join(out_dir, "online.vtt")),
              "--out-dir receives <stem>.vtt")
        check(not os.path.isfile(os.path.join(out_dir, "online.srt")),
              "--format vtt writes only VTT")

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = ts.main([path, "--out-dir", out_dir, "--format", "both",
                            "--force", "--json"])
        report = json.loads(buf.getvalue())
        eq(code, 0, "--json export exits 0")
        eq(len(report), 1, "one report row per input")
        check(report[0]["outputs"], "report lists written files")


def main():
    test_ms_rounding()
    test_stamp()
    test_clean_text()
    test_load_segments_valid()
    test_load_segments_invalid()
    test_load_segments_does_not_mutate()
    test_build_srt()
    test_build_vtt()
    test_export_and_no_overwrite()
    test_export_partial_and_notes()
    test_out_dir_and_cli()
    print("%d assertions, %d failures." % (PASS, len(FAILS)))
    if FAILS:
        print("FAILED:")
        for failure in FAILS:
            print("  -", failure)
        sys.exit(1)
    print("All assertions passed. No network / model / GPU / ffmpeg required.")


if __name__ == "__main__":
    main()

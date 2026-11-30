# -*- coding: utf-8 -*-
"""Offline tests for the shared task_status contract and each engine's verdict.

Why this exists: a JSON/MD pair and exit code 0 are not proof of success. The
top-level task_status must distinguish "complete" from "known incomplete"
(missing windows / short coverage), "needs a human" (unreliable timeline,
disagreeing sources) and "failed" (nothing usable). These are pure helpers, so
the tests need no ffmpeg, no model, no network and no GPU.

Run: python tests/run_status_unit.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for path in (ROOT, os.path.join(ROOT, "scripts")):
    if path not in sys.path:
        sys.path.insert(0, path)

import batch_transcribe as bt
import extract_subs as es
import merge_sources as mrg
import ocr_subs as ocr
import task_status as ts
import transcribe as tr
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
    check(got == want, "%s\n    got:  %r\n    want: %r" % (label, got, want))


def status_of(pair):
    return pair.get("task_status")


def reasons_of(pair):
    return pair.get("task_reasons")


def digest(**overrides):
    base = {
        "text": "这是一段可以核对全文的文字稿。",
        "segments": [{"s": 0.0, "e": 5.0, "t": "这是一段文字。"}],
        "text_source": {"kind": "asr", "confidence": "high",
                        "time_aligned": True, "coverage": 0.97,
                        "reliable_full_text": True},
        "frames": {"count": 4},
        "qc": {"asr": None, "text": None},
    }
    base.update(overrides)
    return base


def test_vocabulary():
    eq(ts.VALUES, ("completed", "partial", "needs_review", "failed"),
       "vocabulary order is the documented one")
    for value in ts.VALUES:
        pair = ts.normalize(value)
        eq(pair, {"task_status": value, "task_reasons": []},
           "normalize(%r)" % value)
    try:
        ts.normalize("ok")
        check(False, "unknown status must raise, not pass through")
    except ValueError:
        check(True, "unknown status raises")
    pair = ts.normalize("partial", ["  a  ", "a", "", None, "b"])
    eq(reasons_of(pair), ["a", "b"], "reasons are stripped and de-duplicated")
    eq(ts.worst(["completed", "partial", "completed"]), "partial", "worst picks partial")
    eq(ts.worst(["partial", "needs_review", "failed"]), "failed", "failed is worst")
    status, reasons = ts.combine("completed", [], "partial", ["x"])
    eq((status, reasons), ("partial", ["x"]), "combine raises severity")
    status, reasons = ts.combine("needs_review", ["a"], "partial", ["b", "a"])
    eq((status, reasons), ("needs_review", ["a", "b"]),
       "combine never lowers severity; reasons union in order")


def test_transcribe_status():
    eq(status_of(tr.judge_task([{"s": 0, "e": 1, "t": "x"}])), "completed",
       "non-empty transcript is completed")
    pair = tr.judge_task([])
    eq(status_of(pair), "needs_review", "empty transcript is not success")
    check(bool(reasons_of(pair)), "empty transcript carries a reason")


def test_subtitle_status():
    eq(status_of(es.judge_task([{"s": 0, "e": 1, "t": "x"}], 0.95)), "completed",
       "full subtitle coverage is completed")
    pair = es.judge_task([{"s": 0, "e": 1, "t": "x"}], 0.40)
    eq(status_of(pair), "partial", "half-covered subtitles are partial")
    check("40" in (reasons_of(pair) or [""])[0], "reason states the coverage")
    eq(status_of(es.judge_task([], 0.9)), "failed", "no cues is failed")
    eq(status_of(es.judge_task([{"s": 0, "e": 1, "t": "x"}], None)), "completed",
       "unknown coverage is not invented as partial")


def test_ocr_status():
    segs = [{"s": 0, "e": 1, "t": "x"}]
    eq(status_of(ocr.judge_task(segs, 0.95, False)), "completed", "clean OCR is completed")
    eq(status_of(ocr.judge_task(segs, 0.95, True)), "partial", "low coverage sampling is partial")
    pair = ocr.judge_task(segs, 0.30, True)
    eq(status_of(pair), "partial", "both OCR warnings keep status partial")
    eq(len(reasons_of(pair)), 2, "both OCR warnings are reported")
    eq(status_of(ocr.judge_task([], 0.95, False)), "failed", "unreadable band is failed")


def test_merge_status():
    eq(status_of(mrg.judge_task({"differ": 0})), "completed", "all-agree report completes")
    pair = mrg.judge_task({"differ": 3})
    eq(status_of(pair), "needs_review", "disagreements need adjudication")
    check("3" in (reasons_of(pair) or [""])[0], "disagreement count is reported")


def test_batch_status():
    eq(status_of(bt.judge_task({"total": 3, "ok": 3}, True)), "completed",
       "clean finished batch is completed")
    eq(status_of(bt.judge_task({"total": 3, "ok": 2, "failed": 1}, True)), "partial",
       "one failed file makes the batch partial")
    eq(status_of(bt.judge_task({"total": 2, "failed": 2}, True)), "failed",
       "every file failing is failed")
    eq(status_of(bt.judge_task({"total": 0}, True)), "failed", "empty batch matched nothing")
    pair = bt.judge_task({"total": 2, "ok": 1, "skipped": 1}, False)
    eq(status_of(pair), "partial", "interrupted batch is partial even without failures")
    check("interrupted" in " ".join(reasons_of(pair)), "interruption is named")


def test_digest_status():
    eq(status_of(vd.judge_task(digest(), "full")), "completed",
       "verified full text is completed")
    pair = vd.judge_task(digest(text="", segments=[],
                                text_source={"kind": "none", "reliable_full_text": False}),
                         "full")
    eq(status_of(pair), "partial", "frames-only digest is partial")
    pair = vd.judge_task(digest(text="", segments=[], frames={"count": 0}), "full")
    eq(status_of(pair), "failed", "no text and no frames is failed")
    eq(status_of(vd.judge_task(digest(frames={"count": 0}), "frames")), "failed",
       "frames-only mode with no frames is failed")
    eq(status_of(vd.judge_task(digest(), "frames")), "completed",
       "frames-only mode with frames is completed as requested")
    src = {"kind": "platform-subtitle", "confidence": "medium",
           "time_aligned": True, "coverage": 0.42, "reliable_full_text": False}
    pair = vd.judge_task(digest(text_source=src), "full")
    eq(status_of(pair), "partial", "42% subtitle coverage is partial")
    check("42" in (reasons_of(pair) or [""])[0], "digest reason states coverage")
    src = {"kind": "user-file", "confidence": "medium", "time_aligned": False,
           "coverage": None, "reliable_full_text": False}
    pair = vd.judge_task(digest(text_source=src), "full")
    eq(status_of(pair), "partial", "untimed user text is partial")
    pair = vd.judge_task(digest(qc={"asr": {"status": "ERROR"}, "text": None}), "full")
    eq(status_of(pair), "failed", "ASR QC ERROR makes the digest failed")
    pair = vd.judge_task(digest(qc={"asr": {"status": "REVIEW"}, "text": None}), "full")
    eq(status_of(pair), "needs_review", "QC REVIEW needs a human")
    pair = vd.judge_task(digest(qc={"asr": None,
                                    "text": {"status": "REVIEW"}}), "full")
    eq(status_of(pair), "needs_review", "text QC REVIEW needs a human")
    pair = vd.judge_task(digest(text_source={"kind": "asr", "confidence": "high",
                                             "time_aligned": True, "coverage": 0.30,
                                             "reliable_full_text": False},
                                qc={"asr": {"status": "ERROR"}, "text": None}), "full")
    eq(status_of(pair), "failed", "failed outranks partial")
    check("42" not in " ".join(reasons_of(pair)), "unrelated reason not injected")


def main():
    test_vocabulary()
    test_transcribe_status()
    test_subtitle_status()
    test_ocr_status()
    test_merge_status()
    test_batch_status()
    test_digest_status()
    print("%d assertions, %d failures." % (PASS, len(FAILS)))
    if FAILS:
        print("FAILED:")
        for failure in FAILS:
            print("  -", failure)
        sys.exit(1)
    print("All assertions passed. No network / model / GPU / ffmpeg required.")


if __name__ == "__main__":
    main()

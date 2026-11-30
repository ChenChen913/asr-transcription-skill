#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline unit tests for scripts/online_transcribe.py (no network, no model).

run_windows() is driven with a fake model, fake ASR and fake fetch_audio, so the
window -> absolute-timestamp mapping and the failure bookkeeping are exercised
without CUDA, a model or a network call.

Run: python tests/run_online_unit.py
"""
import argparse
import os
import sys
import tempfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for p in (ROOT, os.path.join(ROOT, "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import media_stream as ms
import online_transcribe as ot
import transcribe as tr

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


def close(got, want, label, tol=1e-6):
    check(isinstance(got, (int, float)) and abs(float(got) - float(want)) <= tol,
          "%s\n    got:  %r\n    want: %r (+-%s)" % (label, got, want, tol))


def fake_args(**kw):
    base = dict(tag="", out=os.path.join("out", "demo.json"), model="models/turbo",
                device="cpu", compute=None, language="zh", beam_size=5,
                no_vad=False, min_silence=300,
                hallucination_silence_threshold=None, no_prompt=False,
                no_fallback=False, cpu_threads=8, chunk=10.0, start=0.0,
                end=40.0, keep_audio=False, audio_dir=None, json=False, qc=False)
    base.update(kw)
    return argparse.Namespace(**base)


def fake_seg(start, end, text="段"):
    return argparse.Namespace(start=start, end=end, text=text)


def test_plan_windows():
    eq(ot.plan_windows(0.0, 25.0, 10.0, None), [(0.0, 10.0), (10.0, 20.0), (20.0, 25.0)],
       "plan splits the request into chunks")
    eq(ot.plan_windows(0.0, 100.0, 10.0, 25.0), [(0.0, 10.0), (10.0, 20.0), (20.0, 25.0)],
       "plan clamps the end to the media duration")
    eq(ot.plan_windows(5.0, 15.0, 999999.0, None), [(5.0, 15.0)],
       "oversized chunk is capped and stays one window")
    try:
        ot.plan_windows(10.0, 10.05, 10.0, None)
    except ot.JobError:
        check(True, "empty request window is rejected")
    else:
        check(False, "empty request window must be rejected")


def test_judge_status():
    seg = [fake_seg(0.0, 1.0)]
    eq(ot.judge_status([], [], [], [], 1.0), ("failed", ["没有任何窗口转写成功"]),
       "no segments means failed")
    eq(ot.judge_status(seg, [], [], [], 1.0), ("completed", []),
       "clean run is completed")
    st, why = ot.judge_status(seg, [], [[0.0, 10.0]], [], 0.8)
    eq(st, "partial", "incomplete window is partial")
    check(any("窗口不完整" in x for x in why), "partial names the incomplete window")
    st, why = ot.judge_status(seg, [(10.0, 20.0, "down")], [], [], 0.75)
    eq(st, "partial", "failed window is partial")
    check(any("失败窗口" in x for x in why), "partial names the failed window")
    st, why = ot.judge_status(seg, [], [], [], 0.5)
    eq(st, "partial", "partial coverage is partial")
    check(any("覆盖" in x for x in why), "partial names the coverage")
    unreliable = [{"start": 20.0, "end": 30.0, "issues": ["decoded 8.90s"]}]
    st, why = ot.judge_status(seg, [], [], unreliable, 0.9)
    eq(st, "needs_review", "unreliable timestamp mapping needs review")
    check(any("时间轴不可靠" in x for x in why),
          "needs_review names the timeline problem")
    eq(ot.judge_status(seg, [], [], [], 1.0, qc_status="REVIEW")[0], "needs_review",
       "qc REVIEW is escalated to needs_review")
    eq(ot.judge_status(seg, [], [], [], 1.0, qc_status="ERROR")[0], "failed",
       "qc ERROR is a failed task")

    # 3/4 windows are usable, one lost 2s and one cannot be trusted
    wins = [{"start": 0.0}, {"start": 20.0}]
    st, why = ot.judge_status(
        seg, [(30.0, 40.0, "down")], [[0.0, 10.0]], unreliable, 0.7,
        qc_status="REVIEW")
    eq(st, "needs_review", "worst issue wins over partial")
    check(any("失败窗口" in x for x in why), "keeps every reason for the report")


def fake_fetch(calls):
    # media_stream.fetch_audio contract: intervals are ABSOLUTE on the source
    # timeline (a 20-30 window with a hole at 25 says [25, 26]), never
    # relative to the window start.
    def fetch(info, ws, we, wav, opts):
        calls.append((ws, we))
        if ws >= 30.0:
            raise RuntimeError("segment server closed the connection")
        out = {"method": "hls", "wav": wav,
               "covered_start": ws, "covered_end": we,
               "segments": 3, "bytes": 1500, "warnings": [],
               "incomplete": False, "missing_intervals": [],
               "audio_seconds": we - ws, "audio_intervals": [[ws, we]],
               "missing_segments": 0,
               "timeline": {"placement": "playlist", "reliable": True,
                            "incomplete": False, "missing_intervals": [],
                            "issues": [], "discontinuity_crossed": False}}
        if ws == 0.0:
            out.update(incomplete=True, missing_segments=1, audio_seconds=8.0,
                       missing_intervals=[[4.0, 6.0]],
                       audio_intervals=[[0.0, 4.0], [6.0, 8.0]],
                       missing_fragments=[{"start": 4.0, "end": 6.0, "seq": 2,
                                           "error": "boom"}],
                       missing_fragments_truncated=False,
                       timeline={"placement": "playlist", "reliable": True,
                                 "incomplete": True, "missing_intervals": [[4.0, 6.0]],
                                 "issues": [], "discontinuity_crossed": False},
                       warnings=["窗口不完整：4.0-6.0 s 以静音占位"])
        elif ws == 20.0:
            out.update(incomplete=True, missing_segments=1, audio_seconds=9.0,
                       missing_intervals=[[25.0, 26.0]],
                       audio_intervals=[[20.0, 25.0], [26.0, 29.0]],
                       timeline={"placement": "playlist", "reliable": False,
                                 "incomplete": True, "missing_intervals": [[25.0, 26.0]],
                                 "issues": ["decoded 8.90s vs 10.00s requested"],
                                 "discontinuity_crossed": True},
                       warnings=["时间轴不可靠"])
        return out
    return fetch


def test_run_windows_mapping(tmpdir):
    args = fake_args()
    calls = []

    def fake_asr(model, wav, a, prompt):
        return [fake_seg(1.0, 2.0)], {"language": "zh"}

    with mock.patch.object(ot.tr, "build_model", lambda *a, **k: object()), \
         mock.patch.object(ot.tr, "transcribe", fake_asr), \
         mock.patch.object(ms, "fetch_audio", fake_fetch(calls)):
        result = ot.run_windows(None, [(0.0, 10.0), (10.0, 20.0),
                                       (20.0, 30.0), (30.0, 40.0)],
                                args, {}, tmpdir, "prompt")

    eq([(x["s"], x["e"]) for x in result["items"]],
       [(1.0, 2.0), (11.0, 12.0), (21.0, 22.0)],
       "window offsets are added to every segment timestamp")
    eq(len(result["rows"]), 3, "failed window has no row")
    eq(len(result["failed"]), 1, "failed window is recorded")
    check("取音频失败" in result["failed"][0][2],
          "failed window carries the fetch error")
    eq(result["rows"][0]["incomplete"], True, "row records the incomplete window")
    eq(result["rows"][0]["missing_intervals"], [[4.0, 6.0]],
       "row keeps the window's absolute missing intervals (fetch_audio contract)")
    eq(result["rows"][0]["timeline"]["placement"], "playlist",
       "row keeps the timeline block")
    eq(result["missing_intervals"], [[4.0, 6.0], [25.0, 26.0]],
       "missing intervals are merged on the absolute timeline")
    eq(result["audio_spans"],
       [[0.0, 4.0], [6.0, 8.0], [10.0, 25.0], [26.0, 29.0]],
       "decoded spans are merged on the absolute timeline")
    close(result["covered_total"], 27.0, "covered total counts real audio only")
    close(result["requested_seconds"], 40.0, "requested seconds are recorded")
    eq(result["incomplete_windows"], [[0.0, 10.0], [20.0, 30.0]],
       "incomplete windows are listed")
    eq(len(result["unreliable_windows"]), 1, "unreliable window is listed")
    eq(result["unreliable_windows"][0]["issues"],
       ["decoded 8.90s vs 10.00s requested"], "unreliable window keeps its issue")
    eq(result["discontinuity_crossed"], True, "discontinuity flag is aggregated")
    eq(result["timeline_start"], 0.0, "timeline start")
    eq(result["timeline_end"], 30.0, "timeline end")
    eq(calls, [(0.0, 10.0), (10.0, 20.0), (20.0, 30.0), (30.0, 40.0)],
       "every planned window was requested")
    eq(sorted(os.listdir(tmpdir)), [], "window WAVs are removed by default")


def test_run_windows_reuses_args_on_every_window(tmpdir):
    """Regression: the per-window interval loops reused the name `a`, which held
    the ASR argparse.Namespace. From window 2 on, `a` was a float and
    tr.transcribe() died with "'float' object has no attribute 'language'".

    The fake ASR below reads a.language exactly like the real transcribe() does,
    so the shadowing is caught without a model or a network call.
    """
    args = fake_args()
    seen = []

    def fake_asr(model, wav, a, prompt):
        seen.append(getattr(a, "language", "<missing>"))
        return [fake_seg(0.0, 1.0)], {"language": "zh"}

    with mock.patch.object(ot.tr, "build_model", lambda *a, **k: object()), \
         mock.patch.object(ot.tr, "transcribe", fake_asr), \
         mock.patch.object(ms, "fetch_audio", fake_fetch([])):
        result = ot.run_windows(None, [(0.0, 10.0), (10.0, 20.0)],
                                args, {}, tmpdir, "prompt")

    eq(seen, ["zh", "zh"], "every window receives the ASR namespace, not a float")
    eq(result["failed"], [], "no window fails on the second iteration")
    eq(len(result["items"]), 2, "both windows produce segments")


def test_summarize(tmpdir):
    args = fake_args()
    cols = {"device": "cpu", "compute": "int8", "fallback": None,
            "fallback_load_s": None, "load_s": 1.0, "asr_s": 3.0,
            "dll_dirs": []}
    rows = [{"start": 0.0, "end": 10.0, "method": "hls", "covered_start": 0.0,
             "covered_end": 10.0, "segments": 3, "missing_segments": 1,
             "bytes": 1500, "audio_seconds": 8.0, "incomplete": True,
             "missing_intervals": [[4.0, 6.0]], "missing_fragments": [],
             "missing_fragments_truncated": False, "timeline": {},
             "asr_s": 1.0, "asr_segments": 1, "warnings": []}]
    result = dict(cols, items=[{"s": 0.0, "e": 1.0, "t": "你好"}],
                  rows=rows, warnings=[], failed=[],
                  covered_total=8.0, audio_spans=[[0.0, 4.0], [6.0, 8.0]],
                  missing_intervals=[[4.0, 6.0]], missing_segments=1,
                  incomplete_windows=[[0.0, 10.0]], unreliable_windows=[],
                  discontinuity_crossed=False, requested_seconds=10.0,
                  timeline_start=0.0, timeline_end=10.0)
    info = {"platform": "test", "platform_label": "测试平台",
            "source_type": "hls", "adapter": "test", "url": "https://h/x",
            "media_id": "x", "title": "t", "author": "", "published": "",
            "duration": 10.0, "thumbnail": "", "status": "ok",
            "video_streams": [], "audio_streams": [], "subtitles": [],
            "login_required": False,
            "playlist": {"type": "hls", "segment_count": 3, "encrypted": False,
                         "duration": 10.0}}
    data = ot.summarize(result["items"], result["covered_total"], result["asr_s"],
                        "prompt", args, info, [(0.0, 10.0)], result, 0.0, 10.0)
    eq(data["task_status"], "partial", "one incomplete window is a partial task")
    check(any("窗口不完整" in x for x in data["task_reasons"]),
          "summary carries the partial reason")
    eq(data["timeline"]["missing_intervals"], [[4.0, 6.0]],
       "timeline block keeps missing intervals")
    close(data["timeline"]["missing_audio_s"], 2.0, "missing audio seconds")
    close(data["timeline"]["coverage_ratio"], 0.8, "coverage ratio")
    eq(data["timeline"]["complete"], False, "timeline is incomplete")
    eq(data["timeline"]["reliable"], True, "download holes do not break reliability")
    eq(data["window"]["incomplete"], True, "window block flags the hole")
    eq(data["window"]["seconds"], 8.0, "window seconds is real audio, not the request")
    eq(data["duration"], 10.0, "duration stays the end of the original timeline")
    eq(data["segments"], [{"s": 0.0, "e": 1.0, "t": "你好"}],
       "segments are kept unchanged on the original timeline")
    eq(data["error"], None, "legacy error key stays None for a written file")
    eq(data["windows"][0]["incomplete"], True, "per-window facts survive")

    clean_rows = [{"start": 0.0, "end": 10.0, "method": "hls",
                   "covered_start": 0.0, "covered_end": 10.0, "segments": 2,
                   "missing_segments": 0, "bytes": 900, "audio_seconds": 10.0,
                   "incomplete": False, "missing_intervals": [],
                   "missing_fragments": [], "missing_fragments_truncated": False,
                   "timeline": {}, "asr_s": 1.0, "asr_segments": 1,
                   "warnings": []}]
    clean = dict(cols, items=[{"s": 0.5, "e": 1.5, "t": "好"}],
                 rows=clean_rows, warnings=[], failed=[],
                 covered_total=10.0, audio_spans=[[0.0, 10.0]],
                 missing_intervals=[], missing_segments=0,
                 incomplete_windows=[], unreliable_windows=[],
                 discontinuity_crossed=False, requested_seconds=10.0,
                 timeline_start=0.0, timeline_end=10.0)
    data2 = ot.summarize(clean["items"], clean["covered_total"], clean["asr_s"],
                         "prompt", args, info, [(0.0, 10.0)], clean, 0.0, 10.0)
    eq(data2["task_status"], "completed", "clean window is completed")
    eq(data2["task_reasons"], [], "completed task has no reasons")
    eq(data2["timeline"]["complete"], True, "clean timeline is complete")


def main():
    with tempfile.TemporaryDirectory(prefix="asr_online_test_") as tmpdir:
        test_plan_windows()
        test_judge_status()
        test_run_windows_mapping(tmpdir)
        test_run_windows_reuses_args_on_every_window(tmpdir)
        test_summarize(tmpdir)
    print("\nrun_online_unit: %d passed, %d failed" % (PASS, len(FAILS)))
    if FAILS:
        for f in FAILS:
            print("FAIL: " + f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

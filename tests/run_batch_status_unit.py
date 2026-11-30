# -*- coding: utf-8 -*-
"""Offline tests for the batch -> per-file task_status inheritance.

Why this suite exists: up to v1.4 the batch judged a file by its exit code
and whether the JSON/MD pair existed. A file can satisfy both and still be
task_status=needs_review (empty transcript), and the batch then reported the
whole run as completed. Every scenario here drives bt.main() end to end with
a *fake* transcribe.py and asserts on the final _batch/summary.json - not on
one helper - so the verdict a user actually reads is what is tested.

Scenarios (v1.5 brief):
  A all completed            -> completed
  B one needs_review (exit 0, pair complete) -> needs_review, never completed
  C one failed + two ok      -> partial
  D one needs_review with a reason -> needs_review, reason preserved
  E all failed / all timeout -> failed
  F interrupted mid-batch    -> at least partial, finished=false
  G legacy JSON without task_status -> inferred per field, never assumed
  H output incomplete (no MD / unparsable JSON) -> failed, not ok

Run: python tests/run_batch_status_unit.py
"""
import importlib.util
import io
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BATCH = os.path.join(ROOT, "scripts", "batch_transcribe.py")
SPEC = importlib.util.spec_from_file_location("batch_status_module", BATCH)
bt = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bt)

checks = [0]
failures = []


def ok(cond, label):
    checks[0] += 1
    if not cond:
        failures.append(label)


def eq(got, want, label):
    ok(got == want, "%s: got %r want %r" % (label, got, want))


def touch(path, payload="x"):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(payload if isinstance(payload, str) else json.dumps(payload))


def write_pair(out_dir, key, doc, md="# legacy\n"):
    touch(os.path.join(out_dir, key + ".json"), json.dumps(doc, ensure_ascii=False))
    touch(os.path.join(out_dir, key + ".md"), md)


def make_input(tmp, name, modes):
    src = os.path.join(tmp, name)
    for fname, mode in modes.items():
        touch(os.path.join(src, fname), mode)
    return src


def load_summary(out_dir):
    with open(os.path.join(out_dir, "_batch", "summary.json"), encoding="utf-8") as fh:
        return json.load(fh)


# Stands in for transcribe.py. The "wav" content names the behaviour, so a
# test can flip one file from ok to needs_review by rewriting four bytes.
FAKE_TRANSCRIBE = r'''# -*- coding: utf-8 -*-
import argparse, json, os, sys, time
ap = argparse.ArgumentParser()
for flag in ("--wav", "--model", "--out", "--tag", "--device", "--compute",
             "--language"):
    ap.add_argument(flag)
a = ap.parse_args()
mode = open(a.wav, encoding="utf-8").read().strip()
md = os.path.splitext(a.out)[0] + ".md"

def emit(doc, write_md=True):
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False)
    if write_md:
        with open(md, "w", encoding="utf-8") as fh:
            fh.write("# t\n")
    sys.exit(0)

base = {"duration": 4.0, "text": "", "error": None, "device": "cuda",
        "rtf_x": 9.0, "load_s": 1.0, "asr_s": 0.4, "fallback": None}
seg = [{"s": 0.0, "e": 4.0, "t": "你好"}]

if mode == "fail":
    sys.stderr.write("CUDA error: no CUDA-capable device is detected\n")
    sys.exit(3)
if mode == "timeout":
    time.sleep(60)
    sys.exit(0)
if mode == "jsononly":
    emit(dict(base, segments=[], task_status="completed", task_reasons=[]),
         write_md=False)
if mode == "badjson":
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write("{not json")
    with open(md, "w", encoding="utf-8") as fh:
        fh.write("# t\n")
    sys.exit(0)
if mode == "truncjson":
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write('{"duration": 4.0, "segments": [')
    with open(md, "w", encoding="utf-8") as fh:
        fh.write("# t\n")
    sys.exit(0)
if mode == "review":
    emit(dict(base, segments=[], task_status="needs_review",
              task_reasons=["transcript is empty: verify the audio contains speech"]))
if mode == "review_seg":
    emit(dict(base, segments=seg, text="你好", task_status="needs_review",
              task_reasons=["时间轴不可靠：解码结果与请求区间不一致"]))
if mode == "partial":
    emit(dict(base, segments=seg, text="你好", task_status="partial",
              task_reasons=["窗口不完整：1 个窗口缺失分片"]))
if mode == "declared_failed":
    emit(dict(base, segments=[], task_status="failed",
              task_reasons=["没有任何窗口转写成功"]))
emit(dict(base, segments=seg, text="你好", task_status="completed", task_reasons=[]))
'''


def run_main(argv, script):
    """Call bt.main() in-process; returns (exit_code, captured stdout).

    A KeyboardInterrupt raised inside the loop propagates out of main() just
    like a real Ctrl-C would out of the CLI; it is reported as "interrupted".
    """
    old_argv, old_script, old_out = sys.argv, bt.TRANSCRIBE, sys.stdout
    buf = io.StringIO()
    code = 0
    bt.TRANSCRIBE = script
    sys.argv = ["batch_transcribe.py"] + argv
    try:
        sys.stdout = buf
        try:
            bt.main()
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
        except KeyboardInterrupt:
            code = "interrupted"
    finally:
        sys.stdout = old_out
        sys.argv = old_argv
        bt.TRANSCRIBE = old_script
    return code, buf.getvalue()


def row(summary, key):
    return next(r for r in summary["results"] if r["key"] == key)


# ------------------------------------------------------------ unit: rules ---

def test_infer_task_status():
    # declared values win, reasons are cleaned, origin says so
    st, why, origin = bt.infer_task_status(
        {"task_status": "needs_review", "task_reasons": [" a ", "", None, "a", "b"]})
    eq((st, origin), ("needs_review", "declared"), "declared status is kept")
    eq(why, ["a", "b"], "declared reasons are stripped and de-duplicated")

    st, why, origin = bt.infer_task_status(
        {"task_status": "ok", "segments": [{"s": 0, "e": 1, "t": "x"}]})
    eq((st, origin), ("needs_review", "inferred"), "unknown status value is not trusted")
    ok(any("unknown value" in w for w in why), "unknown value is explained")

    # legacy: known bad signals lower the inferred verdict
    cases = [
        ({"error": "boom", "segments": []}, "failed"),
        ({"segments": [{"s": 0, "e": 1, "t": "x"}], "qc": {"status": "ERROR"}}, "failed"),
        ({"segments": []}, "needs_review"),
        ({"segments": [{"s": 0, "e": 1, "t": "x"}], "timestamps": False}, "needs_review"),
        ({"segments": [{"s": 0, "e": 1, "t": "x"}], "qc": {"status": "REVIEW"}}, "needs_review"),
        ({"segments": [{"s": 0, "e": 1, "t": "x"}],
          "timeline": {"reliable": False}}, "needs_review"),
        ({"segments": [{"s": 0, "e": 1, "t": "x"}],
          "timeline": {"reliable": True, "incomplete": True,
                       "missing_intervals": [[1.0, 2.0]]}}, "partial"),
        ({"segments": [{"s": 0, "e": 1, "t": "x"}], "missing_intervals": [[1.0, 2.0]]}, "partial"),
        ({"segments": [{"s": 0, "e": 1, "t": "x"}]}, "completed"),
    ]
    for data, want in cases:
        st, why, origin = bt.infer_task_status(data)
        eq(st, want, "legacy inference for %r" % (sorted(data),))
        eq(origin, "inferred", "legacy inference is marked as inferred")
        ok(bool(why) == (want != "completed"),
           "reasons present exactly when not completed (%r -> %r)" % (want, why))

    # QC ERROR outranks a needs_review signal next to it
    st, why, _ = bt.infer_task_status({"segments": [], "qc": {"status": "ERROR"}})
    eq(st, "failed", "failed outranks needs_review in legacy inference")
    eq(bt.infer_task_status([1, 2])[0], "failed", "non-object output is failed")


def test_judge_task_with_states():
    def state(key, status, reasons=None):
        return {"key": key, "task_status": status, "task_reasons": reasons or []}

    c, r, p, f = (state("a", "completed"), state("b", "needs_review", ["时间轴不可靠"]),
                  state("c", "partial", ["窗口不完整"]), state("d", "failed", ["x"]))
    eq(bt.judge_task({"total": 3, "ok": 3}, True, [c, c, c]),
       {"task_status": "completed", "task_reasons": []}, "all completed")
    pair = bt.judge_task({"total": 3, "ok": 3}, True, [c, r, c])
    eq(pair["task_status"], "needs_review", "one needs_review file is not completed")
    ok(any("b" in x and "时间轴不可靠" in x for x in pair["task_reasons"]),
       "the reason names the file and keeps its wording")
    pair = bt.judge_task({"total": 3, "ok": 2, "failed": 1}, True, [c, c])
    eq(pair["task_status"], "partial", "one failed file with usable results is partial")
    ok(any("1 of 3 input(s) failed" in x for x in pair["task_reasons"]),
       "process failure reason kept")
    pair = bt.judge_task({"total": 3, "ok": 2, "failed": 1}, True, [c, r])
    eq(pair["task_status"], "needs_review", "needs_review outranks a failed sibling")
    ok(any("1 of 3" in x for x in pair["task_reasons"])
       and any("b" in x for x in pair["task_reasons"]),
       "both the failure and the review reason are kept")
    pair = bt.judge_task({"total": 2, "ok": 2}, True, [p, p])
    eq(pair["task_status"], "partial", "partial files make the batch partial")
    pair = bt.judge_task({"total": 2, "ok": 2}, True, [f, f])
    eq(pair["task_status"], "failed", "every file declaring failed is a failed batch")
    pair = bt.judge_task({"total": 2, "failed": 2}, True, [])
    eq(pair["task_status"], "failed", "every process failure is a failed batch")
    pair = bt.judge_task({"total": 3, "ok": 2, "timeout": 1}, True, [c, r])
    eq(pair["task_status"], "needs_review", "a timeout with review files stays needs_review")
    pair = bt.judge_task({"total": 3, "ok": 2}, False, [c, c])
    eq(pair["task_status"], "partial", "interrupted is at least partial")
    ok(any("interrupted" in x for x in pair["task_reasons"]), "interruption is named")
    pair = bt.judge_task({"total": 3, "ok": 2}, False, [c, r])
    eq(pair["task_status"], "needs_review", "interruption never lowers needs_review")
    eq(bt.judge_task({"total": 0}, True, [])["task_status"], "failed", "no input is failed")
    # old call style still works and keeps the old answers
    eq(bt.judge_task({"total": 3, "ok": 3}, True)["task_status"], "completed",
       "two-argument call kept")
    eq(bt.judge_task({"total": 3, "ok": 2, "failed": 1}, True)["task_status"], "partial",
       "two-argument call: partial")
    eq(bt.judge_task({"total": 2, "failed": 2}, True)["task_status"], "failed",
       "two-argument call: failed")


def test_is_done_refuses_declared_failed(tmp):
    p = os.path.join(tmp, "declared.json")
    touch(p, {"duration": 1.0, "segments": [], "task_status": "failed",
              "task_reasons": ["nothing usable"]})
    touch(os.path.splitext(p)[0] + ".md", "# t\n")
    done, why = bt.is_done(p)
    ok(not done and "task_status=failed" in why,
       "a product declared failed is retried, not skipped forever")
    touch(p, {"duration": 1.0, "segments": [], "task_status": "needs_review",
              "task_reasons": ["empty"]})
    ok(bt.is_done(p)[0], "needs_review is still a finished pair (a human decides)")


# ------------------------------------------------------- end-to-end runs ---

def test_scenario_a_all_completed(tmp):
    fake = os.path.join(tmp, "fake.py")
    touch(fake, FAKE_TRANSCRIBE)
    src = make_input(tmp, "a_in", {"01.wav": "ok", "02.wav": "ok", "03.wav": "ok"})
    out = os.path.join(tmp, "a_out")
    code, log = run_main(["--input", src, "--out-dir", out, "--model", "M"], fake)
    eq(code, 0, "A: exit 0")
    summary = load_summary(out)
    eq(summary["task_status"], "completed", "A: batch completed")
    eq(summary["task_reasons"], [], "A: no reasons")
    eq(summary["task_counts"], {"completed": 3, "partial": 0, "needs_review": 0, "failed": 0},
       "A: task_counts")
    eq(summary["counts"], {"total": 3, "ok": 3, "skipped": 0, "failed": 0, "timeout": 0},
       "A: legacy counts unchanged")
    for key in ("01", "02", "03"):
        r = row(summary, key)
        eq(r["task_status"], "completed", "A: %s carries completed" % key)
        eq(r["task_status_origin"], "declared", "A: %s origin declared" % key)
        eq(r["task_reasons"], [], "A: %s no reasons" % key)
    ok("task status: completed" in log, "A: console prints the task status")
    eq(summary["schema"], 1, "A: schema version unchanged")

    # a re-run skips the finished pairs and keeps their verdicts
    code, log = run_main(["--input", src, "--out-dir", out, "--model", "M"], fake)
    eq(code, 0, "A: re-run exit 0")
    ok("0 to run, 3 already done" in log, "A: re-run skips all")
    summary = load_summary(out)
    eq(summary["task_status"], "completed", "A: skipped files keep the batch completed")
    eq(summary["task_counts"]["completed"], 3, "A: skipped files count by their verdict")
    eq([r["status"] for r in summary["results"]], ["skipped"] * 3, "A: legacy status kept")


def test_scenario_b_needs_review_is_not_completed(tmp):
    fake = os.path.join(tmp, "fake.py")
    touch(fake, FAKE_TRANSCRIBE)
    src = make_input(tmp, "b_in", {"01.wav": "ok", "02.wav": "review", "03.wav": "ok"})
    out = os.path.join(tmp, "b_out")
    code, log = run_main(["--input", src, "--out-dir", out, "--model", "M"], fake)
    eq(code, 0, "B: nothing failed to run, exit 0")
    ok(os.path.exists(os.path.join(out, "02.json")) and
       os.path.exists(os.path.join(out, "02.md")),
       "B: the needs_review file DID write a complete pair")
    summary = load_summary(out)
    eq(summary["counts"], {"total": 3, "ok": 3, "skipped": 0, "failed": 0, "timeout": 0},
       "B: process counts say 3 ok")
    ok(summary["task_status"] != "completed",
       "B: the batch must not be completed when a file is needs_review")
    eq(summary["task_status"], "needs_review", "B: batch is needs_review")
    eq(summary["task_counts"]["needs_review"], 1, "B: one file needs review")
    r = row(summary, "02")
    eq(r["status"], "ok", "B: legacy per-file status stays ok (process outcome)")
    eq(r["task_status"], "needs_review", "B: per-file task_status inherited")
    ok(any("transcript is empty" in x for x in r["task_reasons"]),
       "B: per-file reason inherited")
    ok(any("02" in x and "transcript is empty" in x for x in summary["task_reasons"]),
       "B: batch reason names the file and why")
    ok("task status: needs_review" in log and "task=needs_review" in log,
       "B: console shows the verdict on the file line and the summary line")


def test_scenario_c_partial_failure(tmp):
    fake = os.path.join(tmp, "fake.py")
    touch(fake, FAKE_TRANSCRIBE)
    src = make_input(tmp, "c_in", {"01.wav": "ok", "02.wav": "fail", "03.wav": "ok"})
    out = os.path.join(tmp, "c_out")
    code, log = run_main(["--input", src, "--out-dir", out, "--model", "M"], fake)
    eq(code, 1, "C: one failure exits 1")
    summary = load_summary(out)
    eq(summary["task_status"], "partial", "C: batch partial")
    eq(summary["task_counts"], {"completed": 2, "partial": 0, "needs_review": 0, "failed": 1},
       "C: task_counts count the failed file")
    ok(any("1 of 3 input(s) failed" in x for x in summary["task_reasons"]),
       "C: failure count kept")
    r = row(summary, "02")
    eq(r["status"], "failed", "C: legacy status failed")
    eq(r["task_status"], "failed", "C: process failure is task failed")
    eq(r["task_status_origin"], "process", "C: origin is process")
    ok(r["task_reasons"] and "CUDA" in r["task_reasons"][0],
       "C: the error tail becomes the reason")


def test_scenario_d_needs_review_reason_preserved(tmp):
    fake = os.path.join(tmp, "fake.py")
    touch(fake, FAKE_TRANSCRIBE)
    src = make_input(tmp, "d_in", {"01.wav": "ok", "02.wav": "review_seg", "03.wav": "ok"})
    out = os.path.join(tmp, "d_out")
    code, log = run_main(["--input", src, "--out-dir", out, "--model", "M"], fake)
    eq(code, 0, "D: exit 0")
    summary = load_summary(out)
    eq(summary["task_status"], "needs_review", "D: batch needs_review")
    ok(any("时间轴不可靠" in x for x in summary["task_reasons"]),
       "D: the producer's reason wording survives into the batch summary")
    ok(any("02" in x for x in summary["task_reasons"]), "D: reason names the file")
    eq(row(summary, "02")["task_reasons"], ["时间轴不可靠：解码结果与请求区间不一致"],
       "D: per-file reasons untouched")

    # partial + needs_review together: needs_review wins, both reasons stay
    src = make_input(tmp, "d_in2", {"01.wav": "partial", "02.wav": "review_seg",
                                    "03.wav": "ok"})
    out = os.path.join(tmp, "d_out2")
    run_main(["--input", src, "--out-dir", out, "--model", "M"], fake)
    summary = load_summary(out)
    eq(summary["task_status"], "needs_review", "D: needs_review outranks partial")
    ok(any("窗口不完整" in x for x in summary["task_reasons"])
       and any("时间轴不可靠" in x for x in summary["task_reasons"]),
       "D: both file reasons are kept")


def test_scenario_e_all_failed(tmp):
    fake = os.path.join(tmp, "fake.py")
    touch(fake, FAKE_TRANSCRIBE)
    src = make_input(tmp, "e_in", {"01.wav": "fail", "02.wav": "fail", "03.wav": "fail"})
    out = os.path.join(tmp, "e_out")
    code, log = run_main(["--input", src, "--out-dir", out, "--model", "M"], fake)
    eq(code, 1, "E: exit 1")
    summary = load_summary(out)
    eq(summary["task_status"], "failed", "E: batch failed")
    eq(summary["task_counts"]["failed"], 3, "E: every file failed")
    ok(any("every input failed" in x for x in summary["task_reasons"]),
       "E: all-failed reason")

    src = make_input(tmp, "e_in2", {"01.wav": "timeout", "02.wav": "fail"})
    out = os.path.join(tmp, "e_out2")
    code, log = run_main(["--input", src, "--out-dir", out, "--model", "M",
                          "--timeout", "2"], fake)
    eq(code, 1, "E: timeout + failure exits 1")
    summary = load_summary(out)
    eq(summary["counts"]["timeout"], 1, "E: timeout counted separately")
    eq(summary["task_status"], "failed", "E: timeouts alone are a failed batch")
    ok(any("exceeded --timeout" in x for x in row(summary, "01")["task_reasons"]),
       "E: timeout reason attached")

    # declared-failed products next to ok ones are partial (usable results exist)
    src = make_input(tmp, "e_in3", {"01.wav": "declared_failed", "02.wav": "ok"})
    out = os.path.join(tmp, "e_out3")
    code, log = run_main(["--input", src, "--out-dir", out, "--model", "M"], fake)
    eq(code, 1, "E: declared-failed product is retried as a failure (exit 0, incomplete)")
    summary = load_summary(out)
    eq(summary["task_status"], "partial", "E: one failed product + one ok is partial")
    eq(row(summary, "01")["status"], "failed", "E: declared-failed product is not ok")


def test_scenario_f_interrupted(tmp):
    fake = os.path.join(tmp, "fake.py")
    touch(fake, FAKE_TRANSCRIBE)
    src = make_input(tmp, "f_in", {"01.wav": "ok", "02.wav": "ok", "03.wav": "ok"})
    out = os.path.join(tmp, "f_out")
    real_run_one = bt.run_one

    def interrupt_on_third(src_path, out_json, key, opts):
        if os.path.basename(src_path) == "03.wav":
            raise KeyboardInterrupt
        return real_run_one(src_path, out_json, key, opts)

    bt.run_one = interrupt_on_third
    try:
        code, log = run_main(["--input", src, "--out-dir", out, "--model", "M"], fake)
    finally:
        bt.run_one = real_run_one
    eq(code, "interrupted", "F: the batch was cut short")
    ok(not os.path.exists(os.path.join(out, "03.json")), "F: the third file never ran")
    summary = load_summary(out)
    eq(summary["finished"], False, "F: summary says the batch did not finish")
    # counts only cover the files that were processed before the cut; the
    # finished=false flag is what tells a reader the plan was not completed.
    eq(summary["counts"], {"total": 2, "ok": 2, "skipped": 0, "failed": 0, "timeout": 0},
       "F: two files finished, none failed")
    ok(summary["task_status"] != "completed", "F: an interrupted batch is never completed")
    eq(summary["task_status"], "partial", "F: interrupted with clean files is partial")
    ok(any("interrupted" in x for x in summary["task_reasons"]), "F: interruption named")
    eq(summary["task_counts"]["completed"], 2, "F: finished files keep their verdict")
    eq(len(summary["results"]), 2, "F: only finished files are in the summary")


def test_scenario_g_legacy_json(tmp):
    fake = os.path.join(tmp, "fake.py")
    touch(fake, FAKE_TRANSCRIBE)
    src = make_input(tmp, "g_in", {"%02d.wav" % i: "ok" for i in range(1, 7)})
    out = os.path.join(tmp, "g_out")
    seg = [{"s": 0.0, "e": 4.0, "t": "你好"}]
    # Five files from a pre-v1.4 producer: no task_status anywhere.
    write_pair(out, "01", {"duration": 4.0, "segments": seg, "text": "你好", "error": None})
    write_pair(out, "02", {"duration": 4.0, "segments": [], "text": "", "error": None})
    write_pair(out, "03", {"duration": 4.0, "segments": seg, "text": "你好", "error": None,
                           "timeline": {"reliable": False, "issues": ["decoded 1.0s vs 4.0s"]}})
    write_pair(out, "04", {"duration": 4.0, "segments": seg, "text": "你好", "error": None,
                           "qc": {"status": "ERROR"}})
    write_pair(out, "05", {"duration": 4.0, "segments": seg, "text": "你好", "error": None,
                           "incomplete": True,
                           "timeline": {"reliable": True, "incomplete": True,
                                        "missing_intervals": [[1.0, 2.0]]}})
    # 06 is a declared failure: it must be re-run, not skipped.
    write_pair(out, "06", {"duration": 4.0, "segments": [], "error": None,
                           "task_status": "failed", "task_reasons": ["x"]})

    code, log = run_main(["--input", src, "--out-dir", out, "--model", "M", "--dry-run"], fake)
    eq(code, 0, "G: dry-run fine")
    ok("1 to run, 5 already done" in log,
       "G: legacy pairs are done; the declared-failed one is planned again")

    code, log = run_main(["--input", src, "--out-dir", out, "--model", "M"], fake)
    eq(code, 0, "G: nothing failed to run")
    summary = load_summary(out)
    eq(summary["task_status"], "needs_review",
       "G: legacy files with review signals make the batch needs_review")
    eq(summary["task_counts"],
       {"completed": 2, "partial": 1, "needs_review": 2, "failed": 1}, "G: task_counts")
    r1 = row(summary, "01")
    eq((r1["task_status"], r1["task_status_origin"]), ("completed", "inferred"),
       "G: clean legacy file inferred completed, marked as inferred")
    eq(r1["status"], "skipped", "G: skipped legacy file keeps legacy status")
    eq(r1["audio_s"], 4.0, "G: metrics still read from the legacy JSON")
    r2 = row(summary, "02")
    eq(r2["task_status"], "needs_review", "G: empty legacy transcript is needs_review")
    ok(any("transcript is empty" in x for x in r2["task_reasons"]),
       "G: empty legacy transcript explains itself")
    eq(row(summary, "03")["task_status"], "needs_review", "G: unreliable legacy timeline")
    eq(row(summary, "04")["task_status"], "failed", "G: legacy QC ERROR is failed")
    eq(row(summary, "05")["task_status"], "partial", "G: legacy incomplete window is partial")
    r6 = row(summary, "06")
    eq((r6["status"], r6["task_status"], r6["task_status_origin"]),
       ("ok", "completed", "declared"), "G: declared-failed file was re-run and declared")
    for key, word in (("02", "02"), ("03", "03"), ("04", "04"), ("05", "05")):
        ok(any(key in x for x in summary["task_reasons"]),
           "G: batch reason names legacy file %s" % word)
    ok(all("inferred" == r["task_status_origin"] for r in summary["results"]
           if r["key"] in ("01", "02", "03", "04", "05")),
       "G: every legacy verdict is marked inferred, none declared")


def test_scenario_h_incomplete_output(tmp):
    fake = os.path.join(tmp, "fake.py")
    touch(fake, FAKE_TRANSCRIBE)
    src = make_input(tmp, "h_in", {"01.wav": "jsononly", "02.wav": "ok"})
    out = os.path.join(tmp, "h_out")
    code, log = run_main(["--input", src, "--out-dir", out, "--model", "M"], fake)
    eq(code, 1, "H: exit 0 with a JSON but no MD is a failure")
    summary = load_summary(out)
    eq(summary["task_status"], "partial", "H: one half-deliverable + one ok is partial")
    r = row(summary, "01")
    eq((r["status"], r["task_status"]), ("failed", "failed"), "H: half pair is failed")
    ok(any("incomplete" in x and "markdown missing" in x for x in r["task_reasons"]),
       "H: reason names the missing half")
    eq(row(summary, "02")["task_status"], "completed", "H: the good file is still completed")

    src = make_input(tmp, "h_in2", {"01.wav": "badjson", "02.wav": "truncjson"})
    out = os.path.join(tmp, "h_out2")
    code, log = run_main(["--input", src, "--out-dir", out, "--model", "M"], fake)
    eq(code, 1, "H: unparsable JSON exits 1")
    summary = load_summary(out)
    eq(summary["task_status"], "failed", "H: only unparsable outputs is a failed batch")
    eq(summary["task_counts"]["failed"], 2, "H: both counted failed")
    ok(all("unreadable" in r["task_reasons"][0] for r in summary["results"]),
       "H: unparsable JSON explained")
    ok(os.path.exists(os.path.join(out, "01.json")), "H: the orphan files are kept for inspection")


def test_payload_keeps_old_fields(tmp):
    recs = [
        {"src": "a.wav", "key": "a", "out_json": os.path.join(tmp, "a.json"),
         "status": "ok", "exit_code": 0, "wall_s": 2.0, "audio_s": 10.0,
         "device": "cuda", "rtf_x": 18.0, "fallback": False, "error": "",
         "task_status": "completed", "task_reasons": [], "task_status_origin": "declared"},
        {"src": "b.wav", "key": "b", "out_json": os.path.join(tmp, "b.json"),
         "status": "skipped", "exit_code": None, "wall_s": 0.0, "error": "",
         "task_status": "needs_review", "task_reasons": ["empty"],
         "task_status_origin": "declared"},
        {"src": "c.wav", "key": "c", "out_json": os.path.join(tmp, "c.json"),
         "status": "failed", "exit_code": 3, "wall_s": 1.0, "error": "CUDA error",
         "task_status": "failed", "task_reasons": ["CUDA error"],
         "task_status_origin": "process"},
    ]
    meta = {"started_at": "t0", "finished_at": "t1", "model": "turbo",
            "device": "cuda", "compute": None, "language": "zh",
            "pattern": ["*.wav"], "recursive": False, "out_dir": tmp}
    data = bt.payload(recs, meta, True, 3.5)
    old_keys = {"schema", "finished", "started_at", "finished_at", "elapsed_s",
                "model", "device", "compute", "language", "pattern", "recursive",
                "out_dir", "counts", "results", "task_status", "task_reasons"}
    ok(old_keys <= set(data), "payload keeps every pre-v1.5 top-level key")
    ok({"task_counts"} <= set(data), "payload adds task_counts")
    old_row = {"src", "key", "out_json", "status", "exit_code", "skip_reason",
               "wall_s", "audio_s", "device", "rtf_x", "fallback", "error"}
    ok(all(old_row <= set(r) for r in data["results"]),
       "every pre-v1.5 results[] key is kept")
    ok(all({"task_status", "task_reasons", "task_status_origin"} <= set(r)
           for r in data["results"]), "results[] gains the three task keys")
    eq(data["task_status"], "needs_review", "payload aggregates the file verdicts")
    eq(data["task_counts"], {"completed": 1, "partial": 0, "needs_review": 1, "failed": 1},
       "payload task_counts")


def main():
    print("batch_transcribe.py - task_status inheritance (scenarios A-H)")
    print("=" * 66)
    test_infer_task_status()
    test_judge_task_with_states()
    with tempfile.TemporaryDirectory() as tmp:
        test_is_done_refuses_declared_failed(tmp)
        test_scenario_a_all_completed(tmp)
        test_scenario_b_needs_review_is_not_completed(tmp)
        test_scenario_c_partial_failure(tmp)
        test_scenario_d_needs_review_reason_preserved(tmp)
        test_scenario_e_all_failed(tmp)
        test_scenario_f_interrupted(tmp)
        test_scenario_g_legacy_json(tmp)
        test_scenario_h_incomplete_output(tmp)
        test_payload_keeps_old_fields(tmp)
    print()
    print("%d assertions, %d failures." % (checks[0], len(failures)))
    if failures:
        print("FAILED:")
        for f in failures:
            print("  -", f)
        sys.exit(1)
    print("All assertions passed. No model / GPU / network / ffmpeg required.")


if __name__ == "__main__":
    main()

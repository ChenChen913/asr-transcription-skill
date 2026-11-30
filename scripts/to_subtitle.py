#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Export an existing transcript JSON to SRT / WebVTT - without touching it.

Why a separate script: every producer (transcribe.py, online_transcribe.py,
ocr_subs.py, extract_subs.py, video_digest.py) already writes one JSON schema
with segments [{s, e, t}]. Exporting subtitles is a *view* of that evidence,
not another transcription pass, so it must not re-run ASR, must not rewrite
the JSON, and must be usable on every producer's output at once.

What it does
------------
* reads one or more JSON files (same segment schema, plus start/end/text aliases)
* writes <stem>.srt and/or <stem>.vtt next to them (or into --out-dir)
* timestamps are rounded to integer milliseconds: int(round(seconds * 1000)),
  never reformatted with "%.3f" (float noise would move a cue by 1 ms)
* hours are not capped at 99 - a 100+ hour recording keeps its real time
* text line breaks are collapsed to a single space (a blank line would end the
  cue early in both formats); VTT additionally escapes &, < and > and "-->" so
  the payload cannot inject markup
* segments that cannot be represented are skipped and counted, never silently
  repaired: negative/NaN/Inf time, end <= start, decreasing start, empty text
* an existing .srt/.vtt is NOT overwritten unless --force: the input may be a
  video whose own sidecar subtitle file already lives at that exact name

Exit codes: 0 clean | 1 some segments skipped / input failed / target existed |
2 nothing usable was written (all inputs failed).

Example:
  python scripts/to_subtitle.py out/A1.json
  python scripts/to_subtitle.py online/*.json --format vtt --out-dir subs
"""
import argparse
import json
import math
import os
import sys

FORMATS = ("srt", "vtt")


class ExportError(Exception):
    pass


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def to_ms(seconds):
    """Seconds -> integer milliseconds; None when it cannot be represented."""
    if not is_number(seconds):
        return None
    value = float(seconds)
    if not math.isfinite(value) or value < 0:
        return None
    return int(round(value * 1000))


def stamp(ms, vtt=False):
    """Format one integer millisecond value as SRT or WebVTT timestamp."""
    if not isinstance(ms, int) or ms < 0:
        raise ValueError("stamp() needs a non-negative integer of milliseconds")
    hours, rest = divmod(ms, 3600000)
    minutes, rest = divmod(rest, 60000)
    seconds, millis = divmod(rest, 1000)
    return "%02d:%02d:%02d%s%03d" % (hours, minutes, seconds,
                                     "." if vtt else ",", millis)


def clean_text(text):
    """One line of cue payload: no blank lines, no stray CR, no HTML in VTT.

    The returned text is format-independent; escape_vtt() is applied only for
    WebVTT. Collapsing newlines is required, not cosmetic: a blank line ends
    the cue and turns the rest into garbage in every player.
    """
    if text is None:
        return ""
    value = str(text).replace("\r\n", "\n").replace("\r", "\n")
    return " ".join(part.strip() for part in value.split("\n") if part.strip())


def escape_vtt(text):
    # '>' is escaped too, which neutralises the '-->' cue separator.
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def load_segments(data):
    """(cues, skipped) from a producer JSON; never mutates the input dict.

    cues: [{"s": ms, "e": ms, "t": text}] sorted as authored (no reordering).
    skipped: [{"index": i, "start": raw, "end": raw, "reason": text}]
    """
    segments = data.get("segments") if isinstance(data, dict) else None
    if not isinstance(segments, list):
        raise ExportError("JSON has no segments list")
    cues, skipped = [], []
    last_start = None
    for idx, seg in enumerate(segments):
        if not isinstance(seg, dict):
            skipped.append({"index": idx, "start": None, "end": None,
                            "reason": "segment is not an object"})
            continue
        start_raw = seg.get("s", seg.get("start"))
        end_raw = seg.get("e", seg.get("end"))
        text_raw = seg.get("t", seg.get("text"))
        start, end = to_ms(start_raw), to_ms(end_raw)
        if start is None:
            skipped.append({"index": idx, "start": start_raw, "end": end_raw,
                            "reason": "start is missing, negative or non-finite"})
            continue
        if end is None:
            skipped.append({"index": idx, "start": start_raw, "end": end_raw,
                            "reason": "end is missing, negative or non-finite"})
            continue
        if end <= start:
            skipped.append({"index": idx, "start": start_raw, "end": end_raw,
                            "reason": "end <= start after rounding to milliseconds"})
            continue
        if last_start is not None and start < last_start:
            skipped.append({"index": idx, "start": start_raw, "end": end_raw,
                            "reason": "start goes backwards (out of order)"})
            continue
        text = clean_text(text_raw)
        if not text:
            skipped.append({"index": idx, "start": start_raw, "end": end_raw,
                            "reason": "empty cue text"})
            continue
        last_start = start
        cue = {"s": start, "e": end, "t": text}
        if "c" in seg:
            cue["c"] = seg["c"]
        cues.append(cue)
    return cues, skipped


def build_srt(cues):
    blocks = []
    for number, cue in enumerate(cues, 1):
        blocks.append("%d\n%s --> %s\n%s\n"
                      % (number, stamp(cue["s"]), stamp(cue["e"]), cue["t"]))
    return "\n".join(blocks)


def build_vtt(cues):
    blocks = ["WEBVTT\n"]
    for cue in cues:
        blocks.append("%s --> %s\n%s\n"
                      % (stamp(cue["s"], vtt=True), stamp(cue["e"], vtt=True),
                         escape_vtt(cue["t"])))
    return "\n".join(blocks)


def write_text(path, text):
    """Atomic UTF-8 write; a half-written subtitle file is never left behind."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def target_path(json_path, out_dir, ext):
    stem = os.path.splitext(os.path.basename(json_path))[0]
    directory = out_dir or os.path.dirname(os.path.abspath(json_path))
    return os.path.join(directory, stem + "." + ext)


def export_one(json_path, opts):
    """One JSON -> SRT and/or VTT; returns a report record (never raises for
    expected failures: one bad file must not stop the rest)."""
    rec = {"input": json_path, "outputs": [], "cues": 0,
           "skipped": [], "notes": [], "error": ""}
    try:
        with open(json_path, encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except OSError as exc:
        rec["error"] = "cannot read input: %s" % exc
        return rec
    except ValueError as exc:
        rec["error"] = "invalid JSON: %s" % exc
        return rec
    try:
        cues, skipped = load_segments(data)
    except ExportError as exc:
        rec["error"] = str(exc)
        return rec
    rec["skipped"] = skipped
    rec["cues"] = len(cues)
    if not cues:
        rec["error"] = "no representable segments"
        return rec

    duration = data.get("duration")
    if is_number(duration) and cues[-1]["e"] > int(round(float(duration) * 1000)):
        rec["notes"].append("last cue ends after the recorded duration "
                            "(%.2f s); kept as authored" % (cues[-1]["e"] / 1000.0))
    if isinstance(data.get("task_status"), str) and data["task_status"] != "completed":
        rec["notes"].append("source task_status=%s: this text is %s"
                            % (data["task_status"],
                               "; ".join(data.get("task_reasons") or []) or "not complete"))

    wanted = opts["formats"]
    for ext in FORMATS:
        if ext not in wanted:
            continue
        path = target_path(json_path, opts["out_dir"], ext)
        if os.path.exists(path) and not opts["force"]:
            rec["notes"].append("not overwriting existing %s (use --force): %s"
                                % (ext, path))
            continue
        text = build_srt(cues) if ext == "srt" else build_vtt(cues)
        try:
            if opts["out_dir"]:
                os.makedirs(opts["out_dir"], exist_ok=True)
            write_text(path, text)
        except OSError as exc:
            rec["error"] = "cannot write %s: %s" % (ext, exc)
            continue
        rec["outputs"].append(path)
    return rec


def fail_count(results):
    """Worst outcome across files, in the documented exit-code order."""
    failed = [r for r in results if r["error"]]
    skipped = [r for r in results if r["skipped"]]
    wrote = [r for r in results if r["outputs"]]
    if not wrote:
        return 2
    if failed or skipped:
        return 1
    return 0


def describe(rec):
    head = "%s -> %s | %d cues" % (
        os.path.basename(rec["input"]),
        ", ".join(os.path.basename(p) for p in rec["outputs"]) or "(nothing written)",
        rec["cues"])
    if rec["skipped"]:
        reasons = {}
        for item in rec["skipped"]:
            reasons[item["reason"]] = reasons.get(item["reason"], 0) + 1
        head += " | skipped %d (%s)" % (
            len(rec["skipped"]),
            "; ".join("%s x%d" % (why, count) for why, count in reasons.items()))
    if rec["error"]:
        head += " | ERROR: %s" % rec["error"]
    for note in rec["notes"]:
        head += "\n    note: %s" % note
    return head


def build_parser():
    ap = argparse.ArgumentParser(
        description="Export transcript JSON to SRT/WebVTT (source JSON untouched).")
    ap.add_argument("inputs", nargs="+", help="producer JSON file(s)")
    ap.add_argument("--out-dir", default="",
                    help="write subtitles here (default: next to each JSON)")
    ap.add_argument("--format", choices=("srt", "vtt", "both"), default="both",
                    help="which files to write (default: both)")
    ap.add_argument("--force", action="store_true",
                    help="overwrite an existing .srt/.vtt")
    ap.add_argument("--json", action="store_true",
                    help="print a machine-readable report instead of text")
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    if hasattr(sys.stdout, "reconfigure") and not sys.stdout.isatty():
        try:                              # --json must be UTF-8 even on cp936
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass
    opts = {"out_dir": args.out_dir,
            "force": args.force,
            "formats": ("srt", "vtt") if args.format == "both" else (args.format,)}
    results = []
    for path in args.inputs:
        rec = export_one(path, opts)
        results.append(rec)
        if not args.json:
            print(describe(rec))
    code = fail_count(results)
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=1))
    return code


if __name__ == "__main__":
    sys.exit(main())

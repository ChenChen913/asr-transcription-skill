# -*- coding: utf-8 -*-
"""cleanup.py - remove what this skill leaves behind, and nothing else.

    python scripts/cleanup.py                       # dry-run: list only
    python scripts/cleanup.py --yes                 # delete what was listed
    python scripts/cleanup.py --dirs out --wav      # also list *.wav under out/
    python scripts/cleanup.py --model-dir D:\\hf-models\\small --yes

What it touches (each line is a category; everything else is refused):
  temp      %TEMP%/asr_window_* asr_input_* asr_envprobe_* asr_infer_* dirs
            (created by online_transcribe / transcribe --wav <video> / check_env)
  scratch   *.part *.tmp *.lock directly under --dirs (not recursive)
  wav       *.wav directly under --dirs, only with --wav
  pycache   __pycache__ dirs under the skill's scripts/ tests/ adapters/
  model     a CT2 model directory, only with --model-dir, only if model.bin
            and config.json are inside (so a wrong path cannot wipe a folder)

What it never touches: pip packages, pip/HF caches, anything outside the
categories above, anything reached through "..". Deletion of a directory is
shutil.rmtree after a realpath check; files are os.remove.

Exit codes: 0 done (or nothing to do) | 2 refused / bad usage.
"""
import argparse
import glob
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TEMP_PREFIXES = ("asr_window_", "asr_input_", "asr_envprobe_", "asr_infer_")
SCRATCH_SUFFIXES = (".part", ".tmp", ".lock")
PYCACHE_PARENTS = ("scripts", "tests", "adapters")


def _deny_roots():
    """Directories that must never be removed even if passed explicitly."""
    roots = {os.path.realpath(tempfile.gettempdir()), os.path.realpath(os.path.expanduser("~")),
             os.path.realpath(ROOT), os.path.realpath(os.getcwd())}
    if os.name == "nt":
        for d in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            if os.path.exists(d + ":/"):
                roots.add(os.path.realpath(d + ":/"))
    else:
        roots.add(os.path.realpath("/"))
    return roots


def _refuse_dir(path):
    """Return a reason string if `path` must not be removed, else None."""
    real = os.path.realpath(path)
    for r in _deny_roots():
        if real == r:
            return "refusing a protected root: %s" % real
    if os.path.islink(path):
        return "refusing a symlink: %s" % path
    if not os.path.isdir(real):
        return "not a directory: %s" % path
    return None


def plan(a):
    items = []   # {"path","kind","size","reason"}
    tdir = tempfile.gettempdir()
    for prefix in TEMP_PREFIXES:
        for p in sorted(glob.glob(os.path.join(tdir, prefix + "*"))):
            if os.path.isdir(p):
                why = _refuse_dir(p)
                if why:
                    items.append({"path": p, "kind": "temp", "size": 0, "reason": why})
                else:
                    items.append({"path": p, "kind": "temp", "size": _size(p), "reason": ""})
    for d in a.dirs:
        d = os.path.abspath(d)
        if not os.path.isdir(d):
            items.append({"path": d, "kind": "scratch", "size": 0, "reason": "not a directory"})
            continue
        for name in sorted(os.listdir(d)):
            p = os.path.join(d, name)
            if not os.path.isfile(p) or os.path.islink(p):
                continue
            low = name.lower()
            if low.endswith(SCRATCH_SUFFIXES):
                items.append({"path": p, "kind": "scratch", "size": _size(p), "reason": ""})
            elif a.wav and low.endswith(".wav"):
                items.append({"path": p, "kind": "wav", "size": _size(p), "reason": ""})
    if a.pycache:
        for parent in PYCACHE_PARENTS:
            base = os.path.join(ROOT, parent)
            for cur, dirs, _files in os.walk(base):
                for name in list(dirs):
                    if name == "__pycache__":
                        p = os.path.join(cur, name)
                        dirs.remove(name)
                        items.append({"path": p, "kind": "pycache", "size": _size(p), "reason": ""})
    if a.model_dir:
        m = os.path.abspath(a.model_dir)
        why = _refuse_dir(m)
        if not why:
            has = all(os.path.isfile(os.path.join(m, f)) for f in ("model.bin", "config.json"))
            if not has:
                why = "not a CT2 model directory (model.bin + config.json required): %s" % m
        items.append({"path": m, "kind": "model", "size": _size(m) if not why else 0,
                      "reason": why or ""})
    return items


def _size(path):
    total = 0
    if os.path.isfile(path):
        return os.path.getsize(path)
    for cur, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(cur, f))
            except OSError:
                pass
    return total


def execute(items):
    done, failed = [], []
    for it in items:
        if it["reason"]:
            failed.append(it)
            continue
        try:
            if os.path.isdir(it["path"]) and not os.path.islink(it["path"]):
                shutil.rmtree(it["path"])
            else:
                os.remove(it["path"])
            done.append(it)
        except Exception as exc:
            it["reason"] = "%s: %s" % (type(exc).__name__, exc)
            failed.append(it)
    return done, failed


def main():
    ap = argparse.ArgumentParser(description="Remove this skill's temp/scratch files (dry-run by default)")
    ap.add_argument("--yes", action="store_true", help="actually delete; default only lists")
    ap.add_argument("--dirs", nargs="*", default=[], help="folders to scan for *.part/*.tmp/*.lock")
    ap.add_argument("--wav", action="store_true", help="also treat *.wav under --dirs as scratch")
    ap.add_argument("--pycache", action="store_true", help="also remove __pycache__ under the skill")
    ap.add_argument("--model-dir", default=None, help="a CT2 model directory to delete (explicit only)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    items = plan(a)
    deletable = [i for i in items if not i["reason"]]
    refused = [i for i in items if i["reason"]]
    total_mb = sum(i["size"] for i in deletable) / 1024 ** 2
    done = []
    if a.yes and deletable:
        done, failed = execute(deletable)
        refused.extend(failed)

    if a.json:
        print(json.dumps({"mode": "delete" if a.yes else "dry-run", "listed": len(deletable),
                          "deleted": len(done), "bytes": sum(i["size"] for i in done),
                          "items": deletable, "refused": refused}, ensure_ascii=False, indent=2))
    else:
        print("=== cleanup (%s) ===" % ("DELETE" if a.yes else "dry-run"))
        for it in deletable:
            print("  %-8s %8.1f MB  %s" % (it["kind"], it["size"] / 1024 ** 2, it["path"]))
        for it in refused:
            print("  REFUSED  %s  (%s)" % (it["path"], it["reason"]))
        if not items:
            print("  nothing to do")
        if a.yes:
            print("done: %d removed, %.1f MB freed, %d refused" % (len(done), total_mb, len(refused)))
        else:
            print("listed: %d items, %.1f MB. Re-run with --yes to delete." % (len(deletable), total_mb))
            if not a.dirs and not a.model_dir and not a.pycache:
                print("hint: --dirs <out> --wav also lists extracted WAVs; "
                      "--model-dir <path> lists a model (explicit only).")
    sys.exit(2 if refused else 0)


if __name__ == "__main__":
    main()

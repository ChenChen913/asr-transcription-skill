#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline unit tests for scripts/frame_grab.py (no network, no ffmpeg).

Frame extraction and scene detection need a decoder, so they are monkeypatched;
these tests cover planning, naming, dedup, index reuse and per-frame isolation.

Run: python tests/run_frames_unit.py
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
import frame_grab as fg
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


def make_info():
    return base.media_info(platform="local", platform_label="local",
                           adapter="local", source_type=base.SOURCE_LOCAL,
                           status=base.STATUS_OK, duration=100.0,
                           playlist={"type": "file", "url": "C:/fake.mp4"},
                           extra={"path": "C:/fake.mp4"})


def parse_args(**kw):
    data = {"max_frames": 120, "width": 960, "no_dedup": False,
            "dedup_threshold": 8.0, "reuse": False}
    data.update(kw)
    return SimpleNamespace(**data)


def test_parse_clock():
    eq(fg.parse_clock("90"), 90.0, "clock plain seconds")
    eq(fg.parse_clock("1:30"), 90.0, "clock m:ss")
    eq(fg.parse_clock("1:02:03"), 3723.0, "clock h:mm:ss")
    eq(fg.parse_clock(" 2:00 "), 120.0, "clock trims whitespace")
    raises(lambda: fg.parse_clock(""), ValueError, "empty clock rejected")
    raises(lambda: fg.parse_clock("1:2:3:4"), ValueError, "four-part clock rejected")
    raises(lambda: fg.parse_clock("abc"), ValueError, "garbage clock rejected")


def test_parse_times():
    eq(fg.parse_times(["65,120"]), [65.0, 120.0], "comma separated times")
    eq(fg.parse_times(["1:30;2:00"]), [90.0, 120.0], "semicolon separated times")
    eq(fg.parse_times(["0", "1:00,1:30"]), [0.0, 60.0, 90.0], "mixed specs")
    eq(fg.parse_times([]), [], "no specs")
    eq(fg.parse_times(None), [], "None specs")


def test_plans():
    eq(fg.plan_interval(0, 10, 3), [0, 3, 6, 9], "interval plan")
    eq(fg.plan_interval(5, 20, 5), [5, 10, 15], "interval plan from offset")
    raises(lambda: fg.plan_interval(0, 10, 0), fg.FrameError,
           "interval must be positive")
    raises(lambda: fg.plan_interval(10, 10, 2), fg.FrameError,
           "interval range must be positive")
    eq(fg.plan_count(0, 100, 4), [12.5, 37.5, 62.5, 87.5],
       "count plan samples cell centres")
    eq(fg.plan_count(10, 20, 2), [12.5, 17.5], "count plan offset range")
    raises(lambda: fg.plan_count(0, 100, 0), fg.FrameError,
           "count must be positive")
    raises(lambda: fg.plan_count(50, 50, 2), fg.FrameError,
           "count needs a range")


def test_unique_path(tmpdir):
    eq(os.path.basename(fg.unique_path(tmpdir, 0)), "f_0000.jpg",
       "frame name at zero")
    eq(os.path.basename(fg.unique_path(tmpdir, 65)), "f_0105.jpg",
       "frame name mmss")
    eq(os.path.basename(fg.unique_path(tmpdir, 3723)), "f_6203.jpg",
       "frame name beyond an hour")
    first = fg.unique_path(tmpdir, 65)
    open(first, "wb").close()
    second = fg.unique_path(tmpdir, 65)
    eq(os.path.basename(second), "f_0105_2.jpg", "collision gets suffix")
    open(second, "wb").close()
    eq(os.path.basename(fg.unique_path(tmpdir, 65)), "f_0105_3.jpg",
       "second collision increments")


def test_similar():
    black = bytes(192)
    white = bytes([255]) * 192
    check(fg.similar(black, bytes(1) * 192), "identical-ish signatures dedup")
    check(not fg.similar(black, white), "opposite signatures are distinct")
    check(not fg.similar(None, black), "missing signature never dedups")
    check(not fg.similar(black, None), "missing signature never dedups")
    check(fg.similar(black, bytes([5]) * 192, threshold=10.0),
          "custom threshold honoured")
    check(not fg.similar(black, bytes([20]) * 192, threshold=10.0),
          "custom threshold rejects larger deltas")


def test_index_roundtrip(tmpdir):
    path = os.path.join(tmpdir, "index.json")
    eq(fg.load_index(path), {}, "missing index loads empty")
    data = {"target": "x", "frames": [
        {"time": 1.0, "file": "a.jpg", "hash": "00"},
        {"time": 2.5, "file": "b.jpg"},
        {"file": "broken.jpg"},
    ]}
    fg.write_index(path, data)
    with open(path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    eq(raw["frames"][0]["time"], 1.0, "index JSON written")
    loaded = fg.load_index(path)
    eq(sorted(loaded), [1.0, 2.5], "index keyed by rounded time")
    eq(loaded[1.0]["file"], "a.jpg", "index keeps file")
    bad = os.path.join(tmpdir, "bad.json")
    with open(bad, "w", encoding="utf-8") as fh:
        fh.write("{not json")
    eq(fg.load_index(bad), {}, "corrupt index loads empty")


def test_grab_times_dedup(tmpdir):
    out = os.path.join(tmpdir, "frames")
    os.makedirs(out)
    info = make_info()
    args = parse_args()
    opts = registry.merge_opts({})
    sigs = {0: bytes(192), 2: bytes(192), 4: bytes([255]) * 192}
    calls = []

    def fake_fetch(info, ts, target, opts, width=960):
        calls.append(ts)
        with open(target, "wb") as fh:
            fh.write(b"JPG")
        return {"method": "local", "time": ts, "bytes": 3, "warnings": []}

    def fake_sig(path, ffmpeg):
        name = os.path.basename(path)
        ts = int(name[2:6][2:]) if False else None
        return None

    def fake_sig2(path, ffmpeg):
        return None

    # signature by target time: derive from the capture map written below
    times = [0.0, 2.0, 4.0]
    sig_by_name = {}

    def fake_fetch2(info, ts, target, opts, width=960):
        calls.append(ts)
        with open(target, "wb") as fh:
            fh.write(b"JPG")
        sig_by_name[target] = sigs[int(ts)]
        return {"method": "local", "time": ts, "bytes": 3, "warnings": []}

    def fake_sig3(path, ffmpeg):
        return sig_by_name.get(path)

    with mock.patch.object(ms, "fetch_frame", fake_fetch2), \
         mock.patch.object(fg, "thumb_sig", fake_sig3):
        frames, duplicates, errors = fg.grab_times(
            info, times, out, opts, args, "ffmpeg", index_path=None)
    eq([f["time"] for f in frames], [0.0, 4.0], "near-identical frame deduped")
    eq(len(duplicates), 1, "duplicate recorded")
    eq(duplicates[0]["time"], 2.0, "duplicate timestamp recorded")
    eq(errors, [], "no errors in clean run")
    eq(sorted(os.path.basename(f["file"]) for f in frames),
       ["f_0000.jpg", "f_0004.jpg"], "deduped frame files kept")
    check(sorted(os.listdir(out)) == ["f_0000.jpg", "f_0004.jpg"],
          "duplicate file removed from disk")

    calls.clear()
    args2 = parse_args(no_dedup=True)
    with mock.patch.object(ms, "fetch_frame", fake_fetch), \
         mock.patch.object(fg, "thumb_sig", fake_sig):
        frames2, dup2, _err2 = fg.grab_times(info, [0.0, 2.0], out, opts,
                                            args2, "ffmpeg")
    eq(len(frames2), 2, "no-dedup keeps every frame")
    eq(dup2, [], "no-dedup reports no duplicates")


def test_grab_times_limits_and_isolation(tmpdir):
    out = os.path.join(tmpdir, "frames2")
    os.makedirs(out)
    info = make_info()
    opts = registry.merge_opts({})

    def fake_fetch(info, ts, target, opts, width=960):
        with open(target, "wb") as fh:
            fh.write(b"JPG")
        return {"method": "local", "time": ts, "bytes": 3, "warnings": []}

    args = parse_args(max_frames=1)
    with mock.patch.object(ms, "fetch_frame", fake_fetch), \
         mock.patch.object(fg, "thumb_sig", lambda p, f: bytes(192)):
        frames, _dup, errors = fg.grab_times(info, [0.0, 2.0, 4.0], out,
                                             opts, args, "ffmpeg")
    eq(len(frames), 1, "max_frames caps the batch")
    check(any("120" in e or "1" in e for e in errors), "cap is reported")

    def flaky_fetch(info, ts, target, opts, width=960):
        if int(ts) == 2:
            raise ms.StreamError("segment missing")
        with open(target, "wb") as fh:
            fh.write(b"JPG")
        return {"method": "local", "time": ts, "bytes": 3, "warnings": []}

    out2 = os.path.join(tmpdir, "frames3")
    os.makedirs(out2)
    args_ok = parse_args(max_frames=10)
    with mock.patch.object(ms, "fetch_frame", flaky_fetch), \
         mock.patch.object(fg, "thumb_sig", lambda p, f: None):
        frames2, _dup2, errors2 = fg.grab_times(info, [0.0, 2.0, 4.0], out2,
                                               opts, args_ok, "ffmpeg")
    eq(len(frames2), 2, "one bad frame does not kill the batch")
    eq(len(errors2), 1, "failed frame reported")
    check("missing" in errors2[0].lower(), "failure reason kept")


def test_grab_times_reuse(tmpdir):
    out = os.path.join(tmpdir, "frames4")
    os.makedirs(out)
    info = make_info()
    opts = registry.merge_opts({})
    existing = os.path.join(out, "f_0001.jpg")
    with open(existing, "wb") as fh:
        fh.write(b"OLD")
    index_path = os.path.join(out, "index.json")
    fg.write_index(index_path, {"frames": [
        {"time": 1.0, "file": existing, "hash": "00" * 192}]})
    args = parse_args(reuse=True)

    def no_fetch(*a, **kw):
        raise AssertionError("reused frame must not be fetched again")

    with mock.patch.object(ms, "fetch_frame", no_fetch), \
         mock.patch.object(fg, "thumb_sig", lambda p, f: bytes(192)):
        frames, duplicates, errors = fg.grab_times(
            info, [1.0], out, opts, args, "ffmpeg", index_path=index_path)
    eq(len(frames), 1, "reuse returns cached frame")
    eq(frames[0]["file"], existing, "reuse keeps cached file")
    eq((duplicates, errors), ([], []), "reuse run is clean")

    # reuse=False must fetch instead of trusting the index
    args2 = parse_args()
    fetched = []

    def fake_fetch(info, ts, target, opts, width=960):
        fetched.append(ts)
        with open(target, "wb") as fh:
            fh.write(b"JPG")
        return {"method": "local", "time": ts, "bytes": 3, "warnings": []}

    with mock.patch.object(ms, "fetch_frame", fake_fetch), \
         mock.patch.object(fg, "thumb_sig", lambda p, f: None):
        fg.grab_times(info, [1.0], out, opts, args2, "ffmpeg",
                      index_path=index_path)
    eq(fetched, [1.0], "without --reuse the frame is fetched")


def test_opts_and_parser():
    args = SimpleNamespace(timeout=12.0, cookies="c.txt",
                           cookies_from_browser=None, prefer_height=720,
                           max_height=None, ffmpeg="ffmpeg")
    opts = fg.opts_from(args)
    eq(opts["timeout"], 12.0, "opts_from timeout")
    eq(opts["cookies"], "c.txt", "opts_from cookies")
    eq(opts["prefer_height"], 720, "opts_from prefer_height")

    parser = fg.build_parser()
    ns = parser.parse_args(["https://example.com/v"])
    eq(ns.count, None, "count unset by parser (mode default applies later)")
    eq(ns.max_frames, fg.DEFAULT_MAX_FRAMES, "default max frames")
    ns2 = parser.parse_args(["https://example.com/v", "--at", "65,120",
                             "--width", "1280"])
    eq(ns2.at, ["65,120"], "--at argument")
    eq(ns2.width, 1280, "--width argument")
    ns3 = parser.parse_args(["https://example.com/v", "--scene",
                             "--scene-threshold", "0.5"])
    eq(ns3.scene, True, "--scene flag")
    eq(ns3.scene_threshold, 0.5, "--scene-threshold value")
    check(fg.HARD_MAX_FRAMES >= fg.DEFAULT_MAX_FRAMES,
          "hard frame cap above default")


def main():
    with tempfile.TemporaryDirectory(prefix="asr_frames_test_") as tmpdir:
        test_parse_clock()
        test_parse_times()
        test_plans()
        test_unique_path(tmpdir)
        test_similar()
        test_index_roundtrip(tmpdir)
        test_grab_times_dedup(tmpdir)
        test_grab_times_limits_and_isolation(tmpdir)
        test_grab_times_reuse(tmpdir)
        test_opts_and_parser()
    print("\nrun_frames_unit: %d passed, %d failed" % (PASS, len(FAILS)))
    if FAILS:
        for f in FAILS:
            print("FAIL: " + f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

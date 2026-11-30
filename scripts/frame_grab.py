#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""frame_grab.py - pull just the frames a question needs, from a file or a link.

Four ways to say which frames:

  --at 65,120,300        exact timestamps
  --interval 30          one frame every N seconds inside [--start, --end]
  --count 12             N evenly spaced frames (centres of equal slots)
  --scene                scene changes (ffmpeg select filter for local files;
                         interval sampling + perceptual de-duplication online,
                         because decoding a whole online stream would defeat
                         the point of window reads)

Cost notes: a frame from an HLS source downloads the one segment covering it
(~1 MB), a frame from a direct http link costs a ranged read, a local frame is
free. Frames are de-duplicated by an average-hash (8x8 grey) so a talking-head
segment does not produce 40 near-identical jpgs.

Output: <out-dir>/*.jpg plus <out-dir>/index.json (machine readable, includes
per-frame time/method/bytes/hash and any skipped duplicates).
"""
import argparse
import json
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import media_stream as ms  # noqa: E402
from adapters import base, registry, tools  # noqa: E402

DEFAULT_MAX_FRAMES = 120
HARD_MAX_FRAMES = 500
SCENE_THRESHOLD = 0.30
SCENE_STEP = 10.0
THUMB = 8
DEDUP_THRESHOLD = 8.0
THUMB_BYTES = THUMB * THUMB * 3
INDEX_NAME = "index.json"


class FrameError(Exception):
    pass


# ------------------------------------------------------------------ times ---
def parse_clock(text):
    """'90' / '1:30' / '1:02:03' -> seconds."""
    text = str(text).strip()
    if not text:
        raise ValueError("empty time")
    if ":" in text:
        parts = [p.strip() for p in text.split(":")]
        if len(parts) > 3:
            raise ValueError("bad time: %s" % text)
        total = 0.0
        for part in parts:
            total = total * 60.0 + float(part)
        return total
    return float(text)


def parse_times(specs):
    out = []
    for spec in specs or []:
        for chunk in str(spec).replace(";", ",").split(","):
            chunk = chunk.strip()
            if chunk:
                out.append(parse_clock(chunk))
    return out


def plan_interval(start, end, interval):
    if interval <= 0:
        raise FrameError("--interval 必须大于 0")
    if end <= start:
        raise FrameError("--end 必须大于 --start")
    times = []
    t = start
    while t < end - 1e-6:
        times.append(round(t, 3))
        t += interval
    return times


def plan_count(start, end, count):
    if count <= 0:
        raise FrameError("--count 必须大于 0")
    if end <= start:
        raise FrameError("视频时长未知，请用 --start/--end 指定范围")
    span = (end - start) / float(count)
    return [round(start + span * (i + 0.5), 3) for i in range(count)]


# ------------------------------------------------------------------ dedup ---
def thumb_sig(path, ffmpeg):
    """8x8 RGB fingerprint of a frame (192 bytes) via ffmpeg, no PIL.

    Greyscale was tried first and rejected: two shots can share a luma while
    looking nothing alike (CSS 'red' and 'green' both land near Y=75). RGB keeps
    the hue, and comparing raw bytes is more stable than a bit hash for flat
    frames where JPEG noise decides every bit.
    """
    tmpdir = tempfile.mkdtemp(prefix="asr_thumb_")
    raw = os.path.join(tmpdir, "t.raw")
    try:
        tools.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-i", path,
                   "-vf", "scale=%d:%d,format=rgb24" % (THUMB, THUMB),
                   "-f", "rawvideo", raw], timeout=60)
        with open(raw, "rb") as fh:
            data = fh.read()
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    if len(data) < THUMB_BYTES:
        return None
    return data[:THUMB_BYTES]


def similar(sig_a, sig_b, threshold=DEDUP_THRESHOLD):
    """Mean per-channel difference of two 8x8 RGB fingerprints.

    Near-identical pictures (same static shot, tiny compression noise) score a
    few units; a real cut scores tens. Only clearly repeated frames are dropped,
    because dropping a distinct frame is the worse mistake.
    """
    if sig_a is None or sig_b is None:
        return False
    total = 0
    for i in range(THUMB_BYTES):
        total += abs(sig_a[i] - sig_b[i])
    return total / float(THUMB_BYTES) <= threshold


# ------------------------------------------------------------------ files ---
def unique_path(out_dir, time_s):
    stem = "f_%02d%02d" % (int(time_s // 60), int(round(time_s % 60)))
    path = os.path.join(out_dir, stem + ".jpg")
    n = 2
    while os.path.exists(path):
        path = os.path.join(out_dir, "%s_%d.jpg" % (stem, n))
        n += 1
    return path


def load_index(path):
    if not path or not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return {round(float(f["time"]), 3): f for f in data.get("frames") or []
            if isinstance(f.get("time"), (int, float)) and f.get("file")}


def write_index(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


# ------------------------------------------------------------------- grab ---
def grab_times(info, times, out_dir, opts, args, ffmpeg, index_path=None):
    frames, duplicates, errors = [], [], []
    hashes = []
    seen = load_index(index_path) if args.reuse else {}
    for ts in times:
        if len(frames) >= args.max_frames:
            errors.append("达到数量上限 %d，后面的时间点没有抽" % args.max_frames)
            break
        old = seen.get(round(ts, 3)) if args.reuse else None
        if old and os.path.isfile(old["file"]):
            frames.append(old)
            if isinstance(old.get("hash"), str):
                try:
                    hashes.append(bytes.fromhex(old["hash"]))
                except ValueError:
                    pass
            continue
        target = unique_path(out_dir, ts)
        try:
            got = ms.fetch_frame(info, ts, target, opts, width=args.width)
        except Exception as exc:  # per-frame isolation: one bad ts must not kill the batch
            errors.append("[%s] %s" % (base.hms(ts), base.redact(str(exc), 200)))
            continue
        sig = thumb_sig(target, ffmpeg) if not args.no_dedup else None
        if not args.no_dedup and sig is not None and any(
                similar(sig, h, args.dedup_threshold) for h in hashes):
            duplicates.append({"time": round(ts, 3), "file": os.path.basename(target),
                               "similar_to": None})
            try:
                os.remove(target)
            except OSError:
                pass
            continue
        if sig is not None:
            hashes.append(sig)
        got = dict(got)
        got["file"] = target
        got["hash"] = sig.hex() if sig is not None else None
        frames.append(got)
        print("  [%s] %s  %s  %s B" % (base.hms(ts), os.path.basename(target),
                                       got.get("method"), got.get("bytes")))
    return frames, duplicates, errors


SCENE_RE = re.compile(r"pts_time:\s*([0-9]+(?:\.[0-9]+)?)")


def scene_local(path, start, end, args, opts, ffmpeg):
    """ffmpeg scene detection on a local file. Returns [(abs_time, tmp_jpg)]."""
    tmpdir = tempfile.mkdtemp(prefix="asr_scene_")
    pattern = os.path.join(tmpdir, "s_%04d.jpg")
    cmd = [ffmpeg, "-hide_banner", "-v", "info", "-y",
           "-ss", "%.3f" % start, "-t", "%.3f" % (end - start), "-i", path,
           "-vf", "select='gt(scene,%.3f)',scale=%d:-2,showinfo"
                  % (args.scene_threshold, args.width),
           "-fps_mode", "vfr", "-q:v", "2", pattern]
    try:
        _, err = tools.run_both(cmd, timeout=120 + int((end - start) * 2))
    except tools.ToolError as exc:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise FrameError("场景检测失败：%s" % base.redact(str(exc), 240))
    files = sorted(n for n in os.listdir(tmpdir) if n.startswith("s_"))
    stamps = [float(m) for m in SCENE_RE.findall(err)]
    rows = []
    for i, name in enumerate(files):
        if i >= len(stamps):
            break
        rows.append((round(start + stamps[i], 3), os.path.join(tmpdir, name)))
    return rows, tmpdir


def grab_scene(info, out_dir, opts, args, ffmpeg):
    duration = info.get("duration")
    start = args.start if args.start is not None else 0.0
    end = args.end if args.end is not None else duration
    route = ms._route(info, opts, "video")
    frames, duplicates, errors = [], [], []
    if route == "local":
        source = ((info.get("extra") or {}).get("path")
                  or (info.get("playlist") or {}).get("url"))
        if not (info.get("video_streams") or []):
            raise FrameError("这是音频文件，没有画面可抽")
        if not end:
            raise FrameError("视频时长未知，请用 --end 指定场景检测范围")
        rows, tmpdir = scene_local(source, start, end, args, opts, ffmpeg)
        try:
            hashes = []
            for ts, path in rows:
                if len(frames) >= args.max_frames:
                    break
                sig = thumb_sig(path, ffmpeg) if not args.no_dedup else None
                if not args.no_dedup and sig is not None and any(
                        similar(sig, h, args.dedup_threshold) for h in hashes):
                    duplicates.append({"time": ts, "file": None, "similar_to": None})
                    continue
                if sig is not None:
                    hashes.append(sig)
                target = unique_path(out_dir, ts)
                shutil.move(path, target)
                frames.append({"time": ts, "file": target, "method": "scene",
                               "bytes": os.path.getsize(target),
                               "hash": sig.hex() if sig is not None else None})
                print("  [%s] %s  scene  %s B" % (base.hms(ts), os.path.basename(target),
                                                  os.path.getsize(target)))
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
        return frames, duplicates, errors

    # Online: sample on a grid, keep frames that look different. Decoding the
    # whole stream for real scene scores would mean downloading it.
    if not end:
        raise FrameError("视频时长未知，请用 --end 指定采样范围")
    span = max(0.0, end - start)
    if span <= 0:
        raise FrameError("--end 必须大于 --start")
    step = max(args.scene_step, span / float(args.max_frames * 3))
    times = plan_interval(start, end, step)
    if len(times) > args.max_frames * 3:
        errors.append("采样点 %d 个过多，已提高到每 %.1f s 一帧" % (len(times), step))
    print("在线来源按每 %.1f s 采样后去重（%.1f-%.1f s，%d 个候选）"
          % (step, start, end, len(times)))
    hashes = []
    for ts in times:
        if len(frames) >= args.max_frames:
            break
        target = unique_path(out_dir, ts)
        try:
            got = ms.fetch_frame(info, ts, target, opts, width=args.width)
        except Exception as exc:
            errors.append("[%s] %s" % (base.hms(ts), base.redact(str(exc), 200)))
            continue
        sig = thumb_sig(target, ffmpeg) if not args.no_dedup else None
        if not args.no_dedup and sig is not None and any(
                similar(sig, h, args.dedup_threshold) for h in hashes):
            duplicates.append({"time": ts, "file": os.path.basename(target),
                               "similar_to": None})
            try:
                os.remove(target)
            except OSError:
                pass
            continue
        if sig is not None:
            hashes.append(sig)
        got = dict(got)
        got["file"] = target
        got["hash"] = sig.hex() if sig is not None else None
        got["method"] = "scene-sample"
        frames.append(got)
        print("  [%s] %s  %s  %s B" % (base.hms(ts), os.path.basename(target),
                                       got.get("method"), got.get("bytes")))
    return frames, duplicates, errors


# -------------------------------------------------------------------- main ---
def opts_from(args):
    return registry.merge_opts({
        "timeout": args.timeout, "cookies": args.cookies,
        "cookies_from_browser": args.cookies_from_browser,
        "prefer_height": args.prefer_height, "max_height": args.max_height,
        "ffmpeg": args.ffmpeg,
    })


def build_parser():
    p = argparse.ArgumentParser(
        description="按需抽帧：本地文件或在线视频链接，只取真正需要的画面。")
    p.add_argument("target", help="视频链接、m3u8/mp4 直链或本地视频文件")
    p.add_argument("--out-dir", default="frames", help="输出目录（默认 frames）")
    p.add_argument("--at", action="append", metavar="T",
                   help="指定时间点，逗号分隔，如 65,120 或 1:30；可重复")
    p.add_argument("--interval", type=float, metavar="SEC", help="每隔 N 秒抽一帧")
    p.add_argument("--count", type=int, default=None, help="等距抽 N 帧")
    p.add_argument("--scene", action="store_true", help="按场景变化抽帧")
    p.add_argument("--start", type=float, default=None, help="范围起点（秒）")
    p.add_argument("--end", type=float, default=None, help="范围终点（秒）")
    p.add_argument("--scene-threshold", type=float, default=SCENE_THRESHOLD,
                   help="场景切换阈值，默认 %.2f" % SCENE_THRESHOLD)
    p.add_argument("--scene-step", type=float, default=SCENE_STEP,
                   help="在线来源采样间隔，默认 %.0f s" % SCENE_STEP)
    p.add_argument("--width", type=int, default=960, help="缩放宽度，默认 960（0=原尺寸）")
    p.add_argument("--max-frames", type=int, default=DEFAULT_MAX_FRAMES,
                   help="数量上限，默认 %d（硬上限 %d）" % (DEFAULT_MAX_FRAMES, HARD_MAX_FRAMES))
    p.add_argument("--no-dedup", action="store_true", help="关闭近似画面去重")
    p.add_argument("--dedup-threshold", type=float, default=DEDUP_THRESHOLD,
                   help="近似画面阈值（RGB 平均差），默认 %.0f；越小越严格" % DEDUP_THRESHOLD)
    p.add_argument("--reuse", action="store_true",
                   help="复用 index.json 里已经抽过的同一时间点")
    p.add_argument("--index", default=None, help="索引 JSON 路径（默认 <out-dir>/index.json）")
    p.add_argument("--json", action="store_true", help="只输出 JSON")
    p.add_argument("--cookies", default=None, help="cookie 文件路径（不打印内容）")
    p.add_argument("--cookies-from-browser", default=None, metavar="BROWSER",
                   help="从浏览器读取 cookie，如 chrome / edge")
    p.add_argument("--timeout", type=float, default=None, help="网络超时秒数")
    p.add_argument("--prefer-height", type=int, default=None, help="优先清晰度高度")
    p.add_argument("--max-height", type=int, default=None, help="最高清晰度高度")
    p.add_argument("--ffmpeg", default=None, help="ffmpeg 路径")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    args.max_frames = max(1, min(HARD_MAX_FRAMES, int(args.max_frames)))
    opts = opts_from(args)
    try:
        ffmpeg = tools.find_ffmpeg(args.ffmpeg)
    except tools.ToolError as exc:
        print("ffmpeg 不可用：%s" % exc, file=sys.stderr)
        return 2
    if not ffmpeg:
        print("找不到 ffmpeg：请安装后加入 PATH，或用 --ffmpeg 指定", file=sys.stderr)
        return 2

    info = ms.probe(args.target, opts)
    if not base.is_usable(info):
        print("来源不可用：%s" % base.summary_line(info), file=sys.stderr)
        print("提示：%s" % base.redact(info.get("error") or "", 300), file=sys.stderr)
        return 2
    info = base.normalize(info)
    duration = info.get("duration")

    out_dir = os.path.abspath(args.out_dir)
    os.makedirs(out_dir, exist_ok=True)
    index_path = args.index or os.path.join(out_dir, INDEX_NAME)

    start = args.start if args.start is not None else 0.0
    end = args.end if args.end is not None else duration
    explicit = parse_times(args.at)
    if explicit:
        mode = "at"
        times = sorted(set(round(t, 3) for t in explicit))
        if duration:
            times = [t for t in times if 0 <= t < float(duration)]
        for t in times:
            if (duration and t >= float(duration)) or t < 0:
                print("跳过超范围时间点 %s" % base.hms(t), file=sys.stderr)
    elif args.scene:
        mode = "scene"
        times = None
    elif args.interval:
        mode = "interval"
        if not end:
            print("视频时长未知，请用 --end 指定范围", file=sys.stderr)
            return 2
        times = plan_interval(start, end, args.interval)
    else:
        mode = "count"
        if args.count is None:
            args.count = 8
        if not end:
            print("视频时长未知，请用 --start/--end 或 --at 指定时间点", file=sys.stderr)
            return 2
        times = plan_count(start, end, args.count)

    if mode != "scene" and len(times) > args.max_frames:
        print("计划 %d 帧超过上限 %d，已截断；要更多请调大 --max-frames 或加大间隔"
              % (len(times), args.max_frames), file=sys.stderr)
        times = times[:args.max_frames]

    if not args.json:
        print("目标：%s" % (info.get("title") or info.get("url")))
        print("平台：%s | 时长：%s | 模式：%s | 输出：%s"
              % (info.get("platform_label") or info.get("platform"),
                 base.hms(duration) if duration else "未知", mode, out_dir))

    try:
        if mode == "scene":
            frames, duplicates, errors = grab_scene(info, out_dir, opts, args, ffmpeg)
        else:
            frames, duplicates, errors = grab_times(info, times, out_dir, opts, args,
                                                    ffmpeg, index_path)
    except (FrameError, ms.StreamError) as exc:
        print("抽帧失败：%s" % exc, file=sys.stderr)
        return 2

    data = {
        "target": args.target,
        "platform": info.get("platform"),
        "title": info.get("title"),
        "duration": duration,
        "mode": mode,
        "out_dir": out_dir,
        "params": {
            "width": args.width, "max_frames": args.max_frames,
            "dedup": not args.no_dedup, "dedup_threshold": args.dedup_threshold,
            "scene_threshold": args.scene_threshold,
            "scene_step": args.scene_step,
            "start": start, "end": end,
        },
        "frames": frames,
        "duplicates": duplicates,
        "errors": errors,
        "chars": len(frames),
    }
    write_index(index_path, data)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print("抽帧完成：%d 张（跳过近似重复 %d 张，错误 %d 条）→ %s"
              % (len(frames), len(duplicates), len(errors), out_dir))
        print("索引：%s" % index_path)
        for msg in errors[:8]:
            print("  ! %s" % msg, file=sys.stderr)
    return 0 if frames else 1


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""probe_media.py - what is this link or file, and can we actually process it?

One command answers the question every online-video task starts with: which
platform, which adapter, is it reachable, what streams/subtitles exist, do we
need cookies, and can the audio be windowed without downloading the whole video.

    python scripts/probe_media.py "https://www.yspapp.cn/6Ifc"
    python scripts/probe_media.py --list-platforms
    python scripts/probe_media.py --all "https://www.bilibili.com/video/BVxxx"
    python scripts/probe_media.py --json --out-dir probe_out a.mp4 b.mp3

Read-only by design: nothing is downloaded beyond playlists and metadata.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from adapters import base, registry  # noqa: E402
from adapters import tools  # noqa: E402


def build_parser():
    p = argparse.ArgumentParser(
        description="探测本地媒体或在线视频：平台、元数据、流、字幕、Cookie 要求")
    p.add_argument("targets", nargs="*", help="URL 或本地文件路径，可多个")
    p.add_argument("--json", action="store_true", help="输出完整 JSON 而不是单行摘要")
    p.add_argument("--all", action="store_true",
                   help="显示所有候选适配器的结果，而不只是第一个成功的")
    p.add_argument("--list-platforms", action="store_true", help="列出平台目录后退出")
    p.add_argument("--out-dir", help="把每个目标的 JSON 写到这个目录")
    p.add_argument("--prefer-height", type=int, default=None, help="首选清晰度，如 720")
    p.add_argument("--max-height", type=int, default=None, help="允许的最高清晰度")
    p.add_argument("--defn", default=None, choices=["sd", "hd", "shd", "fhd", "uhd"],
                   help="央视频清晰度档位")
    p.add_argument("--cookies", help="cookies.txt 路径（只透传，不打印内容）")
    p.add_argument("--cookies-from-browser", help="从浏览器读 cookie，如 chrome")
    p.add_argument("--timeout", type=float, default=None, help="单次网络超时秒数")
    p.add_argument("--no-network", action="store_true",
                   help="只做离线判断（本地文件仍然探测）")
    return p


def opts_from(args):
    o = registry.default_opts()
    for key, value in (("prefer_height", args.prefer_height),
                       ("max_height", args.max_height),
                       ("defn", args.defn),
                       ("cookies", args.cookies),
                       ("cookies_from_browser", args.cookies_from_browser)):
        if value is not None:
            o[key] = value
    if args.timeout:
        o["timeout"] = args.timeout
        o["retries"] = 0
    if args.no_network:
        o["no_network"] = True
    o["ffmpeg"] = tools.find_ffmpeg()
    o["ffprobe"] = tools.find_ffprobe()
    return o


def availability():
    """What this machine can actually do; printed once in the platform table."""
    rows = []
    for name, path in (("ffmpeg", tools.find_ffmpeg()),
                       ("ffprobe", tools.find_ffprobe(tools.find_ffmpeg())),
                       ("yt-dlp", tools.find_tool("yt-dlp", env_var="YTDLP"))):
        rows.append((name, path or "缺失"))
    try:
        import yt_dlp  # noqa: F401
        rows.append(("yt_dlp 模块", "已安装 " + getattr(yt_dlp.version, "__version__", "")))
    except Exception:  # noqa: BLE001
        rows.append(("yt_dlp 模块", "未安装（CLI 仍可用）"))
    for label, value in rows:
        print("  %-12s %s" % (label, value))


def print_platforms():
    print("平台目录（实际能否解析以本机实测为准，见 references/11-platforms.md）")
    print("  %-12s %-12s %-10s %s" % ("id", "名称", "适配器", "说明"))
    for p in registry.list_platforms():
        print("  %-12s %-12s %-10s %s" % (p["id"], p["label"], p["adapter"],
                                          (p.get("note") or "")[:44]))
    print("\n本机可执行工具：")
    availability()
    print("\n提示：yt-dlp 不支持的站点会明确标 unsupported，不会伪装成功。")


def show_all(target, opts):
    results = registry.resolve_all(target, opts)
    for info in results:
        print("  %-14s %s" % (info["adapter"], base.summary_line(info)))
    return results


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.list_platforms:
        print_platforms()
        return 0
    if not args.targets:
        build_parser().print_help()
        return 0
    opts = opts_from(args)
    if args.out_dir:
        os.makedirs(args.out_dir, exist_ok=True)
    bad = 0
    payload = []
    for target in args.targets:
        if args.all:
            print(target)
            infos = show_all(target, opts)
            info = infos[0] if infos else None
            if info is None or not base.is_usable(info):
                bad += 1
        else:
            info = registry.resolve(target, opts)
            if args.json:
                payload.append(info)
            else:
                print("%s\n  -> %s" % (target, base.summary_line(info)))
                pl = info.get("playlist") or {}
                if pl:
                    print("  playlist: type=%s segments=%s master=%s encrypted=%s" % (
                        pl.get("type"), pl.get("segment_count"),
                        pl.get("master"), pl.get("encrypted")))
                if info.get("subtitles"):
                    print("  subtitles: " + ", ".join(
                        "%s(%s)" % (s.get("lang"), s.get("kind") or "?")
                        for s in info["subtitles"][:8]))
                if info.get("warnings"):
                    for w in info["warnings"]:
                        print("  warn: " + w)
            if not base.is_usable(info):
                bad += 1
        if args.out_dir and info is not None:
            safe = "".join(c if c.isalnum() or c in "-_." else "_"
                           for c in (info.get("media_id") or "target"))[:60]
            path = os.path.join(args.out_dir, safe + ".json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(info, fh, ensure_ascii=False, indent=2)
            if not args.json:
                print("  写入 " + path)
    if args.json:
        if len(payload) == 1:
            print(json.dumps(payload[0], ensure_ascii=False, indent=2))
        else:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

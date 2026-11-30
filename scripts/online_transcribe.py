#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""online_transcribe.py - transcribe a slice of an online (or local) video.

Reads only the audio it needs: HLS segments for the requested window, a ranged
read for direct http links, ffmpeg for local files. The model is loaded once and
reused across all chunks, so a 40-minute show costs one load, not 40.

The output keeps the exact JSON/MD schema of scripts/transcribe.py (same keys,
same segment shape, same stats) and adds a "source" block plus a "windows" list
so every timestamp can be traced back to the stream it came from. qc_check.py
reads the result unmodified.

Examples:
  python scripts/online_transcribe.py "https://www.yspapp.cn/6Ifc" \
      --model D:/hf-models/faster-whisper-large-v3-turbo --out out/news_0_120.json \
      --start 0 --end 120

  python scripts/online_transcribe.py video.mp4 --model ... --out out/a.json
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for path in (ROOT, HERE):
    if path not in sys.path:
        sys.path.insert(0, path)

import media_stream as ms          # noqa: E402
import qc_check as qc              # noqa: E402
import task_status as tasks        # noqa: E402
import text_norm as tn            # noqa: E402
import transcribe as tr            # noqa: E402
from adapters import base, registry, tools  # noqa: E402

DEFAULT_CHUNK = 600.0
MAX_CHUNK = ms.MAX_WINDOW_SECONDS


class JobError(Exception):
    pass


def build_parser():
    p = argparse.ArgumentParser(
        description="在线/本地视频按需转写：只取需要的那段音频，复用 transcribe.py 的模型与参数。")
    p.add_argument("target", help="视频链接、直链或本地音视频文件")
    p.add_argument("--model", required=True, help="CTranslate2 模型目录（5 个文件）")
    p.add_argument("--out", required=True, help="输出 .json（.md 与它同目录同名前缀）")
    p.add_argument("--tag", default="")
    p.add_argument("--start", type=float, default=0.0, help="起点秒，默认 0")
    p.add_argument("--end", type=float, default=None, help="终点秒，默认到片尾或 --start+--chunk")
    p.add_argument("--chunk", type=float, default=DEFAULT_CHUNK,
                   help="分段长度秒，默认 %.0f（模型只加载一次，分段只影响读取粒度）" % DEFAULT_CHUNK)
    # transcription parameters, deliberately identical to transcribe.py
    p.add_argument("--device", choices=["cuda", "cpu"], default="cuda")
    p.add_argument("--compute", default=None, help="默认 cuda=float16 / cpu=int8")
    p.add_argument("--language", default="auto",
                   help="zh / en / ... ; auto = 自动检测（默认）。填错语言比不填更糟")
    p.add_argument("--beam-size", type=int, default=None,
                   help="默认 cuda=5 / cpu=1（CPU 上 beam search 多花 30-40%% 时间）")
    p.add_argument("--min-silence", type=int, default=300)
    p.add_argument("--no-vad", action="store_true")
    p.add_argument("--no-prompt", action="store_true", help="仅用于消融实验")
    p.add_argument("--vocab", default=None,
                   help="术语表 UTF-8 文本（每行一个），注入 initial_prompt；只是提示，不保证写对")
    p.add_argument("--punct", choices=["auto", "rule", "off"], default="auto",
                   help="中文规则标点：auto = 仅当模型输出几乎没有标点时补句末/逗号")
    p.add_argument("--no-simplified", action="store_true",
                   help="保留模型输出的繁体字（默认繁→简归一）")
    p.add_argument("--hallucination-silence-threshold", type=float, default=None)
    p.add_argument("--cpu-threads", type=int, default=8)
    p.add_argument("--no-fallback", action="store_true")
    # source options
    p.add_argument("--audio-dir", default=None, help="窗口 WAV 的存放目录（默认临时目录）")
    p.add_argument("--keep-audio", action="store_true", help="保留窗口 WAV（默认结束后删除）")
    p.add_argument("--cookies", default=None, help="cookie 文件路径（不打印内容）")
    p.add_argument("--cookies-from-browser", default=None, metavar="BROWSER")
    p.add_argument("--timeout", type=float, default=None, help="网络超时秒数")
    p.add_argument("--retries", type=int, default=None, help="网络重试次数")
    p.add_argument("--prefer-height", type=int, default=None)
    p.add_argument("--max-height", type=int, default=None)
    p.add_argument("--defn", default=None, help="央视频清晰度：hd / shd / fhd")
    p.add_argument("--proxy", default=None,
                   help="ffmpeg 用的 HTTP 代理；默认取 HTTPS_PROXY/HTTP_PROXY/ALL_PROXY")
    p.add_argument("--no-proxy", action="store_true",
                   help="即使环境变量里有代理也不传给 ffmpeg")
    p.add_argument("--workers", type=int, default=None, help="分片下载并发，默认 4")
    p.add_argument("--ffmpeg", default=None, help="ffmpeg 路径")
    p.add_argument("--qc", action="store_true", help="转写后跑 qc_check 并把结果写进 JSON")
    p.add_argument("--json", action="store_true", help="把最终 JSON 打印到 stdout")
    return p


def source_opts(args):
    return registry.merge_opts({
        "cookies": args.cookies,
        "cookies_from_browser": args.cookies_from_browser,
        "timeout": args.timeout, "retries": args.retries,
        "prefer_height": args.prefer_height, "max_height": args.max_height,
        "defn": args.defn, "ffmpeg": args.ffmpeg,
        "proxy": "" if args.no_proxy else args.proxy,
    })


def asr_args(args, prompt):
    """The exact attribute names transcribe.transcribe() reads."""
    return argparse.Namespace(
        language=tr.resolve_language(args.language), beam_size=args.beam_size,
        no_vad=args.no_vad, min_silence=args.min_silence,
        hallucination_silence_threshold=args.hallucination_silence_threshold,
        prompt=prompt)


def plan_windows(start, end, chunk, duration):
    if duration:
        end = min(end, float(duration))
    if end - start <= 0.2:
        raise JobError("窗口太短或超出视频长度（%.2f-%.2f）" % (start, end))
    if chunk <= 0:
        raise JobError("--chunk 必须大于 0")
    chunk = min(chunk, MAX_CHUNK)
    windows = []
    t = start
    while t < end - 1e-6:
        windows.append((round(t, 3), round(min(t + chunk, end), 3)))
        t += chunk
    return windows


def embed_source(info):
    playlist = info.get("playlist") or {}
    return {
        "platform": info.get("platform"),
        "platform_label": info.get("platform_label"),
        "source_type": info.get("source_type"),
        "adapter": info.get("adapter"),
        "url": info.get("url"),
        "media_id": info.get("media_id"),
        "title": info.get("title"),
        "author": info.get("author"),
        "published": info.get("published"),
        "duration": info.get("duration"),
        "thumbnail": info.get("thumbnail"),
        "status": info.get("status"),
        "video_streams": info.get("video_streams") or [],
        "audio_streams": info.get("audio_streams") or [],
        "subtitles": info.get("subtitles") or [],
        "login_required": info.get("login_required"),
        "playlist": {"type": playlist.get("type"), "segment_count": playlist.get("segment_count"),
                     "encrypted": playlist.get("encrypted"), "duration": playlist.get("duration")},
    }


def run_windows(info, windows, args, opts, audio_dir, prompt):
    """Fetch + transcribe every window with one model load. Returns (items, windows_rows, ...)"""
    a = asr_args(args, prompt)
    device = args.device
    compute = args.compute or ("float16" if device == "cuda" else "int8")
    dll_dirs = tr.prepare_cuda_dlls() if device == "cuda" else []

    t0 = time.time()
    try:
        model = tr.build_model(args.model, device, compute, args.cpu_threads)
    except Exception as exc:
        if device != "cuda" or args.no_fallback or not tr.looks_like_gpu_failure(exc):
            raise JobError("模型加载失败（%s/%s）：%s: %s"
                           % (device, compute, type(exc).__name__, str(exc)[:300]))
        print("GPU 模型加载失败，改用 CPU\n  %s: %s" % (type(exc).__name__, exc),
              file=sys.stderr)
        fallback = "%s: %s" % (type(exc).__name__, str(exc)[:300])
        device, compute = "cpu", "int8"
        fallback_load_s = round(time.time() - t0, 2)
        t0 = time.time()
        model = tr.build_model(args.model, device, compute, args.cpu_threads)
        load_s = round(time.time() - t0, 2)
    else:
        fallback, fallback_load_s, load_s = None, None, round(time.time() - t0, 2)

    items, rows, warnings = [], [], []
    asr_s = 0.0
    covered_total = 0.0
    spans = []
    failed = []
    audio_spans = []          # absolute [start, end) with real decoded audio
    missing_all = []          # absolute [start, end) padded with silence
    incomplete_windows = []   # windows that lost at least one fragment
    unreliable = []           # windows whose decoded audio does not line up
    missing_segments_total = 0
    discontinuity_crossed = False
    detected_language = None
    for idx, (ws, we) in enumerate(windows, 1):
        wav = os.path.join(audio_dir, "w_%03d_%d_%d.wav"
                           % (idx, int(ws), int(we)))
        label = "%s-%s" % (base.hms(ws), base.hms(we))
        print("[%d/%d] %s 取音频 …" % (idx, len(windows), label))
        try:
            fetched = ms.fetch_audio(info, ws, we, wav, opts)
        except Exception as exc:
            msg = "[%s] 取音频失败：%s" % (label, base.redact(str(exc), 240))
            warnings.append(msg)
            failed.append((ws, we, msg))
            print("  ! %s" % msg, file=sys.stderr)
            continue
        print("  音频 %s：method=%s %.1f KB %.2fs"
              % (label, fetched.get("method"), (fetched.get("bytes") or 0) / 1024.0,
                 fetched.get("elapsed") or 0.0))
        t1 = time.time()
        try:
            segs, _info = tr.transcribe(model, wav, a, prompt)
        except Exception as exc:
            if device == "cuda" and not args.no_fallback and tr.looks_like_gpu_failure(exc):
                print("GPU 转写失败，改用 CPU 重试本段\n  %s: %s"
                      % (type(exc).__name__, exc), file=sys.stderr)
                fallback = fallback or ("%s: %s" % (type(exc).__name__, str(exc)[:300]))
                fallback_load_s = (fallback_load_s or 0.0) + 0.0
                device, compute = "cpu", "int8"
                model = tr.build_model(args.model, device, compute, args.cpu_threads)
                try:
                    segs, _info = tr.transcribe(model, wav, a, prompt)
                except Exception as exc2:
                    msg = "[%s] CPU 转写也失败：%s" % (label, str(exc2)[:240])
                    warnings.append(msg)
                    failed.append((ws, we, msg))
                    print("  ! %s" % msg, file=sys.stderr)
                    continue
            else:
                msg = "[%s] 转写失败：%s" % (label, str(exc)[:240])
                warnings.append(msg)
                failed.append((ws, we, msg))
                print("  ! %s" % msg, file=sys.stderr)
                continue
        cost = round(time.time() - t1, 2)
        asr_s += cost
        detected_language = getattr(_info, "language", None) or detected_language
        offset = float(fetched.get("covered_start", ws))
        chunk_items = [{"s": round(float(seg.start) + offset, 2),
                        "e": round(float(seg.end) + offset, 2),
                        "t": seg.text} for seg in segs]
        # A window that cuts mid-sentence makes Whisper invent a sign-off and
        # stamp it past the window end (QC: TAIL OVERRUN +29.6 s).
        chunk_items, dropped = tn.trim_overrun(chunk_items, we)
        if dropped:
            warnings.append("[%s] 丢弃越界幻觉尾句 %d 段：%s"
                            % (label, len(dropped),
                               base.redact(" / ".join(d["t"] for d in dropped), 80)))
        items.extend(chunk_items)
        count = len(chunk_items)
        covered_start = float(fetched.get("covered_start", ws))
        covered_end = float(fetched.get("covered_end", we))
        covered = covered_end - covered_start
        audio_seconds = float(fetched.get("audio_seconds") or covered)
        # media_stream.fetch_audio reports these on the SOURCE timeline (a
        # window 60-80 with a hole at 65 says [65, 66], not [5, 6]); adding
        # ws again would move every hole by the window start.
        missing_intervals = fetched.get("missing_intervals") or []
        audio_intervals = fetched.get("audio_intervals") or [[ws, we]]
        tl = fetched.get("timeline") if isinstance(fetched.get("timeline"), dict) else {}
        covered_total += audio_seconds
        spans.append((covered_start, covered_end))
        # Do not reuse the name `a` here: it holds the ASR argparse.Namespace
        # that tr.transcribe() reads. Rebinding it to an interval float made
        # every window after the first fail with
        # "'float' object has no attribute 'language'" (see run_v16 report).
        for lo, hi in audio_intervals:
            if float(hi) > float(lo):
                audio_spans.append((round(float(lo), 3), round(float(hi), 3)))
        for lo, hi in missing_intervals:
            missing_all.append((round(float(lo), 3), round(float(hi), 3)))
        missing_segments_total += int(fetched.get("missing_segments") or 0)
        if fetched.get("incomplete"):
            incomplete_windows.append([ws, we])
        if tl.get("reliable") is False:
            unreliable.append({"start": ws, "end": we,
                               "issues": tl.get("issues") or []})
        if tl.get("discontinuity_crossed"):
            discontinuity_crossed = True
        rows.append({"start": ws, "end": we,
                     "method": fetched.get("method"),
                     "covered_start": fetched.get("covered_start"),
                     "covered_end": fetched.get("covered_end"),
                     "segments": fetched.get("segments"),
                     "missing_segments": fetched.get("missing_segments"),
                     "bytes": fetched.get("bytes"),
                     "audio_seconds": round(audio_seconds, 3),
                     "incomplete": bool(fetched.get("incomplete")),
                     "missing_intervals": missing_intervals,
                     "missing_fragments": (fetched.get("missing_fragments") or [])[:20],
                     "missing_fragments_truncated": bool(
                         fetched.get("missing_fragments_truncated")),
                     "timeline": tl,
                     "asr_s": cost, "asr_segments": count,
                     "warnings": fetched.get("warnings") or []})
        print("  %s：%d 段 / %d 字，ASR %.2fs"
              % (label, count, sum(len(seg.text) for seg in segs), cost))
        if not args.keep_audio:
            try:
                os.remove(wav)
            except OSError:
                pass
    # Same post-processing as transcribe.py (繁→简, rule punctuation when the
    # model gave none); applied once to the merged, absolute-timeline items.
    # The language that matters here is the one the model detected, not the
    # value "auto" the caller passed.
    language = detected_language or getattr(args, "language", None) or "zh"
    norm = tn.normalize_items(items, language,
                              simplified=not getattr(args, "no_simplified", False),
                              punct=getattr(args, "punct", "auto"))
    return {"items": items, "rows": rows, "warnings": warnings, "failed": failed,
            "language": language,
            "device": device, "compute": compute, "fallback": fallback,
            "fallback_load_s": fallback_load_s, "load_s": load_s,
            "asr_s": round(asr_s, 2), "covered_total": round(covered_total, 2),
            "text_norm": norm,
            "timeline_start": round(min(s for s, _ in spans), 3) if spans else None,
            "timeline_end": round(max(e for _, e in spans), 3) if spans else None,
            # absolute timeline facts: what was decoded, what is silence padding
            "audio_spans": ms._merge_intervals(audio_spans),
            "missing_intervals": ms._merge_intervals(missing_all),
            "missing_segments": missing_segments_total,
            "incomplete_windows": incomplete_windows,
            "unreliable_windows": unreliable,
            "discontinuity_crossed": discontinuity_crossed,
            "requested_seconds": round(sum(we - ws for ws, we in windows), 3),
            "dll_dirs": dll_dirs}


def judge_status(items, failed, incomplete_windows, unreliable, coverage_ratio,
                 qc_status=None):
    """Task-level verdict, deliberately separate from exit codes and QC status.

    A generated MD file is not success: a window that lost fragments is padded
    with silence (timestamps stay right, the words are missing), so the run is
    partial at best. A window whose decoded audio does not line up is worse:
    every downstream timestamp may be off, so it needs human review.
    """
    if not items:
        return "failed", ["没有任何窗口转写成功"]
    reasons = []
    if unreliable:
        reasons.append("时间轴不可靠：%d 个窗口的解码结果与请求区间不一致"
                       % len(unreliable))
    if incomplete_windows:
        reasons.append("窗口不完整：%d 个窗口缺失分片，缺失部分以静音占位"
                       % len(incomplete_windows))
    if failed:
        reasons.append("取音频/转写失败窗口 %d 个" % len(failed))
    if coverage_ratio < 0.98 and not (incomplete_windows or failed):
        reasons.append("请求区间只覆盖 %.1f%% 音频" % (coverage_ratio * 100))
    if qc_status == "ERROR":
        return "failed", reasons + ["QC：ERROR（输出数据/格式错误）"]
    if qc_status == "REVIEW":
        return "needs_review", reasons + ["QC：REVIEW（需人工复核）"]
    if unreliable:
        return "needs_review", reasons
    if reasons:
        return "partial", reasons
    return "completed", []


def summarize(items, covered_total, asr_s, prompt, args, info, windows, result, start, end):
    text = "".join(x["t"] for x in items)
    minutes = covered_total / 60.0 if covered_total else 0
    gaps = [(items[i + 1]["s"] - items[i]["e"]) for i in range(len(items) - 1)]
    # Segments keep the ORIGINAL timeline (window start == 0 for a whole video,
    # 60 for a 60-80 s window), so duration is the end of that timeline, not the
    # length of the audio we happened to fetch. Otherwise qc_check sees
    # last.e (79.5) > duration (20) and reports a hallucinated tail.
    timeline_start = result.get("timeline_start")
    timeline_end = result.get("timeline_end") or covered_total
    requested_seconds = float(result.get("requested_seconds") or (end - start))
    audio_seconds = round(covered_total, 3)
    coverage_ratio = (max(0.0, min(1.0, audio_seconds / requested_seconds))
                      if requested_seconds > 0 else 1.0)
    coverage_ratio = round(coverage_ratio, 4)
    missing_intervals = result.get("missing_intervals") or []
    incomplete_windows = result.get("incomplete_windows") or []
    unreliable = result.get("unreliable_windows") or []
    task_status, task_reasons = judge_status(
        items, result["failed"], incomplete_windows, unreliable, coverage_ratio)
    stats = {
        "chars_per_min": round(len(text) / minutes, 1) if minutes else 0,
        "segs_per_min": round(len(items) / minutes, 1) if minutes else 0,
        "punct_per_100": tr.punct_per_100(text),
        "max_gap_s": round(max(gaps), 2) if gaps else 0.0,
        "tail_gap_s": round(timeline_end - items[-1]["e"], 2) if items else None,
    }
    return {
        "tag": args.tag or os.path.splitext(os.path.basename(args.out))[0],
        "engine": "faster-whisper",
        "model": os.path.basename(args.model.rstrip("/\\")),
        "device": result["device"], "compute": result["compute"],
        "wav": None,
        "duration": round(timeline_end, 2),
        "window": {
            "start": round(timeline_start if timeline_start is not None else start, 3),
            "end": round(timeline_end, 3),
            "seconds": audio_seconds,
            "requested_seconds": round(requested_seconds, 3),
            "coverage_ratio": coverage_ratio,
            "incomplete": bool(incomplete_windows),
            "requested_start": start,
            "requested_end": end,
            "chunk_seconds": args.chunk,
        },
        "language": result.get("language") or args.language,
        "language_requested": args.language,
        "params": {
            "beam_size": args.beam_size,
            "beam_size_source": getattr(args, "beam_size_source", "explicit"),
            "vad_filter": not args.no_vad,
            "min_silence_duration_ms": args.min_silence,
            "condition_on_previous_text": False,
            "initial_prompt": prompt,
            "vocab": getattr(args, "vocab_info", {"file": None, "terms": 0}),
            "simplified": not getattr(args, "no_simplified", False),
            "punct": getattr(args, "punct", "auto"),
            "temperature": [0.0, 0.2, 0.4],
            "word_timestamps": False,
            "hallucination_silence_threshold": args.hallucination_silence_threshold,
            "no_fallback": args.no_fallback,
            "chunk_seconds": args.chunk, "requested_start": start, "requested_end": end,
        },
        "timestamps": True, "segments": items, "text": text, "chars": len(text),
        "text_norm": dict(result.get("text_norm") or {},
                          rule_punctuated=(result.get("text_norm") or {}).get("punct") == "rule"),
        "stats": stats, "load_s": result["load_s"], "asr_s": result["asr_s"],
        "rtf_x": round(covered_total / max(result["asr_s"], 1e-6), 2),
        "cuda_dll_dirs": result["dll_dirs"],
        "fallback": result["fallback"],
        "fallback_load_s": result["fallback_load_s"],
        "source": embed_source(info),
        "windows": result["rows"],
        "failed_windows": [{"start": a, "end": b, "error": msg}
                           for a, b, msg in result["failed"]],
        "warnings": result["warnings"],
        "timeline": {
            "placement": "playlist",
            "requested": [start, end],
            "audio_intervals": result.get("audio_spans") or [],
            "audio_seconds": audio_seconds,
            "coverage_ratio": coverage_ratio,
            "missing_intervals": missing_intervals,
            "missing_audio_s": round(sum(b - a for a, b in missing_intervals), 3),
            "missing_segments": result.get("missing_segments") or 0,
            "discontinuity_crossed": bool(result.get("discontinuity_crossed")),
            "windows_total": len(result["rows"]),
            "windows_incomplete": len(incomplete_windows),
            "windows_failed": len(result["failed"]),
            "unreliable_windows": unreliable,
            "reliable": not unreliable,
            "complete": not incomplete_windows and not result["failed"],
        },
        **tasks.normalize(task_status, task_reasons),
        "error": None,
    }


def write_json_only(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    os.replace(tmp, path)


def main(argv=None):
    args = build_parser().parse_args(argv)
    if not os.path.isfile(os.path.join(args.model, "model.bin")):
        print("模型目录缺少 model.bin：%s" % args.model, file=sys.stderr)
        return 2
    args.beam_size, args.beam_size_source = tr.resolve_beam_size(args.beam_size, args.device)
    opts = source_opts(args)
    info = ms.probe(args.target, opts)
    if not base.is_usable(info):
        print("来源不可用：%s" % base.summary_line(info), file=sys.stderr)
        print("提示：%s" % base.redact(info.get("error") or "", 300), file=sys.stderr)
        return 2
    info = base.normalize(info)
    duration = info.get("duration")
    chunk = min(max(args.chunk, 10.0), MAX_CHUNK)
    end = args.end
    if end is None:
        end = float(duration) if duration else args.start + chunk
    try:
        windows = plan_windows(args.start, end, chunk, duration)
    except JobError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.chunk > MAX_CHUNK:
        print("--chunk %.0f s 超过单窗口上限 %.0f s，已按 %.0f s 分段"
              % (args.chunk, MAX_CHUNK, MAX_CHUNK), file=sys.stderr)
    prompt, args.vocab_info = tr.build_prompt(args)
    audio_dir = args.audio_dir or tempfile.mkdtemp(prefix="asr_online_")
    os.makedirs(audio_dir, exist_ok=True)
    if not args.json:
        print("来源：%s | %s" % (info.get("platform_label") or info.get("platform"),
                                info.get("title") or info.get("url")))
        print("时长：%s | 窗口：%s（%d 段，每段 %.0f s）"
              % (base.hms(duration) if duration else "未知",
                 "%s-%s" % (base.hms(windows[0][0]), base.hms(windows[-1][1])),
                 len(windows), chunk))
    try:
        result = run_windows(info, windows, args, opts, audio_dir, prompt)
    except JobError as exc:
        print(str(exc), file=sys.stderr)
        return 4
    finally:
        if not args.keep_audio and not args.audio_dir:
            shutil.rmtree(audio_dir, ignore_errors=True)
    if not result["items"]:
        print("没有任何窗口转写成功", file=sys.stderr)
        return 3
    data = summarize(result["items"], result["covered_total"], result["asr_s"], prompt,
                     args, info, windows, result, args.start, end)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    md_path = os.path.splitext(args.out)[0] + ".md"
    win = data["window"]
    md = ["# %s\n\n- 设备: %s / %s | 取音频: %.2fs | 时间轴: %s-%s | 实时倍率: %s×\n"
          % (data["tag"], data["device"], data["compute"], win["seconds"],
             base.hms(win["start"]), base.hms(win["end"]), data["rtf_x"]),
          "- 来源: %s | %s | 请求窗口 %s-%s\n"
          % (data["source"]["platform_label"] or data["source"]["platform"],
             data["source"]["title"] or data["source"]["url"],
             base.hms(args.start), base.hms(end))]
    if data["params"].get("beam_size_source") == "cpu-default":
        md.append("- 参数: CPU 默认档 beam_size=1（--beam-size 可改）\n")
    if (data["params"].get("vocab") or {}).get("terms"):
        md.append("- 术语表: %s（%d 条，已注入提示词；仅作提示，不保证写对）\n"
                  % (data["params"]["vocab"]["file"], data["params"]["vocab"]["terms"]))
    norm = data.get("text_norm") or {}
    if norm.get("simplified_chars") or norm.get("punct") == "rule":
        md.append("- 文本: %s\n" % tn.note(norm))
    if data["task_status"] != "completed":
        md.append("- 任务状态: %s | %s\n"
                  % (data["task_status"], "；".join(data["task_reasons"])))
    md.append("\n")
    for x in data["segments"]:
        md.append("[%.2f - %.2f] %s\n\n" % (x["s"], x["e"], x["t"]))
    tr.write_pair(args.out, data, md_path, md)

    if args.qc:
        verdict = qc.check(args.out, qc.DEFAULT_GAP, qc.DEFAULT_TAIL)
        data["qc"] = {"status": verdict.get("status"), "errors": verdict.get("errors"),
                      "red": verdict.get("red"), "warn": verdict.get("warn"),
                      "max_gap_s": verdict.get("max_gap_s"),
                      "tail_gap_s": verdict.get("tail_gap_s")}
        # a REVIEW from QC is a task-level "needs_review", not a clean success
        status, reasons = judge_status(
            data["segments"], data["timeline"]["windows_failed"],
            data["timeline"]["windows_incomplete"],
            data["timeline"]["unreliable_windows"],
            data["timeline"]["coverage_ratio"], qc_status=verdict.get("status"))
        if status != data["task_status"] or reasons != data["task_reasons"]:
            data["task_status"], data["task_reasons"] = status, reasons
        write_json_only(args.out, data)
        if not args.json:
            print("QC：%s%s" % (verdict.get("status"),
                                (" | " + "; ".join((verdict.get("errors") or []) +
                                                   (verdict.get("red") or [])))
                                if (verdict.get("errors") or verdict.get("red")) else ""))

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print("OK %s | %s/%s | %.2fs audio in %.2fs (%.2fx) | timeline %s-%s"
              " | %d segs / %d chars%s"
              % (data["tag"], data["device"], data["compute"], win["seconds"],
                 data["asr_s"], data["rtf_x"],
                 base.hms(win["start"]), base.hms(win["end"]),
                 len(data["segments"]), data["chars"],
                 " | CPU FALLBACK" if data["fallback"] else ""))
        print("  任务状态：%s%s"
              % (data["task_status"],
                 ("：" + "；".join(data["task_reasons"]))
                 if data["task_reasons"] else ""))
        tl = data["timeline"]
        if not tl["complete"]:
            print("  窗口不完整：%d 个（缺失 %.2fs 音频，已以静音占位）"
                  % (tl["windows_incomplete"], tl["missing_audio_s"]),
                  file=sys.stderr)
        if data["failed_windows"]:
            print("  失败窗口 %d 个（见 JSON failed_windows）" % len(data["failed_windows"]),
                  file=sys.stderr)
        if not tl["reliable"]:
            print("  警告：时间轴不可靠，见 JSON timeline.unreliable_windows",
                  file=sys.stderr)
        print("   json:", args.out)
        print("   md  :", md_path)
        print("   next: python scripts/qc_check.py \"%s\"" % args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
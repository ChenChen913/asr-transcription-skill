# -*- coding: utf-8 -*-
"""Transcribe one 16 kHz mono WAV into the JSON/MD schema consumed by qc_check.py.

Reads only the input WAV and model directory; writes one .json and one .md.
A CUDA failure falls back to CPU int8 only when the error is actually GPU
related (cuda / cublas / cudnn / nvml / out of memory / ...). Broken input,
broken model files and bad parameters fail fast with the original error instead
of being retried on CPU. The device actually used is recorded in the output.

Exit codes: 0 ok | 2 unusable input/model | 3 failed on requested device |
4 both GPU and CPU attempts failed.

Input (v1.6): `--wav` still takes a 16 kHz mono WAV, but it also takes a local
video/audio file in any container ffmpeg reads (decoded to a temporary WAV) and
an http(s) platform / stream link (resolved through adapters/, whole file
fetched through media_stream; anything longer than one window is refused with a
pointer to online_transcribe.py). What was actually read is recorded in the
`input` block of the JSON.

Post-processing (v1.6): for Chinese output the text is converted traditional ->
simplified (table in text_norm.py, `--no-simplified` to keep the raw text) and,
only when the model produced essentially no punctuation, given rule-based
sentence marks (`--punct auto|rule|off`). Both are reported in `text_norm`;
rule punctuation is a readability aid, never a model output.

Example:
  python scripts/transcribe.py --wav audio/S1.wav \
      --model D:/hf-models/faster-whisper-large-v3-turbo --out out/A1_S1.json
  python scripts/transcribe.py --wav clip.mp4 --model <dir> --out out/clip.json
  python scripts/transcribe.py --wav "https://www.bilibili.com/video/BV..." \
      --model <dir> --out out/clip.json --vocab terms.txt
  python scripts/qc_check.py out/A1_S1.json
"""
import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import time
import unicodedata
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import task_status as tasks  # noqa: E402
import text_norm as tn  # noqa: E402

DEFAULT_PROMPT = "以下是普通话的句子，请使用简体中文，并加上标点符号。"
# Whisper's initial_prompt is a style hint, not a glossary; a long list makes
# the prompt drift and costs tokens on every window, so cap it.
MAX_VOCAB_TERMS = 200
MAX_VOCAB_CHARS = 1000
URL_RE = re.compile(r"^https?://", re.I)

# A substring match on "type name + message". Deliberately tight: falling back
# to CPU never fixes a missing model file or an undecodable WAV, it only doubles
# the wait and buries the real error.
GPU_ERROR_HINTS = ("cuda", "cublas", "cudnn", "cudart", "nvml",
                   "no kernel image", "out of memory", "gpu")

# os.add_dll_directory() returns a handle whose close() removes the directory
# again. Dropping the return value closes it immediately, so the directories
# must be kept alive for the whole process.
_DLL_HANDLES = []


def cuda_dll_dirs():
    """Yield cublas/cudnn bin dirs that exist in user or system site-packages."""
    import site
    bases = []
    for getter in ("getusersitepackages", "getsitepackages"):
        try:
            v = getattr(site, getter)()
            bases += v if isinstance(v, list) else [v]
        except Exception:
            pass
    seen = set()
    for b in bases:
        for sub in ("cublas", "cudnn"):
            d = os.path.join(b, "nvidia", sub, "bin")
            if os.path.isdir(d) and d not in seen:
                seen.add(d)
                yield d


def prepare_cuda_dlls():
    """Make nvidia pip DLLs findable and KEEP the directory handles alive.

    Two mechanisms are kept on purpose: the handle covers LoadLibraryEx with
    LOAD_LIBRARY_SEARCH_* flags, PATH covers plain LoadLibrary lookups
    (ctranslate2 uses the latter on Windows, so removing PATH is not an option).
    """
    found = []
    path_parts = os.environ.get("PATH", "").split(os.pathsep)
    for d in cuda_dll_dirs():
        if hasattr(os, "add_dll_directory"):
            try:
                _DLL_HANDLES.append(os.add_dll_directory(d))
            except OSError as e:
                print("warn: add_dll_directory failed for %s: %s" % (d, e),
                      file=sys.stderr)
        if d not in path_parts:
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
            path_parts.insert(0, d)
        found.append(d)
    return found


def wav_duration(path):
    with wave.open(path, "rb") as f:
        return f.getnframes() / float(f.getframerate())


def read_duration(path):
    """Fail fast with a readable message instead of a traceback."""
    try:
        duration = wav_duration(path)
    except Exception as e:
        print("cannot read WAV %s: %s: %s" % (path, type(e).__name__, e),
              file=sys.stderr)
        sys.exit(2)
    if duration <= 0:
        print("WAV has zero length: %s" % path, file=sys.stderr)
        sys.exit(2)
    return duration


def judge_task(items):
    """Empty transcript -> needs_review, not a silent success.

    A file with 0 segments still produces a valid JSON/MD pair, so exit code
    and file existence cannot be used as proof of success: qc_check.py rejects
    it as ERROR. Silent audio legitimately yields no speech, so this is not
    "failed" either - it needs a human to confirm the input.
    """
    if items:
        return tasks.normalize("completed")
    return tasks.normalize(
        "needs_review", ["transcript is empty: verify the audio contains speech"])


def write_pair(json_path, data, md_path, lines):
    """Write the JSON + MD deliverable as one unit.

    Each file is staged as `<name>.tmp` and renamed into place, and the MD is
    renamed **before** the JSON. That order is the whole point: it makes
    "json exists" imply "md exists", so a hard kill (Ctrl-C, power loss,
    --timeout) can never leave a complete-looking JSON next to a missing
    transcript. batch_transcribe.py treats the pair as the unit of work and
    would otherwise either report a half-deliverable as ok, or re-run the file
    on every subsequent batch.
    """
    jtmp, mtmp = json_path + ".tmp", md_path + ".tmp"
    with open(mtmp, "w", encoding="utf-8", newline="\n") as fh:
        for line in lines:
            fh.write(line)
    with open(jtmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    os.replace(mtmp, md_path)
    os.replace(jtmp, json_path)


def punct_per_100(text):
    n = len(re.findall(r"[，。！？、,.!?;；:：]", unicodedata.normalize("NFKC", text)))
    return round(n / max(len(text), 1) * 100, 2)


def resolve_beam_size(requested, device):
    """(beam_size, source). CPU runs get beam 1 unless the user said otherwise.

    docs/实测报告_20261130_新闻周刊.md §三.1: beam_size=5 on a phone CPU made
    a 180 s window take 354 s. Beam search buys little on Chinese speech and
    costs 30-40% wall time, so the CPU default is 1. The value in the JSON is
    always the one actually used, and `beam_size_source` says where it came
    from, so a GPU/CPU comparison cannot accidentally mix the two.
    """
    if requested is not None:
        return int(requested), "explicit"
    return (1, "cpu-default") if device == "cpu" else (5, "gpu-default")


def load_vocab(path):
    """Terms from a text file: one per line, or separated by commas/、/spaces.

    Lines starting with # are comments (the whole line, not just the word
    after the hash - a "# comment" line must never leak "comment" in as a
    proper noun).
    """
    with open(path, encoding="utf-8-sig") as fh:
        raw = fh.read()
    terms, seen, chars = [], set(), 0
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        for tok in re.split(r"[,，、;；\t ]+", line):
            tok = tok.strip().strip("\"'")
            if not tok or tok in seen:
                continue
            if len(terms) >= MAX_VOCAB_TERMS or chars + len(tok) > MAX_VOCAB_CHARS:
                break
            seen.add(tok)
            terms.append(tok)
            chars += len(tok)
    return terms


def resolve_language(value):
    """'auto' / '' / None -> None (let faster-whisper detect), else the code.

    Measured 2026-11-30: an English clip forced through --language zh came back
    as 24 characters of hallucination, while --language en produced 252 correct
    ones. The old default was zh, so every non-Chinese link was silently ruined.
    """
    v = str(value or "").strip().lower()
    if v in ("", "auto", "detect", "none"):
        return None
    return v


def build_prompt(a):
    """initial_prompt text and a JSON-safe description of what went into it."""
    # auto (language is None): no Chinese prompt. The prompt is a strong hint to
    # the language token, and with it the English clip above was decoded as
    # Chinese even when language detection was allowed.
    base = None if (getattr(a, "no_prompt", False)
                    or not getattr(a, "language", None)) else DEFAULT_PROMPT
    if not a.vocab:
        return base, {"file": None, "terms": 0}
    try:
        terms = load_vocab(a.vocab)
    except (OSError, UnicodeDecodeError) as exc:
        print("cannot read --vocab %s: %s" % (a.vocab, exc), file=sys.stderr)
        sys.exit(2)
    if not terms:
        print("--vocab %s contains no terms" % a.vocab, file=sys.stderr)
        sys.exit(2)
    glossary = "专有名词：" + "、".join(terms) + "。"
    prompt = glossary if base is None else base + glossary
    return prompt, {"file": os.path.basename(a.vocab), "terms": len(terms)}


def prepare_input(a):
    """(wav_path, input_block, temp_dir_or_None).

    A plain .wav is read as before. Any other local file is decoded with
    ffmpeg. An http(s) link is resolved by adapters/ and fetched whole through
    media_stream (timeline facts are kept so a lossy fetch degrades the task
    status instead of passing as complete).
    """
    src = a.wav
    if URL_RE.match(src):
        import media_stream as ms
        from adapters import base as abase, registry
        opts = registry.merge_opts({"ffmpeg": a.ffmpeg, "cookies": a.cookies,
                                    "cookies_from_browser": a.cookies_from_browser})
        try:
            info = ms.probe(src, opts)
        except Exception as exc:
            print("cannot resolve %s: %s: %s" % (src, type(exc).__name__, exc),
                  file=sys.stderr)
            sys.exit(2)
        if not abase.is_usable(info):
            print("link resolved to nothing usable (%s): %s"
                  % (info.get("status_label") or info.get("status"),
                     abase.redact(info.get("error") or "", 300)), file=sys.stderr)
            sys.exit(2)
        duration = float(info.get("duration") or 0.0) or None
        if duration and duration > ms.MAX_WINDOW_SECONDS:
            print("online media is %.0f s, over the %.0f s single-window limit; "
                  "use scripts/online_transcribe.py with --start/--end"
                  % (duration, ms.MAX_WINDOW_SECONDS), file=sys.stderr)
            sys.exit(2)
        tmpdir = tempfile.mkdtemp(prefix="asr_input_")
        wav = os.path.join(tmpdir, "window.wav")
        try:
            fetched = ms.fetch_audio(info, 0.0, duration, wav, opts)
        except Exception as exc:
            shutil.rmtree(tmpdir, ignore_errors=True)
            print("cannot fetch audio from %s: %s: %s"
                  % (src, type(exc).__name__, abase.redact(str(exc), 300)),
                  file=sys.stderr)
            sys.exit(2)
        block = {"kind": "url", "url": src,
                 "platform": info.get("platform_label") or info.get("platform"),
                 "title": info.get("title"), "method": fetched.get("method"),
                 "source_duration": duration,
                 "warnings": fetched.get("warnings") or [],
                 "timeline": fetched.get("timeline")}
        return wav, block, tmpdir
    if src.lower().endswith(".wav"):
        return src, {"kind": "wav"}, None
    import media_stream as ms
    if not os.path.isfile(src):
        print("input not found: " + src, file=sys.stderr)
        sys.exit(2)
    if shutil.which(a.ffmpeg) is None and not os.path.isfile(a.ffmpeg):
        print("ffmpeg not found on PATH (needed to decode %s); pass --ffmpeg"
              % os.path.basename(src), file=sys.stderr)
        sys.exit(2)
    tmpdir = tempfile.mkdtemp(prefix="asr_input_")
    wav = os.path.join(tmpdir, "input.wav")
    try:
        ms.decode_file(os.path.abspath(src), wav, {"ffmpeg": a.ffmpeg})
    except Exception as exc:
        shutil.rmtree(tmpdir, ignore_errors=True)
        print("cannot decode %s: %s" % (src, exc), file=sys.stderr)
        sys.exit(2)
    return wav, {"kind": "decoded", "source": os.path.basename(src),
                 "ffmpeg": a.ffmpeg}, tmpdir


def timeline_verdict(block):
    """(status, reasons) implied by the fetch timeline of a URL input."""
    if not block or block.get("kind") != "url":
        return "completed", []
    tl = block.get("timeline") or {}
    reasons = []
    if tl.get("reliable") is False:
        reasons.append("时间轴不可靠：取流解码结果与请求区间不一致，请核对时间戳")
        return "needs_review", reasons
    if tl.get("incomplete"):
        missing = tl.get("missing_intervals") or []
        lost = sum(b - a for a, b in missing)
        reasons.append("窗口不完整：缺失分片以静音占位，缺失 %.1f s（%s）"
                       % (lost, "; ".join("%.1f-%.1f" % (a, b) for a, b in missing[:4])))
        return "partial", reasons
    return "completed", reasons


def build_model(model_dir, device, compute, cpu_threads):
    from faster_whisper import WhisperModel
    return WhisperModel(model_dir, device=device, compute_type=compute,
                        cpu_threads=cpu_threads)


def transcribe(model, wav, a, prompt):
    kwargs = dict(
        language=a.language,
        beam_size=a.beam_size,
        vad_filter=not a.no_vad,
        vad_parameters={"min_silence_duration_ms": a.min_silence},
        condition_on_previous_text=False,
        initial_prompt=prompt,
        temperature=[0.0, 0.2, 0.4],
        # word_timestamps stays False (faster-whisper default): this script has
        # no `words` field in its output, so enabling it would only cost time
        # (and nudge segment boundaries) while giving the caller nothing.
    )
    if a.hallucination_silence_threshold is not None:
        kwargs["hallucination_silence_threshold"] = a.hallucination_silence_threshold
    segments, info = model.transcribe(wav, **kwargs)
    segs = list(segments)  # force the generator so inference errors surface here
    return segs, info


def looks_like_gpu_failure(e):
    msg = ("%s %s" % (type(e).__name__, e)).lower()
    return any(h in msg for h in GPU_ERROR_HINTS)


def run_attempt(model_dir, wav, a, prompt, device, compute, timings):
    """One full attempt; timings captures each stage that actually completed.

    Keeping the two stages apart is what makes asr_s a pure inference number:
    a fallback must not hide the CPU model load inside the real-time factor.
    """
    t0 = time.time()
    model = build_model(model_dir, device, compute, a.cpu_threads)
    timings["load_s"] = round(time.time() - t0, 2)
    t1 = time.time()
    segs, info = transcribe(model, wav, a, prompt)
    timings["asr_s"] = round(time.time() - t1, 2)
    return segs, info


def main():
    ap = argparse.ArgumentParser(description="Transcribe one WAV into qc_check-compatible JSON + MD")
    ap.add_argument("--wav", required=True,
                    help="16 kHz mono WAV, any local media file (decoded with ffmpeg), or an http(s) link")
    ap.add_argument("--model", required=True, help="CTranslate2 model directory (5 files)")
    ap.add_argument("--out", required=True, help="output .json path; .md written alongside")
    ap.add_argument("--tag", default="")
    ap.add_argument("--device", choices=["cuda", "cpu"], default="cuda")
    ap.add_argument("--compute", default=None, help="default: float16 on cuda, int8 on cpu")
    ap.add_argument("--language", default="auto",
                    help="zh / en / ... ; auto = detect (default). A wrong code "
                         "is worse than no code: it turns other languages into hallucinations")
    ap.add_argument("--beam-size", type=int, default=None,
                    help="default: 5 on cuda, 1 on cpu (beam search costs 30-40%% on CPU)")
    ap.add_argument("--min-silence", type=int, default=300)
    ap.add_argument("--no-vad", action="store_true")
    ap.add_argument("--no-prompt", action="store_true", help="ablation only; not for production")
    ap.add_argument("--vocab", default=None,
                    help="UTF-8 text file of proper nouns to hint (one per line); injected into initial_prompt")
    ap.add_argument("--hallucination-silence-threshold", type=float, default=None)
    ap.add_argument("--cpu-threads", type=int, default=8)
    ap.add_argument("--no-fallback", action="store_true",
                    help="never retry on CPU; report the CUDA error as-is")
    ap.add_argument("--punct", choices=["auto", "rule", "off"], default="auto",
                    help="rule-based sentence marks for Chinese text: auto = only when the model gave none")
    ap.add_argument("--no-simplified", action="store_true",
                    help="keep traditional characters as transcribed (default: convert to simplified for zh)")
    ap.add_argument("--ffmpeg", default="ffmpeg", help="ffmpeg path for non-WAV / URL input")
    ap.add_argument("--keep-audio", action="store_true",
                    help="keep the temporary WAV decoded/fetched for a non-WAV input")
    ap.add_argument("--cookies", default=None, help="cookie file for a link that needs login (not printed)")
    ap.add_argument("--cookies-from-browser", default=None, metavar="BROWSER")
    a = ap.parse_args()

    if not os.path.isfile(os.path.join(a.model, "model.bin")):
        print("Model dir missing model.bin: " + a.model, file=sys.stderr)
        sys.exit(2)

    requested_beam = a.beam_size
    language_requested = a.language
    a.language = resolve_language(a.language)
    beam_size, beam_source = resolve_beam_size(requested_beam, a.device)
    a.beam_size = beam_size
    prompt, vocab_info = build_prompt(a)
    device = a.device
    compute = a.compute or ("float16" if device == "cuda" else "int8")
    dll_dirs = prepare_cuda_dlls() if device == "cuda" else []
    wav_path, input_block, temp_dir = prepare_input(a)
    duration = read_duration(wav_path)

    fallback = None
    fallback_load_s = None
    gpu_timings = {}
    try:
        try:
            segs, info = run_attempt(a.model, wav_path, a, prompt, device, compute,
                                     gpu_timings)
            load_s, asr_s = gpu_timings["load_s"], gpu_timings["asr_s"]
        except Exception as e:
            gpu_error = "%s: %s" % (type(e).__name__, str(e)[:300])
            if device != "cuda" or a.no_fallback or not looks_like_gpu_failure(e):
                # Not a GPU problem (or fallback disabled): retrying on CPU would
                # waste the same minutes and hide the real cause.
                print("transcription failed on %s\n  %s" % (device, gpu_error),
                      file=sys.stderr)
                sys.exit(3)
            print("GPU attempt failed, retrying on CPU\n  %s" % gpu_error,
                  file=sys.stderr)
            fallback_load_s = gpu_timings.get("load_s")
            device, compute = "cpu", "int8"
            # The CPU attempt gets the CPU default beam unless the user set one.
            beam_size, beam_source = resolve_beam_size(requested_beam, "cpu")
            a.beam_size = beam_size
            cpu_timings = {}
            try:
                segs, info = run_attempt(a.model, wav_path, a, prompt, device, compute,
                                         cpu_timings)
            except Exception as e2:
                print("both attempts failed\n  GPU: %s\n  CPU: %s: %s"
                      % (gpu_error, type(e2).__name__, e2), file=sys.stderr)
                sys.exit(4)
            load_s, asr_s = cpu_timings["load_s"], cpu_timings["asr_s"]
            fallback = gpu_error
    finally:
        if temp_dir and not a.keep_audio:
            shutil.rmtree(temp_dir, ignore_errors=True)

    items = []
    for s in segs:
        items.append({"s": round(float(s.start), 2), "e": round(float(s.end), 2),
                      "t": s.text})
    # info.language is what the model actually locked onto. When the caller asked
    # for auto this is the only honest value for the JSON, and text_norm needs it
    # to decide whether 繁→简 / punctuation applies at all.
    language = getattr(info, "language", None) or language_requested
    if str(language).strip().lower() in ("", "auto"):
        language = "unknown"
    raw_text = "".join(x["t"] for x in items)
    # A segment that overruns the file end is Whisper padding, not speech.
    items, dropped = tn.trim_overrun(items, duration)
    if dropped:
        print("丢弃越界尾句 %d 段：%s"
              % (len(dropped), " / ".join(d["t"] for d in dropped)[:80]),
              file=sys.stderr)
    norm = tn.normalize_items(items, language,
                              simplified=not a.no_simplified, punct=a.punct)
    text = "".join(x["t"] for x in items)
    minutes = duration / 60.0 if duration else 0
    gaps = [(items[i + 1]["s"] - items[i]["e"]) for i in range(len(items) - 1)]
    stats = {
        "chars_per_min": round(len(text) / minutes, 1) if minutes else 0,
        "segs_per_min": round(len(items) / minutes, 1) if minutes else 0,
        "punct_per_100": punct_per_100(text),
        "max_gap_s": round(max(gaps), 2) if gaps else 0.0,
        "tail_gap_s": round(duration - items[-1]["e"], 2) if items else None,
    }

    out = {
        "tag": a.tag or os.path.splitext(os.path.basename(a.out))[0],
        "engine": "faster-whisper", "model": os.path.basename(a.model.rstrip("/\\")),
        "device": device, "compute": compute, "wav": os.path.basename(wav_path),
        "input": input_block,
        "duration": round(duration, 2), "language": language,
        "language_requested": language_requested,
        "params": {"beam_size": a.beam_size, "beam_size_source": beam_source,
                   "vad_filter": not a.no_vad,
                   "min_silence_duration_ms": a.min_silence,
                   "condition_on_previous_text": False,
                   "initial_prompt": prompt, "vocab": vocab_info,
                   "temperature": [0.0, 0.2, 0.4],
                   "word_timestamps": False,
                   "hallucination_silence_threshold": a.hallucination_silence_threshold,
                   "no_fallback": a.no_fallback,
                   "simplified": not a.no_simplified, "punct": a.punct},
        "timestamps": True, "segments": items, "text": text, "chars": len(text),
        "text_norm": dict(norm, raw_chars=len(raw_text),
                          rule_punctuated=norm["punct"] == "rule"),
        # load_s / asr_s always describe the device that finally succeeded;
        # asr_s is pure inference, never model loading.
        "stats": stats, "load_s": load_s, "asr_s": asr_s,
        "rtf_x": round(duration / max(asr_s, 1e-6), 2),
        "cuda_dll_dirs": dll_dirs, "fallback": fallback,
        "fallback_load_s": fallback_load_s, "error": None,
    }
    verdict = judge_task(items)
    status, reasons = tasks.combine(verdict["task_status"], verdict["task_reasons"],
                                    *timeline_verdict(input_block))
    out.update(tasks.normalize(status, reasons))

    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    md_path = os.path.splitext(a.out)[0] + ".md"
    md = ["# %s\n\n- 设备: %s / %s | 时长: %.2fs | 实时倍率: %s×\n"
          % (out["tag"], device, compute, duration, out["rtf_x"])]
    if input_block.get("kind") == "url":
        md.append("- 输入: %s（%s，%s）\n"
                  % (input_block["url"], input_block.get("platform") or "link",
                     input_block.get("method")))
    elif input_block.get("kind") == "decoded":
        md.append("- 输入: %s（ffmpeg 解码为 16 kHz WAV）\n" % input_block["source"])
    if beam_source == "cpu-default":
        md.append("- 参数: CPU 默认档 beam_size=1（--beam-size 可改）\n")
    if vocab_info.get("terms"):
        md.append("- 术语表: %s（%d 条，已注入提示词；仅作提示，不保证写对）\n"
                  % (vocab_info["file"], vocab_info["terms"]))
    if norm.get("simplified_chars") or norm.get("punct") == "rule":
        md.append("- 文本: %s\n" % tn.note(norm))
    if out["task_status"] != "completed":
        md.append("- 任务状态: %s（%s）\n"
                   % (out["task_status"], "；".join(out["task_reasons"])))
    md.append("\n")
    for x in items:
        md.append("[%.2f - %.2f] %s\n\n" % (x["s"], x["e"], x["t"]))
    write_pair(a.out, out, md_path, md)

    print("OK %s | %s/%s | beam=%d | %.2fs audio in %.2fs (%.2fx) | %d segs / %d chars%s"
          % (out["tag"], device, compute, a.beam_size, duration, asr_s, out["rtf_x"],
             len(items), len(text), " | CPU FALLBACK" if fallback else ""))
    notes = []
    if norm.get("simplified_chars"):
        notes.append("t2s %d chars" % norm["simplified_chars"])
    if norm.get("punct") == "rule":
        notes.append("rule punctuation")
    if vocab_info.get("terms"):
        notes.append("vocab %d" % vocab_info["terms"])
    if notes:
        print("   text : " + ", ".join(notes))
    if out["task_status"] != "completed":
        print("   task : %s (%s)" % (out["task_status"], "; ".join(out["task_reasons"])))
    print("   json:", a.out)
    print("   md  :", md_path)
    print("   next: python scripts/qc_check.py \"%s\"" % a.out)


if __name__ == "__main__":
    main()

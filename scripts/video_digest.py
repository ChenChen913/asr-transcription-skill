#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""video_digest.py - one video (link or local file) -> one traceable digest.

The pipeline is deliberately staged, and every later stage is optional:

  1. resolve  - adapters.registry decides platform vs local vs direct stream.
  2. text     - official/platform subtitles first, then user-supplied official
                text, then ASR. A time-aligned subtitle track that covers the
                video is a trustworthy full text, so ASR is not repeated.
  3. frames   - a few frames for human orientation (reuses frame_grab.py).
  4. summary  - EXTRACTIVE (sentence scoring), from text only. There is no
                vision model here: the visual block says so instead of
                pretending to understand the picture.
  5. qc       - qc_check.py verdicts for the ASR transcript and for any timed
                subtitle text.

Output contract (own schema, transcribe.py schema untouched):
  <out-dir>/digest.json / digest.md    unified record, original timeline kept
  <out-dir>/transcript.json / .md      only when ASR ran, exact transcribe schema
  <out-dir>/frames/*.jpg + index.json  only when frames were grabbed

Honesty rules baked in: platform "official" subtitles are labelled as platform
tracks (not a human proofread), automatic captions are low confidence and never
replace ASR, user files are labelled "not verified against the video", and a
short/partial track is reported with its coverage instead of being called full.

Examples:
  python scripts/video_digest.py "https://www.yspapp.cn/6Ifc" \
      --model D:/hf-models/faster-whisper-large-v3-turbo \
      --out-dir out/news_20261128 --start 60 --end 240 --frames 6
  python scripts/video_digest.py talk.mp4 --out-dir out/talk --no-asr --frames 4
"""
import argparse
import datetime
import difflib
import json
import os
import re
import shutil
import sys
import tempfile
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for path in (ROOT, HERE):
    if path not in sys.path:
        sys.path.insert(0, path)

import extract_subs as es          # noqa: E402
import frame_grab as fg            # noqa: E402
import media_stream as ms          # noqa: E402
import online_transcribe as ot     # noqa: E402
import qc_check as qc              # noqa: E402
import task_status as tasks        # noqa: E402
import text_norm as tn            # noqa: E402
import transcribe as tr            # noqa: E402
from adapters import base, net, registry, tools  # noqa: E402

# A subtitle/official text below this share of the processed range is quoted as
# "partial", never presented as the full script of the video.
FULL_TEXT_COVERAGE = es.FULL_TEXT_COVERAGE

SCHEMA_VERSION = "digest-1"
DEFAULT_FRAMES = 8
HARD_MAX_FRAMES = fg.HARD_MAX_FRAMES
SUMMARY_MAX_CHARS = 600
SUMMARY_SENTENCES = 6
MIN_TRUST_COVERAGE = 0.80      # of the video timeline, for "full text"
MIN_TEXT_DENSITY = 0.5         # chars per second; below this the text is a stub
TEXT_KINDS = ("asr", "platform-subtitle", "platform-auto", "local-subtitle",
              "user-file")

CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
LATIN_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_+-]{2,}")
SENT_SPLIT = re.compile(r"(?<=[\u3002\uff01\uff1f!?\uff1b;])\s*|\n+")
WEAK_CHARS = set("的了是在有和与就都而及或被把对从到这那我你他她它们个很也又还只没")
STOPWORDS = set("""的 了 是 在 和 与 也 就 都 而 及 或 被 把 对 从 到 这 那 有 没有
一个 我们 你们 他们 它 我 你 他 她 这个 那个 就是 可以 因为 所以 但是 如果 已经
还是 不是 这样 那样 什么 怎么 为什么 以及 通过 进行 时候 目前 现在 大家 自己
""".split())


class DigestError(Exception):
    pass


# ------------------------------------------------------------ small helpers ---

def clock_seconds(text):
    """'00:01:02.500' / '01:02.500' / '1.5s' / '62.5' -> seconds (best effort)."""
    raw = str(text or "").strip().rstrip("s").strip()
    if not raw:
        return None
    if ":" in raw:
        parts = raw.split(":")
        if len(parts) > 3:
            return None
        total = 0.0
        for part in parts:
            try:
                total = total * 60.0 + float(part)
            except (TypeError, ValueError):
                return None
        return round(total, 3)
    try:
        return round(float(raw), 3)
    except (TypeError, ValueError):
        return None


def read_text_file(path):
    """(text, error). BOM wins, then utf-8, then gb18030 - same order as extract_subs."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        return None, "读不了文件：%s" % exc
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return raw.decode("utf-16"), ""
        except UnicodeDecodeError:
            pass
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc), ""
        except UnicodeDecodeError:
            continue
    return None, "无法解码文本（试过 utf-8 / gb18030 / utf-16）"


def _pipe_text(segs):
    text = "".join(s["t"] for s in segs)
    return text.strip()


def _dict_seg(s, e, t):
    s, e = float(s), float(e)
    if e < s:
        s, e = e, s
    return {"s": round(s, 3), "e": round(e, 3), "t": t.strip()}


# -------------------------------------------------------- subtitle parsers ---

def parse_json_subtitles(raw):
    """YouTube json3 / Bilibili json / generic list -> [{'s','e','t'}] or None."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    segs = []
    if isinstance(data, dict) and isinstance(data.get("body"), list):
        # Bilibili: {"body": [{"from": 1.2, "to": 3.4, "content": "..."}]}
        for it in data["body"]:
            if not isinstance(it, dict):
                continue
            s, e = it.get("from"), it.get("to")
            t = it.get("content")
            if s is None or e is None or not t:
                continue
            segs.append(_dict_seg(s, e, _strip_markup(t)))
    elif isinstance(data, dict) and isinstance(data.get("events"), list):
        # YouTube json3: {"events": [{"tStartMs": 0, "dDurationMs": 2000,
        #                              "segs": [{"utf8": "..."}]}]}
        for ev in data["events"]:
            if not isinstance(ev, dict):
                continue
            start = ev.get("tStartMs")
            dur = ev.get("dDurationMs")
            if start is None or dur is None:
                continue
            text = "".join((p or {}).get("utf8", "") for p in ev.get("segs") or [])
            text = _strip_markup(text.replace("\n", " "))
            if text:
                segs.append(_dict_seg(float(start) / 1000.0,
                                      (float(start) + float(dur)) / 1000.0, text))
    elif isinstance(data, list):
        for it in data:
            if not isinstance(it, dict):
                continue
            s = it.get("start", it.get("from", it.get("tStartMs")))
            e = it.get("end", it.get("to"))
            t = it.get("text", it.get("content"))
            if s is None or e is None or not t:
                continue
            if it.get("tStartMs") is not None:
                s, e = float(s) / 1000.0, float(e) / 1000.0
            segs.append(_dict_seg(s, e, _strip_markup(t)))
    return segs or None


def _strip_markup(text):
    return es.clean_text([str(text)])


def parse_ttml_subtitles(raw):
    """Minimal TTML: <p begin="..." end="...">text</p>; no styling support."""
    segs = []
    for m in re.finditer(r"<p\b[^>]*\bbegin\s*=\s*\"([^\"]+)\"[^>]*"
                         r"\bend\s*=\s*\"([^\"]+)\"[^>]*>(.*?)</p>",
                         raw, re.S | re.I):
        start = clock_seconds(m.group(1))
        end = clock_seconds(m.group(2))
        if start is None or end is None:
            continue
        text = _strip_markup(re.sub(r"<[^>]{0,300}>", " ", m.group(3)))
        if text:
            segs.append(_dict_seg(start, end, text))
    return segs or None


def parse_ass_subtitles(raw):
    """ASS/SSA Dialogue lines (yy-dlp sometimes serves .ass from Bilibili)."""
    segs = []
    for line in raw.splitlines():
        if not line.lower().startswith("dialogue:"):
            continue
        parts = line.split(":", 1)[1].split(",", 9)
        if len(parts) < 10:
            continue
        start, end = clock_seconds(parts[1].strip()), clock_seconds(parts[2].strip())
        if start is None or end is None:
            continue
        text = _strip_markup(re.sub(r"\{[^{}]{0,300}\}", "", parts[9]))
        if text:
            segs.append(_dict_seg(start, end, text))
    return segs or None


def parse_subtitle_text(raw, ext=""):
    """Try every parser we own; return ([segs], error). Never guesses silently."""
    ext = (ext or "").lower().lstrip(".")
    order = []
    if ext in ("vtt", "srt", "webvtt", "subrip"):
        order = ["cues"]
    elif ext in ("ass", "ssa"):
        order = ["ass"]
    elif ext in ("json", "json3", "srv1", "srv2", "srv3"):
        order = ["json"]
    elif ext in ("ttml", "dfxp", "xml"):
        order = ["ttml"]
    order += [k for k in ("cues", "json", "ttml", "ass") if k not in order]
    for kind in order:
        try:
            if kind == "cues":
                segs = es.parse_cues(raw)
            elif kind == "json":
                segs = parse_json_subtitles(raw)
            elif kind == "ttml":
                segs = parse_ttml_subtitles(raw)
            else:
                segs = parse_ass_subtitles(raw)
        except Exception:
            segs = None
        if segs:
            return segs, ""
    return None, "字幕内容无法解析（试过 SRT/VTT、JSON、TTML、ASS）"


def pick_subtitle(subs, want_lang):
    """Prefer a requested language; else the first usable entry."""
    entries = [s for s in (subs or []) if s.get("url")]
    if not entries:
        return None
    want = (want_lang or "").lower().split("-")[0].split("_")[0]
    for s in entries:
        lang = str(s.get("lang") or "").lower()
        if not want:
            return s
        if lang.split("-")[0] == want:
            return s
        aliases = es.LANG_ALIASES.get(want) or set()
        if lang in aliases or lang.split("-")[0] in aliases:
            return s
    return entries[0]


# ------------------------------------------------------------- text assess ---

def assess_text(text, segs, duration, kind, detail=None, span=None):
    """Describe how much a text can be trusted - numbers first, labels second.

    duration is the whole video; span is the processed window (--start/--end).
    Coverage and density are measured against span when a window was requested,
    otherwise against duration, so a 3-minute slice is not called "7% of the
    video" on a 41-minute show.
    """
    detail = detail or {}
    basis = span if span else duration
    norm = unicodedata.normalize("NFKC", text or "")
    chars = len(norm.strip())
    segs = [s for s in (segs or [])
            if isinstance(s.get("s"), (int, float)) and isinstance(s.get("e"), (int, float))]
    aligned = bool(segs)
    durations = [max(0.0, float(s["e"]) - float(s["s"])) for s in segs]
    covered = round(sum(durations), 2) if aligned else None
    coverage = None
    first_s = last_s = None
    if aligned:
        first_s, last_s = round(segs[0]["s"], 2), round(segs[-1]["e"], 2)
        if basis:
            # A 1.001 ratio means the audio extended 0.08 s past the requested
            # end (HLS segment granularity), not that the text covers 100.1%.
            coverage = round(min(1.0, covered / float(basis)), 3)
    density = round(chars / float(basis), 3) if basis else None

    warnings = list(detail.pop("_warnings", []) if isinstance(detail, dict) else [])
    if not aligned:
        warnings.append("没有时间轴：只能作为全文参考，无法定位到秒")
    if not basis:
        warnings.append("视频时长未知，无法校验文本覆盖率")
    if aligned and coverage is not None and coverage < 0.5:
        warnings.append("字幕/文本只覆盖处理范围的 %.0f%%，不能当全文" % (coverage * 100))
    if basis and chars and density is not None and density < MIN_TEXT_DENSITY \
            and basis >= 120:
        warnings.append("文字密度 %.2f 字/秒偏低，可能只是摘要或片段" % density)
    if kind == "user-file":
        warnings.append("用户提供的文件：未与视频自动比对，无法确认是否完整/对应当前视频")
    if kind == "platform-auto":
        warnings.append("平台自动字幕（机器识别）：不是官方文字稿，不能当权威全文")
    if kind == "platform-subtitle":
        warnings.append("平台字幕轨：由平台提供，未经过人工校对证明")

    if kind == "asr":
        confidence = "high"
    elif kind == "platform-auto":
        confidence = "low"
    elif aligned and coverage is not None and coverage >= MIN_TRUST_COVERAGE:
        confidence = "high" if kind in ("platform-subtitle", "local-subtitle") else "medium"
    elif aligned:
        confidence = "medium"
    else:
        confidence = "medium" if kind == "user-file" and chars >= 200 else "low"
    if kind == "user-file" and confidence == "high":
        confidence = "medium"

    return {
        "kind": kind,
        "detail": detail,
        "chars": chars,
        "segments": len(segs),
        "time_aligned": aligned,
        "covered_s": covered,
        "coverage": coverage,
        "first_s": first_s,
        "last_s": last_s,
        "chars_per_second": density,
        "confidence": confidence,
        "reliable_full_text": bool(
            kind != "user-file" and aligned and confidence == "high"
            and coverage is not None and coverage >= MIN_TRUST_COVERAGE),
        "warnings": warnings,
    }


# ----------------------------------------------------------------- summary ---

# Two sentences whose stripped form is at least this similar are treated as one
# quote: a repeated promo line must not fill half of the summary.
DEDUP_RATIO = 0.90
SENT_ANY = re.compile(r"[^\u3002\uff01\uff1f!?\uff1b;\n]+[\u3002\uff01\uff1f!?\uff1b;]?")
KEY_STRIP = re.compile(r"[\W_]+", re.UNICODE)
SOURCE_LABELS = {
    "asr": "ASR 语音转写",
    "platform-subtitle": "平台字幕（未人工校对）",
    "platform-auto": "平台自动字幕（低可信）",
    "local-subtitle": "本地字幕轨",
    "user-file": "用户提供的文字稿（未与视频核对）",
    "official": "官方文字稿",
}
EMPTY_SUMMARY = {"method": "none", "note": "", "sentences": [], "text": "",
                 "chars": 0, "keywords": [], "picked": [],
                 "coverage": None, "source": None}


def split_sentences_with_spans(text):
    """[(char_start, char_end, sentence)] - same sentences as split_sentences.

    The offsets are what make a picked sentence traceable to the original
    timeline; they never rewrite the text itself.
    """
    out = []
    for m in SENT_ANY.finditer(text or ""):
        raw = m.group(0)
        chunk = raw.strip()
        if len(chunk) < 8:
            continue
        lead = len(raw) - len(raw.lstrip())
        out.append((m.start() + lead, m.start() + lead + len(chunk), chunk))
    return out


def split_sentences(text):
    return [chunk for _cs, _ce, chunk in split_sentences_with_spans(text)]


def _tokens(text):
    toks = []
    for run in CJK_RUN.findall(text):
        if len(run) == 1:
            continue
        toks.extend(run[i:i + 2] for i in range(len(run) - 1))
    toks.extend(w.lower() for w in LATIN_WORD.findall(text))
    return [t for t in toks if t not in STOPWORDS]


def _dedupe_sentences(items, ratio=DEDUP_RATIO):
    """Drop exact and near-duplicate sentences, keeping the earliest one."""
    kept, keys, dropped = [], [], 0
    for item in items:
        key = KEY_STRIP.sub("", item[2])
        if not key:
            dropped += 1
            continue
        dup = False
        for other in keys:
            if key == other:
                dup = True
                break
            short = min(len(key), len(other))
            long_ = max(len(key), len(other))
            if short / float(long_) >= 0.6 and \
                    difflib.SequenceMatcher(None, key, other).ratio() >= ratio:
                dup = True
                break
        if dup:
            dropped += 1
        else:
            kept.append(item)
            keys.append(key)
    return kept, dropped


def segment_time_index(text, segs):
    """(spans, shift) or None: map char offsets in text to (start, end) seconds.

    Only accepted when the segment texts concatenate to exactly this text
    (modulo the leading/trailing strip that _pipe_text applies). Otherwise a
    sentence cannot be located on the original timeline and no timestamp is
    claimed for it - a wrong timestamp is worse than a missing one.
    """
    if not segs:
        return None
    parts = []
    for seg in segs:
        if not isinstance(seg, dict):
            return None
        part = seg.get("t")
        parts.append("" if part is None else str(part))
    joined = "".join(parts)
    if not joined:
        return None
    stripped = joined.strip()
    if text == joined:
        shift = 0
    elif text == stripped:
        shift = len(joined) - len(joined.lstrip())
    else:
        return None
    spans, pos = [], 0
    for seg, part in zip(segs, parts):
        s, e = seg.get("s"), seg.get("e")
        if not (qc.is_finite_number(s) and qc.is_finite_number(e)):
            return None
        spans.append((pos, pos + len(part), float(s), float(e)))
        pos += len(part)
    return spans, shift


def _sentence_times(items, index):
    """[(start, end)] aligned with items, None where the span cannot be placed."""
    if not index:
        return [None] * len(items)
    spans, shift = index
    out = []
    for char_start, char_end, _sentence in items:
        a = char_start - shift
        b = max(a + 1, char_end - shift)
        touched = [(s, e) for x, y, s, e in spans if x < b and y > a]
        if touched:
            out.append((min(s for s, _e in touched),
                        max(e for _s, e in touched)))
            continue
        # sentence begins in the gap between two segments: snap forward
        later = [(s, e) for x, _y, s, e in spans if x >= a]
        out.append(later[0] if later else None)
    return out


def _pick_sentences(scored, limit, timed):
    """Top sentences, at most one per time bucket when the timeline is known."""
    ranked = sorted(scored, key=lambda it: (-it["score"], it["i"]))
    known = [it for it in ranked if it["time"]]
    if timed and limit > 1 and len(known) >= 2:
        first = min(it["time"][0] for it in known)
        last = max(it["time"][1] for it in known)
        span = last - first
        if span > 0:
            buckets = min(limit, len(known))
            best = {}
            for it in ranked:
                if not it["time"]:
                    continue
                idx = int((it["time"][0] - first) / span * buckets)
                idx = max(0, min(buckets - 1, idx))
                best.setdefault(idx, it)
            picked = [best[k] for k in sorted(best)]
            if len(picked) < limit:
                chosen = {id(it) for it in picked}
                for it in ranked:
                    if len(picked) >= limit:
                        break
                    if id(it) not in chosen:
                        picked.append(it)
                        chosen.add(id(it))
            return picked
    return ranked[:limit]


def extractive_summary(text, max_chars=SUMMARY_MAX_CHARS,
                       max_sentences=SUMMARY_SENTENCES, segs=None,
                       source=None):
    """Frequency-scored extractive summary. Deterministic, offline, no model.

    This is a quote picker, not a writer: every sentence comes from the source.
    Repeated sentences are dropped before scoring; when the timeline is known
    the picks are spread over the whole video instead of only its opening.
    """
    items = split_sentences_with_spans(text)
    if not items:
        out = dict(EMPTY_SUMMARY)
        out["source"] = source
        return out
    items, dropped = _dedupe_sentences(items)
    if not items:
        out = dict(EMPTY_SUMMARY)
        out["source"] = source
        return out
    times = _sentence_times(items, segment_time_index(text, segs))
    timed = any(t is not None for t in times)
    freq = {}
    for _cs, _ce, sentence in items:
        for tok in _tokens(sentence):
            freq[tok] = freq.get(tok, 0) + 1
    scored = []
    last = len(items) - 1
    for i, (char_start, char_end, sentence) in enumerate(items):
        toks = _tokens(sentence)
        base = sum(freq.get(t, 0) for t in toks) / float(max(len(toks), 1))
        position = 0.30 if i == 0 else (0.12 if i == last else 0.0)
        scored.append({"score": base + position, "i": i,
                       "start": char_start, "end": char_end,
                       "text": sentence, "time": times[i]})
    chosen = sorted(_pick_sentences(scored, max_sentences, timed),
                    key=lambda it: it["i"])
    out, picked, used, truncated = [], [], 0, 0
    for it in chosen:
        if used >= max_chars:
            break
        room = max_chars - used
        sentence = it["text"]
        cut = False
        if len(sentence) > room:
            if room >= 2:
                sentence = sentence[:room - 1] + "…"
                cut = True
            elif out:
                continue
            else:
                sentence = sentence[:room]
                cut = True
        out.append(sentence)
        used += len(sentence)
        if cut:
            truncated += 1
        time = it["time"]
        picked.append({"s": round(time[0], 3) if time else None,
                       "e": round(time[1], 3) if time else None,
                       "text": sentence, "truncated": cut})
    # Bigrams glued together by function characters ("个是", "五五") are
    # frequent but tell a reader nothing; drop them instead of padding the list.
    keywords = [k for k, _ in sorted(freq.items(), key=lambda kv: (-kv[1], kv[0]))
                if len(k) >= 2 and not (set(k) & WEAK_CHARS)][:10]
    known = [t for t in times if t]
    first_s = round(min(s for s, _e in known), 3) if known else None
    last_s = round(max(e for _s, e in known), 3) if known else None
    coverage = {
        "sentences_total": len(items) + dropped,
        "sentences_unique": len(items),
        "duplicates_dropped": dropped,
        "selected": len(out),
        "sentences_with_time": len(known),
        "time_mapped": bool(known),
        "first_s": first_s,
        "last_s": last_s,
        "span_s": round(last_s - first_s, 3) if known else None,
        "truncated": truncated,
    }
    return {"method": "extractive-frequency-score",
            "note": "抽取式摘录：句子原文来自文字稿/官方稿，未使用生成式模型",
            "sentences": out, "text": "".join(out), "chars": used,
            "keywords": keywords, "picked": picked,
            "coverage": coverage, "source": source}


def build_summary(primary_text, official_text, transcript_text, frames_block,
                  primary_segs=None, official_segs=None, primary_kind=None):
    """Three clearly labelled extract summaries: speech, official, combined."""
    speech = (extractive_summary(transcript_text, segs=primary_segs,
                                 source="asr")
              if transcript_text else None)
    official = (extractive_summary(official_text, segs=official_segs,
                                   source="official")
                if official_text and official_text != (transcript_text or primary_text)
                else None)
    basis = extractive_summary(primary_text or "", segs=primary_segs,
                               source=primary_kind or "unknown")
    if not basis.get("text"):
        # Nothing usable in the displayed text (too short): fall back to a
        # labelled source instead of claiming an empty "combined" summary.
        basis = speech or official or basis
    visual = {
        "available": False,
        "reason": "本工具没有视觉/多模态模型：只抽帧供人工查看，不推断画面内容",
        "frames": frames_block.get("count", 0) if frames_block else 0,
        "index": frames_block.get("index") if frames_block else None,
    }
    duplicate_of = None
    if basis.get("text"):
        if speech and basis.get("text") == speech.get("text"):
            duplicate_of = "speech"
        elif official and basis.get("text") == official.get("text"):
            duplicate_of = "official"
    sources = []
    if speech:
        sources.append({"block": "speech", "source": "asr"})
    if official:
        sources.append({"block": "official", "source": "official"})
    if basis.get("text"):
        sources.append({"block": "combined",
                        "source": basis.get("source") or primary_kind or "unknown"})
    combined = {
        "available": bool(basis.get("text")),
        "basis": "text-only（语音/字幕文字，未结合画面语义）",
        "text": basis.get("text", ""),
        "keywords": basis.get("keywords", []),
        "sentences": basis.get("sentences", []),
        "picked": basis.get("picked", []),
        "coverage": basis.get("coverage"),
        "source": basis.get("source") or primary_kind,
        "sources": sources,
        "duplicate_of": duplicate_of,
        "note": "综合摘要只使用文字来源；画面内容未分析，见 visual.unavailable 原因",
    }
    return {"speech": speech, "official": official,
            "visual": visual, "combined": combined}


# ------------------------------------------------------------ text sources ---

def _fetch_text(url, opts, referer=""):
    headers = {"Referer": referer or "", "User-Agent": net.DEFAULT_UA,
               "Accept": "*/*"}
    return net.get_text(url, headers=headers,
                        timeout=opts.get("timeout"),
                        retries=opts.get("retries"))


def local_subtitle(info, out_dir, args, ffmpeg, ffprobe):
    """Read a sidecar or muxed text subtitle track from a local file."""
    path = (info.get("extra") or {}).get("path") or (info.get("playlist") or {}).get("url")
    if not path or not os.path.isfile(path):
        return None, "本地路径不可用"
    opts = {"ffprobe": ffprobe, "ffmpeg": ffmpeg, "timeout": 120.0,
            "no_sidecar": False, "stream": None, "lang": args.subtitle_lang}
    tmp_json = os.path.join(out_dir, "_local_subtitle.json")
    text, track, sidecar, meta, err = es.obtain_text(path, tmp_json, opts)
    if not text:
        return None, err or "本地文件没有文本字幕轨"
    segs = es.parse_cues(text)
    if not segs:
        return None, "抽出字幕但解析出 0 条"
    return {
        "text": _pipe_text(segs),
        "segs": segs,
        "kind": "local-subtitle",
        "detail": {"track": track, "sidecar": sidecar,
                   "container_duration": (meta or {}).get("duration")},
    }, ""


def platform_subtitle(info, args, opts):
    """Fetch a platform subtitle track (official first, auto only if allowed)."""
    subs = info.get("subtitles") or []
    if not subs:
        return None, "该视频没有可用字幕轨（平台未提供）"
    official = [s for s in subs if s.get("kind") == "official"]
    auto = [s for s in subs if s.get("kind") == "auto"]
    if official:
        chosen = pick_subtitle(official, args.subtitle_lang)
        kind = "platform-subtitle"
    elif auto and args.allow_auto_captions:
        chosen = pick_subtitle(auto, args.subtitle_lang)
        kind = "platform-auto"
    elif auto:
        return None, ("只有平台自动字幕（机器识别，不是官方稿）；"
                      "确需使用请加 --allow-auto-captions")
    else:
        return None, "没有可下载的字幕轨"
    if not chosen:
        return None, "没有匹配语言的字幕轨"
    try:
        raw = _fetch_text(chosen["url"], opts, info.get("url") or "")
    except Exception as exc:
        return None, "字幕下载失败：%s" % base.redact(str(exc), 240)
    segs, err = parse_subtitle_text(raw, chosen.get("ext") or "")
    if not segs:
        return None, "字幕下载成功但解析失败：%s" % err
    return {
        "text": _pipe_text(segs),
        "segs": segs,
        "kind": kind,
        "detail": {"lang": chosen.get("lang"), "name": chosen.get("name"),
                   "ext": chosen.get("ext"), "host": net.host_of(chosen["url"])},
    }, ""


def user_official_text(path):
    text, err = read_text_file(path)
    if err:
        return None, err
    segs = es.parse_cues(text or "")
    body = _pipe_text(segs) if segs else (text or "").strip()
    if not body:
        return None, "文件是空的"
    return {"text": body, "segs": segs or [],
            "kind": "user-file",
            "detail": {"path": os.path.abspath(path),
                       "parsed_as": "timed-cues" if segs else "plain-text"}}, ""


# ------------------------------------------------------------------ ASR leg ---

def run_asr(info, args, opts, out_dir, start, end, duration):
    """Transcribe [start,end) with one model load; returns (transcript, md_path)."""
    if not args.model:
        raise DigestError("需要 ASR 但没给 --model（模型目录）")
    chunk = min(max(args.chunk, 10.0), ot.MAX_CHUNK)
    windows = ot.plan_windows(start, end, chunk, duration)
    beam_size, beam_source = tr.resolve_beam_size(args.beam_size, args.device)
    asr_ns = argparse.Namespace(
        model=args.model, device=args.device,
        compute=args.compute or ("float16" if args.device == "cuda" else "int8"),
        cpu_threads=args.cpu_threads, no_fallback=args.no_fallback,
        language=tr.resolve_language(args.language), beam_size=beam_size, no_vad=args.no_vad,
        min_silence=args.min_silence,
        hallucination_silence_threshold=args.hallucination_silence_threshold,
        no_prompt=args.no_prompt, chunk=chunk, keep_audio=False,
        tag=args.tag or "digest", out=os.path.join(out_dir, "transcript.json"),
        vocab=getattr(args, "vocab", None), punct=getattr(args, "punct", "auto"),
        no_simplified=getattr(args, "no_simplified", False),
        beam_size_source=beam_source)
    prompt, asr_ns.vocab_info = tr.build_prompt(asr_ns)
    args.beam_size = beam_size
    audio_dir = tempfile.mkdtemp(prefix="digest_audio_")
    try:
        result = ot.run_windows(info, windows, asr_ns, opts, audio_dir, prompt)
    except ot.JobError as exc:
        raise DigestError("转写任务失败：%s" % base.redact(str(exc), 300))
    except (OSError, RuntimeError) as exc:
        raise DigestError("转写未完成：%s: %s"
                          % (type(exc).__name__, base.redact(str(exc), 300)))
    finally:
        shutil.rmtree(audio_dir, ignore_errors=True)
    if not result["items"]:
        raise DigestError("所有窗口转写失败：%s"
                          % "; ".join(w[2] for w in result["failed"][:3]))
    data = ot.summarize(result["items"], result["covered_total"], result["asr_s"],
                        prompt, asr_ns, info, windows, result, start, end)
    json_path = os.path.join(out_dir, "transcript.json")
    md_path = os.path.join(out_dir, "transcript.md")
    win = data["window"]
    md = ["# %s\n\n- 设备: %s / %s | 取音频: %.2fs | 时间轴: %s-%s | 实时倍率: %s×\n"
          % (data["tag"], data["device"], data["compute"], win["seconds"],
             base.hms(win["start"]), base.hms(win["end"]), data["rtf_x"]),
          "- 来源: %s | %s\n\n"
          % (info.get("platform_label") or info.get("platform"),
             info.get("title") or info.get("url"))]
    norm = data.get("text_norm") or {}
    if norm.get("simplified_chars") or norm.get("punct") == "rule":
        md.append("- 文本: %s\n" % tn.note(norm))
    if (data["params"].get("vocab") or {}).get("terms"):
        md.append("- 术语表: %s（%d 条，已注入提示词；仅作提示，不保证写对）\n"
                  % (data["params"]["vocab"]["file"], data["params"]["vocab"]["terms"]))
    md.append("\n")
    for x in data["segments"]:
        md.append("[%.2f - %.2f] %s\n\n" % (x["s"], x["e"], x["t"]))
    tr.write_pair(json_path, data, md_path, md)
    return data, json_path


# ------------------------------------------------------------------- frames ---

def grab_frames(info, args, opts, out_dir, start, end, ffmpeg):
    """Returns the frames block (never raises for expected failures)."""
    frames_block = {"available": False, "reason": "", "dir": None, "index": None,
                    "count": 0, "mode": None, "rows": [], "duplicates": [],
                    "errors": []}
    if args.no_frames:
        frames_block["reason"] = "--no-frames"
        return frames_block
    if not (info.get("video_streams") or []):
        frames_block["reason"] = "来源没有画面（纯音频），不抽帧"
        return frames_block
    if not ffmpeg:
        frames_block["reason"] = "找不到 ffmpeg，未抽帧"
        return frames_block
    if not end:
        frames_block["reason"] = "时长未知，未抽帧（用 --start/--end 指定范围）"
        return frames_block
    frame_dir = os.path.join(out_dir, "frames")
    os.makedirs(frame_dir, exist_ok=True)
    index_path = os.path.join(frame_dir, fg.INDEX_NAME)
    fg_args = argparse.Namespace(
        width=args.width, max_frames=max(1, min(HARD_MAX_FRAMES, args.max_frames)),
        no_dedup=args.no_dedup, dedup_threshold=args.dedup_threshold,
        reuse=args.reuse, scene_threshold=fg.SCENE_THRESHOLD,
        scene_step=fg.SCENE_STEP, start=start, end=end)
    try:
        requested = None
        if args.at:
            times = [round(t, 3) for t in fg.parse_times(args.at)]
            times = [t for t in times if start <= t < end]
            mode = "at"
        elif args.scene:
            mode = "scene"
            times = None
        elif args.interval:
            times = fg.plan_interval(start, end, args.interval)
            mode = "interval"
        else:
            times = fg.plan_count(start, end, args.frames or DEFAULT_FRAMES)
            mode = "count"
        requested = len(times) if times is not None else None
        if times is None:
            rows, dups, errs = fg.grab_scene(info, frame_dir, opts, fg_args, ffmpeg)
        else:
            rows, dups, errs = fg.grab_times(info, times, frame_dir, opts, fg_args,
                                             ffmpeg, index_path)
    except (fg.FrameError, ms.StreamError) as exc:
        frames_block["reason"] = base.redact(str(exc), 240)
        return frames_block
    except Exception as exc:
        frames_block["reason"] = "抽帧失败：%s" % base.redact(str(exc), 240)
        return frames_block
    # The on-disk index keeps absolute paths (frame_grab --reuse resolves them
    # from any cwd); the digest only shows basenames next to frames/.
    index_data = {"target": args.target, "platform": info.get("platform"),
                  "title": info.get("title"), "duration": info.get("duration"),
                  "mode": mode, "out_dir": frame_dir,
                  "params": {"width": args.width, "start": start, "end": end},
                  "frames": rows, "duplicates": dups, "errors": errs,
                  "chars": len(rows)}
    try:
        fg.write_index(index_path, index_data)
    except OSError as exc:
        frames_block["errors"].append("索引写入失败：%s" % exc)
    shown = []
    for row in rows:
        item = dict(row)
        item["file"] = os.path.basename(row.get("file") or "")
        shown.append(item)
    frames_block.update({
        "available": bool(rows), "dir": frame_dir, "index": index_path,
        "count": len(rows), "mode": mode, "rows": shown,
        "requested": requested, "dropped": len(dups),
        "duplicates": dups, "errors": list(errs),
    })
    return frames_block


def qc_of_text(duration, segs, text):
    """Run the shared QC on timed subtitle text (engine=subtitle-track)."""
    if not segs or not duration:
        return None
    tmpdir = tempfile.mkdtemp(prefix="digest_qc_")
    path = os.path.join(tmpdir, "text.json")
    try:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"duration": duration, "engine": "subtitle-track",
                       "timestamps": True, "segments": segs,
                       "text": text}, fh, ensure_ascii=False)
        row = qc.check(path, qc.DEFAULT_GAP, qc.DEFAULT_TAIL)
        return {k: row.get(k) for k in ("status", "errors", "red", "warn",
                                        "max_gap_s", "tail_gap_s")}
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def judge_task(data, mode):
    """Verdict for one digest: writing digest.md does not mean it is complete."""
    text = (data.get("text") or "").strip()
    segs = data.get("segments") or []
    frames = data.get("frames") or {}
    if mode == "frames":
        if frames.get("count"):
            return tasks.normalize("completed")
        return tasks.normalize("failed", ["--mode frames produced no frames"])
    if not text or not segs:
        if frames.get("count"):
            return tasks.normalize(
                "partial", ["only frames: this video has no usable text transcript"])
        return tasks.normalize("failed", ["no text and no frames: digest is empty"])

    status, reasons = "completed", []
    src = data.get("text_source") or {}
    if not src.get("reliable_full_text"):
        coverage = src.get("coverage")
        if coverage is not None and coverage < FULL_TEXT_COVERAGE:
            why = ("text covers %.0f%% of the processed range; it is not a full script"
                   % (coverage * 100.0))
        elif not src.get("time_aligned"):
            why = "text has no timeline: it cannot be located to the second"
        else:
            why = ("text source %r is not a verified full text"
                   % (src.get("kind"),))
        status, reasons = tasks.combine(status, reasons, "partial", [why])

    verdicts = data.get("qc") or {}
    for label, verdict in (("ASR", verdicts.get("asr")),
                           ("text", verdicts.get("text"))):
        if not isinstance(verdict, dict):
            continue
        if verdict.get("status") == "ERROR":
            status, reasons = tasks.combine(
                status, reasons, "failed", ["%s QC reported ERROR" % label])
        elif verdict.get("status") == "REVIEW":
            status, reasons = tasks.combine(
                status, reasons, "needs_review", ["%s QC needs review" % label])
    return tasks.normalize(status, reasons)


# --------------------------------------------------------------- assemble ---

def build_digest(args, info, duration, start, end, primary, official,
                 transcript, transcript_path, asr_qc, frames_block, warnings):
    primary = primary or {"text": "", "segs": [], "kind": "none", "detail": {}}
    span = (end - start) if end else None
    assess_source = primary.get("assess") or assess_text(
        primary.get("text", ""), primary.get("segs"), duration,
        primary.get("kind", "none"), primary.get("detail") or {}, span=span)
    range_s = round(end - start, 2) if end else None
    data = {
        "schema_version": SCHEMA_VERSION,
        "tag": args.tag or os.path.basename(os.path.abspath(args.out_dir)),
        "created": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "target": args.target,
        "mode": args.mode,
        "source": ot.embed_source(info),
        "duration": round(duration, 2) if duration else None,
        "range": {"start": round(start, 3), "end": round(end, 3) if end else None,
                  "seconds": range_s, "timeline": "original"},
        "text": primary.get("text", ""),
        "segments": primary.get("segs") or [],
        "timestamps": bool(primary.get("segs")),
        "text_source": assess_source,
        "official_text": official,
        "transcript": transcript,
        "transcript_path": transcript_path,
        "frames": frames_block,
        "summary": build_summary(primary.get("text", ""),
                                 (official or {}).get("text", ""),
                                 (transcript or {}).get("text", ""),
                                 frames_block,
                                 primary_segs=primary.get("segs"),
                                 official_segs=(official or {}).get("segments"),
                                 primary_kind=primary.get("kind")),
        "params": {
            "mode": args.mode, "start": start, "end": end,
            "language": args.language, "model": os.path.basename(
                (args.model or "").rstrip("/\\")) or None,
            "device": args.device, "compute": args.compute, "chunk": args.chunk,
            "frames": {"count": args.frames or DEFAULT_FRAMES,
                       "width": args.width, "dedup": not args.no_dedup,
                       "scene": bool(args.scene), "interval": args.interval,
                       "at": args.at},
            "summary": {"method": "extractive", "max_chars": args.summary_chars,
                        "sentences": args.summary_sentences},
        },
        "qc": {"asr": asr_qc,
               # Subtitle/official text describes the whole video, not just the
               # --start/--end slice, so QC it against the full duration.
               "text": qc_of_text(duration, primary.get("segs"),
                                  primary.get("text", ""))
               if primary.get("kind") != "asr" else None},
        "warnings": warnings,
        "error": None,
    }
    return data


def _append_summary_body(lines, block):
    """One summary block: provenance, quotes with original times, coverage."""
    label = SOURCE_LABELS.get(block.get("source") or "",
                               block.get("source") or "")
    if label:
        lines.append("- 来源: %s\n" % label)
    picks = block.get("picked") or [
        {"s": None, "e": None, "text": s}
        for s in block.get("sentences") or []]
    for p in picks:
        if p.get("s") is not None and p.get("e") is not None:
            lines.append("- [%.2f - %.2f] %s\n" % (p["s"], p["e"], p["text"]))
        else:
            lines.append("- %s\n" % p.get("text", ""))
    cov = block.get("coverage") or {}
    if cov.get("span_s") is not None:
        lines.append("\n- 时间覆盖: %.2fs - %.2fs（选中 %d / %d 句，去重 %d 句）\n"
                     % (cov["first_s"], cov["last_s"], cov.get("selected") or 0,
                        cov.get("sentences_total") or 0,
                        cov.get("duplicates_dropped") or 0))
    elif picks:
        lines.append("\n- 时间覆盖: 无法映射到原时间轴（该文字稿缺少可用段级时间）\n")
    if cov.get("truncated"):
        lines.append("- 有 %d 句超出字数预算，已截断并以 … 标注\n"
                     % cov["truncated"])
    if block.get("keywords"):
        lines.append("- 关键词: %s\n" % "、".join(block["keywords"]))
    lines.append("\n")


def build_md(data):
    src = data["source"]
    rng = data["range"]
    lines = ["# %s\n\n" % data["tag"],
             "- 来源: %s | %s\n" % (src.get("platform_label") or src.get("platform"),
                                     src.get("title") or src.get("url") or ""),
             "- 链接: %s\n" % (src.get("url") or "-"),
             "- 时长: %s | 处理范围: %s-%s\n"
             % (base.hms(data["duration"]) if data.get("duration") else "未知",
                base.hms(rng.get("start") or 0), base.hms(rng.get("end") or 0)),
             "- 文字稿来源: %s | 可信度: %s | %s\n"
             % (data["text_source"].get("kind"),
                data["text_source"].get("confidence"),
                ("有原始时间轴" if data["text_source"].get("time_aligned")
                 else "无时间轴"))]
    if data.get("task_status", "completed") != "completed":
        lines.append("- 任务状态: %s（%s）\n"
                     % (data["task_status"],
                        "；".join(data.get("task_reasons") or [])))
    lines.append("\n")
    if data["text_source"].get("warnings"):
        lines.append("## 文字稿校验\n\n")
        for w in data["text_source"]["warnings"]:
            lines.append("- %s\n" % w)
        lines.append("\n")
    summary = data["summary"]
    for key, title in (("speech", "语音摘要（抽取式）"),
                       ("official", "官方稿摘要（抽取式）")):
        block = summary.get(key)
        if not block or not block.get("text"):
            continue
        lines.append("## %s\n\n" % title)
        _append_summary_body(lines, block)
    comb = summary.get("combined") or {}
    if comb.get("text") and not comb.get("duplicate_of"):
        lines.append("## 综合摘要（仅文字，不含画面语义）\n\n")
        _append_summary_body(lines, comb)
    elif comb.get("duplicate_of"):
        other = {"speech": "语音摘要", "official": "官方稿摘要"}
        lines.append("## 综合摘要\n\n- 与%s同源且选句相同，不重复列出；"
                     "画面内容未分析\n\n"
                     % other.get(comb["duplicate_of"], "上述摘要"))
    lines.append("## 画面\n\n")
    vis = summary.get("visual") or {}
    if vis.get("frames"):
        lines.append("- 抽帧 %d 张，索引: %s\n"
                     % (vis.get("frames"), os.path.basename(vis.get("index") or "")))
        lines.append("- 画面摘要不可用：%s\n\n" % vis.get("reason"))
    else:
        lines.append("- 未抽帧（%s）\n\n"
                     % ((data.get("frames") or {}).get("reason") or "无画面"))
    text = data.get("text") or ""
    if text:
        lines.append("## 文字稿（时间轴为原始绝对时间）\n\n")
        if data.get("segments"):
            for s in data["segments"]:
                lines.append("[%.2f - %.2f] %s\n\n" % (s["s"], s["e"], s["t"]))
        else:
            lines.append(text + "\n\n")
    q = data.get("qc") or {}
    if q.get("asr") or q.get("text"):
        lines.append("## 质检\n\n")
        for name in ("asr", "text"):
            row = q.get(name)
            if not row:
                continue
            lines.append("- %s: %s%s\n" % (
                name, row.get("status"),
                (" | " + "; ".join((row.get("errors") or []) + (row.get("red") or [])))
                if (row.get("errors") or row.get("red")) else ""))
        lines.append("\n")
    if data.get("warnings"):
        lines.append("## 警告\n\n")
        for w in data["warnings"]:
            lines.append("- %s\n" % w)
        lines.append("\n")
    return lines


# -------------------------------------------------------------------- main ---

def build_parser():
    p = argparse.ArgumentParser(
        description="把一个视频（链接或本地文件）整理成可追溯的文稿 + 摘要 + 抽帧。")
    p.add_argument("target", help="视频链接、HLS 直链或本地音视频文件")
    p.add_argument("--out-dir", default="digest", help="输出目录（默认 digest）")
    p.add_argument("--mode", choices=["auto", "transcript", "frames", "official"],
                   default="auto",
                   help="auto=字幕/官方稿优先、缺了才 ASR；transcript=强制转写；"
                        "frames=只抽帧；official=只认官方文字稿")
    p.add_argument("--text-source", choices=["auto", "asr", "subtitle", "file"],
                   default=None, help="文字来源（优先级覆盖 --mode）")
    p.add_argument("--official-text", default=None,
                   help="官方文字稿文件（.txt/.md/.srt/.vtt）；用于校对/摘要参考")
    p.add_argument("--subtitle-lang", default="zh", help="字幕语言偏好，默认 zh")
    p.add_argument("--allow-auto-captions", action="store_true",
                   help="允许使用平台自动字幕（机器识别，低可信，不会因此跳过 ASR）")
    p.add_argument("--force-asr", action="store_true", help="即使有可靠字幕也强制 ASR")
    p.add_argument("--no-asr", action="store_true", help="完全不跑 ASR")
    p.add_argument("--start", type=float, default=0.0, help="处理起点秒，默认 0")
    p.add_argument("--end", type=float, default=None, help="处理终点秒，默认到片尾")
    p.add_argument("--chunk", type=float, default=ot.DEFAULT_CHUNK,
                   help="ASR 分段长度秒，默认 %.0f" % ot.DEFAULT_CHUNK)
    p.add_argument("--model", default=None, help="CTranslate2 模型目录（ASR 时必需）")
    p.add_argument("--device", choices=["cuda", "cpu"], default="cuda")
    p.add_argument("--compute", default=None, help="默认 cuda=float16 / cpu=int8")
    p.add_argument("--language", default="auto",
                   help="zh / en / ... ; auto = 自动检测（默认）。填错语言会把别的语言读成幻觉")
    p.add_argument("--beam-size", type=int, default=None,
                   help="默认 cuda=5 / cpu=1")
    p.add_argument("--min-silence", type=int, default=300)
    p.add_argument("--no-vad", action="store_true")
    p.add_argument("--no-prompt", action="store_true", help="仅用于消融实验")
    p.add_argument("--vocab", default=None,
                   help="术语表 UTF-8 文本（每行一个），注入 ASR 提示词；只是提示，不保证写对")
    p.add_argument("--punct", choices=["auto", "rule", "off"], default="auto",
                   help="中文规则标点：auto = 仅当 ASR 输出几乎没有标点时补句末/逗号（摘要分句依赖它）")
    p.add_argument("--no-simplified", action="store_true", help="保留 ASR 输出的繁体字")
    p.add_argument("--hallucination-silence-threshold", type=float, default=None)
    p.add_argument("--cpu-threads", type=int, default=8)
    p.add_argument("--no-fallback", action="store_true")
    p.add_argument("--frames", type=int, default=DEFAULT_FRAMES,
                   help="等距抽帧数量，默认 %d" % DEFAULT_FRAMES)
    p.add_argument("--no-frames", action="store_true", help="不抽帧")
    p.add_argument("--at", action="append", metavar="T", help="指定时间点抽帧，如 65,120")
    p.add_argument("--interval", type=float, metavar="SEC", help="每隔 N 秒抽一帧")
    p.add_argument("--scene", action="store_true", help="按场景变化抽帧")
    p.add_argument("--width", type=int, default=960, help="抽帧宽度，默认 960")
    p.add_argument("--max-frames", type=int, default=fg.DEFAULT_MAX_FRAMES,
                   help="抽帧上限，默认 %d（硬上限 %d）"
                        % (fg.DEFAULT_MAX_FRAMES, fg.HARD_MAX_FRAMES))
    p.add_argument("--no-dedup", action="store_true", help="关闭近似画面去重")
    p.add_argument("--dedup-threshold", type=float, default=fg.DEDUP_THRESHOLD)
    p.add_argument("--reuse", action="store_true", help="复用已抽过的帧")
    p.add_argument("--summary-chars", type=int, default=SUMMARY_MAX_CHARS)
    p.add_argument("--summary-sentences", type=int, default=SUMMARY_SENTENCES)
    p.add_argument("--no-qc", action="store_true", help="不跑 qc_check")
    p.add_argument("--tag", default="")
    p.add_argument("--cookies", default=None, help="cookie 文件路径（不打印内容）")
    p.add_argument("--cookies-from-browser", default=None, metavar="BROWSER")
    p.add_argument("--timeout", type=float, default=None)
    p.add_argument("--retries", type=int, default=None)
    p.add_argument("--prefer-height", type=int, default=None)
    p.add_argument("--max-height", type=int, default=None)
    p.add_argument("--defn", default=None, help="央视频清晰度：hd / shd / fhd")
    p.add_argument("--workers", type=int, default=None)
    p.add_argument("--proxy", default=None,
                   help="ffmpeg 用的 HTTP 代理；默认取 HTTPS_PROXY/HTTP_PROXY/ALL_PROXY")
    p.add_argument("--no-proxy", action="store_true",
                   help="即使环境变量里有代理也不传给 ffmpeg")
    p.add_argument("--ffmpeg", default=None)
    p.add_argument("--json", action="store_true", help="把 digest JSON 打印到 stdout")
    return p


def source_opts(args):
    return registry.merge_opts({
        "cookies": args.cookies,
        "cookies_from_browser": args.cookies_from_browser,
        "timeout": args.timeout, "retries": args.retries,
        "prefer_height": args.prefer_height, "max_height": args.max_height,
        "defn": args.defn, "ffmpeg": args.ffmpeg,
        "proxy": "" if getattr(args, "no_proxy", False) else getattr(args, "proxy", None),
    })


def resolve_text_source(args, mode):
    """--mode / --text-source -> one of auto|asr|subtitle|file."""
    if args.text_source:
        return args.text_source
    return {"official": "file", "transcript": "asr"}.get(mode, "auto")


def main(argv=None):
    args = build_parser().parse_args(argv)
    args.max_frames = max(1, min(HARD_MAX_FRAMES, args.max_frames))
    args.summary_chars = max(100, args.summary_chars)
    args.summary_sentences = max(1, args.summary_sentences)
    text_source = resolve_text_source(args, args.mode)
    if args.mode == "frames":
        text_source = "frames"   # 只抽帧：不要字幕、不要 ASR
    warnings = []

    opts = source_opts(args)
    ffmpeg = tools.find_ffmpeg(args.ffmpeg)
    ffprobe = tools.find_ffprobe(args.ffmpeg)
    info = ms.probe(args.target, opts)
    if not base.is_usable(info):
        print("来源不可用：%s" % base.summary_line(info), file=sys.stderr)
        print("提示：%s" % base.redact(info.get("error") or "", 300), file=sys.stderr)
        print("（解析失败 ≠ 视频不存在：需要登录 Cookie 时会明确说 needs-cookie）",
              file=sys.stderr)
        return 2
    info = base.normalize(info)
    duration = info.get("duration")
    out_dir = os.path.abspath(args.out_dir)
    os.makedirs(out_dir, exist_ok=True)
    start = float(args.start or 0.0)
    end = float(args.end) if args.end is not None else (
        float(duration) if duration else None)
    if end is not None and end <= start:
        print("--end 必须大于 --start", file=sys.stderr)
        return 2
    span = (float(end) - start) if end is not None else (
        float(duration) if duration else None)
    if not args.json:
        print("来源：%s | %s" % (info.get("platform_label") or info.get("platform"),
                                 info.get("title") or info.get("url")))
        print("时长：%s | 范围：%s-%s | 模式：%s | 文字来源策略：%s"
              % (base.hms(duration) if duration else "未知", base.hms(start),
                 base.hms(end) if end else "?", args.mode, text_source))

    # 1. official reference file (optional, never auto-fetched from the web)
    official = None
    if args.official_text and text_source != "frames":
        got, err = user_official_text(args.official_text)
        if got:
            got["assess"] = assess_text(got["text"], got["segs"], duration,
                                        "user-file", got["detail"])
            official = {"source": got["assess"], "text": got["text"],
                        "segments": got["segs"],
                        "path": os.path.abspath(args.official_text)}
            warnings.extend(got["assess"]["warnings"])
        else:
            warnings.append("官方文字稿不可用：%s" % err)

    # 2. platform/local subtitle, then decide whether ASR is needed
    subtitle = None
    sub_error = ""
    if text_source in ("auto", "subtitle"):
        if info.get("platform") == "local":
            subtitle, sub_error = local_subtitle(info, out_dir, args, ffmpeg, ffprobe)
        else:
            subtitle, sub_error = platform_subtitle(info, args, opts)
        if subtitle:
            subtitle["assess"] = assess_text(subtitle["text"], subtitle["segs"],
                                             duration, subtitle["kind"],
                                             subtitle["detail"], span=span)
            warnings.extend(subtitle["assess"]["warnings"])
        elif sub_error:
            warnings.append("字幕源不可用：%s" % sub_error)
            if not args.json:
                print("字幕：%s" % sub_error)

    primary = None
    transcript = None
    transcript_path = None
    asr_qc = None
    need_asr = False
    if text_source == "frames":
        need_asr = False       # 画面-only digest，primary 留空
    elif text_source == "asr":
        need_asr = True
    elif text_source == "file":
        if not official:
            print("--text-source file 需要可用的 --official-text", file=sys.stderr)
            return 2
        primary = {"text": official["text"], "segs": official["segments"],
                   "kind": "user-file", "detail": {},
                   "assess": official["source"]}
    elif text_source == "subtitle":
        if not subtitle:
            print("没有可用字幕轨：%s" % (sub_error or "平台未提供"), file=sys.stderr)
            return 2
        primary = subtitle
    else:  # auto
        if subtitle and subtitle["assess"]["reliable_full_text"] and not args.force_asr:
            primary = subtitle
            warnings.append("已有可靠字幕全文（覆盖率 %.0f%%），未重复 ASR；"
                            "要强制转写加 --force-asr"
                            % ((subtitle["assess"]["coverage"] or 0) * 100))
        elif args.no_asr:
            primary = subtitle or (
                {"text": official["text"], "segs": official["segments"],
                 "kind": "user-file", "detail": {}, "assess": official["source"]}
                if official else None)
        else:
            need_asr = True

    if need_asr and args.no_asr:
        print("--no-asr 与需要的转写冲突", file=sys.stderr)
        return 2
    if need_asr:
        if not args.model:
            print("需要 ASR，请给 --model（CTranslate2 模型目录）", file=sys.stderr)
            return 2
        if end is None:
            print("时长未知，无法确定转写终点：请用 --end 指定", file=sys.stderr)
            return 2
        print("开始按需转写 %s-%s …" % (base.hms(start), base.hms(end)))
        try:
            data, path = run_asr(info, args, opts, out_dir, start, end, duration)
        except DigestError as exc:
            print("转写失败：%s" % exc, file=sys.stderr)
            return 4
        transcript, transcript_path = data, path
        primary = {"text": data.get("text", ""), "segs": data.get("segments") or [],
                   "kind": "asr", "detail": {"transcript": path}}
        primary["assess"] = assess_text(primary["text"], primary["segs"], duration,
                                        "asr", {}, span=span)
        if not args.no_qc:
            asr_qc = qc.check(path, qc.DEFAULT_GAP, qc.DEFAULT_TAIL)
            asr_qc = {k: asr_qc.get(k) for k in
                      ("status", "errors", "red", "warn", "max_gap_s", "tail_gap_s")}
        if not args.json:
            print("转写：%d 段 / %d 字 → %s"
                  % (len(primary["segs"]), len(primary["text"]), path))

    # 3. frames (independent of text success)
    frames_block = grab_frames(info, args, opts, out_dir, start, end, ffmpeg)
    warnings.extend("抽帧：%s" % e for e in frames_block.get("errors") or [])

    if not primary and not frames_block.get("count"):
        print("没有文字稿也没有抽到画面：无法产出 digest", file=sys.stderr)
        return 3
    if not primary:
        warnings.append("没有文字来源（未转写/无字幕），只有画面帧")
    if args.mode == "frames":
        warnings.append("--mode frames：只抽帧，不做文字稿")

    data = build_digest(args, info, duration or 0.0, start,
                        end if end is not None else (duration or 0.0),
                        primary, official, transcript, transcript_path, asr_qc,
                        frames_block, warnings)
    data.update(judge_task(data, args.mode))
    digest_json = os.path.join(out_dir, "digest.json")
    digest_md = os.path.join(out_dir, "digest.md")
    tr.write_pair(digest_json, data, digest_md, build_md(data))

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        us = data["text_source"]
        print("完成：%s | 文字来源 %s（%s）| %d 段 | 抽帧 %d 张%s"
              % (data["tag"], us.get("kind"), us.get("confidence"),
                 len(data.get("segments") or []), frames_block.get("count", 0),
                 ("（请求 %s，去重 %d）" % (frames_block.get("requested"),
                                        frames_block.get("dropped") or 0)
                  if frames_block.get("requested") is not None else "")))
        if data["task_status"] != "completed":
            print("任务状态：%s（%s）"
                  % (data["task_status"], "；".join(data["task_reasons"])))
        if data.get("summary", {}).get("combined", {}).get("text"):
            print("摘要：%s" % data["summary"]["combined"]["text"][:160])
        print("   json: %s" % digest_json)
        print("   md  : %s" % digest_md)
        if transcript_path:
            print("   转写: %s" % transcript_path)
        if asr_qc and asr_qc.get("status") != "OK":
            print("   QC  : %s | %s" % (asr_qc.get("status"),
                                        "; ".join((asr_qc.get("errors") or [])
                                                  + (asr_qc.get("red") or []))[:300]))
        for w in warnings[:8]:
            print("   ! %s" % w, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

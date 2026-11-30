# -*- coding: utf-8 -*-
"""HLS (m3u8) playlist parsing, stream selection and windowed segment access.

Why parse HLS at all when ffmpeg exists: the whole point of the online path is to
NOT download a 40-minute video to transcribe two minutes of it. That needs a
playlist index - (start, duration, url) per segment - which ffmpeg does not
expose. Decoding/encoding is still delegated to ffmpeg; this module only reads
text playlists, slices them by time, and handles the encryption metadata.

Covered on purpose (each was a real gap in video-digest's frames.py):
  * master playlists and multi-variant selection,
  * EXT-X-MEDIA audio renditions (separate audio track),
  * relative and absolute segment URIs,
  * EXT-X-BYTERANGE (single-range form),
  * EXT-X-MAP init segments (fMP4),
  * EXT-X-KEY AES-128, with the media-sequence IV fallback,
  * EXT-X-DISCONTINUITY flags,
  * missing EXT-X-ENDLIST (live / event playlists) - reported, not fatal.

Not covered, and deliberately so: DASH (hand it to ffmpeg/yt-dlp), SAMPLE-AES
and DRM key systems (out of scope by policy, not by laziness).
"""
import re

from . import crypto

BYTERANGE_RE = re.compile(r"^\s*(\d+)(?:@(\d+))?\s*$")
RESOLUTION_RE = re.compile(r"^(\d+)\s*x\s*(\d+)$", re.I)


class PlaylistError(ValueError):
    """Text is not an m3u8 playlist."""


def parse_attributes(text):
    """'BANDWIDTH=1,CODECS="a,b"' -> {'BANDWIDTH': '1', 'CODECS': 'a,b'}.

    Commas inside quoted values are real (CODECS lists them), so this cannot be
    a text.split(",").
    """
    out = {}
    i, n = 0, len(text or "")
    while i < n:
        while i < n and text[i] in " \t,":
            i += 1
        j = i
        while j < n and text[j] != "=":
            j += 1
        if j >= n:
            break
        key = text[i:j].strip().upper()
        k = j + 1
        if k < n and text[k] == '"':
            k += 1
            end = k
            while end < n and text[end] != '"':
                end += 1
            value = text[k:end]
            i = end + 1
            while i < n and text[i] != ",":
                i += 1
            i += 1
        else:
            end = k
            while end < n and text[end] != ",":
                end += 1
            value = text[k:end].strip()
            i = end
        if key:
            out[key] = value
    return out


def parse_byterange(text):
    """'1234@0' or '1234' -> (length, offset). offset may be None (= continue)."""
    if not text:
        return None
    m = BYTERANGE_RE.match(str(text))
    if not m:
        return None
    return int(m.group(1)), (int(m.group(2)) if m.group(2) is not None else None)


def parse_hex_iv(text):
    """'0x0102..' -> 16 bytes. Left-padded, because real playlists do pad short."""
    s = (text or "").strip()
    if s.lower().startswith("0x"):
        s = s[2:]
    if not s or len(s) > 32:
        return None
    try:
        return bytes.fromhex(s.rjust(32, "0"))
    except ValueError:
        return None


def resolution_of(value):
    m = RESOLUTION_RE.match((value or "").strip())
    return (int(m.group(1)), int(m.group(2))) if m else (None, None)


def _int(value, default=None):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _float(value, default=None):
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return default


def parse_m3u8(text, base_url=""):
    """Parse a text playlist into one dict. Pure function, no network access.

    Segments always carry "start" (seconds from playlist zero) and "seq"; both
    are derived here once so every consumer agrees on the timeline.
    """
    if not isinstance(text, str):
        raise PlaylistError("playlist must be text")
    body = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [l.strip() for l in body.split("\n")]
    if not any(l.startswith("#EXTM3U") for l in lines[:5]):
        raise PlaylistError("missing #EXTM3U header")

    out = {
        "version": None, "type": None, "target_duration": None,
        "media_sequence": 0, "playlist_type": None, "endlist": False,
        "variants": [], "renditions": [], "segments": [],
        "encrypted": False, "has_map": False, "warnings": [],
    }
    pending_variant = None
    seg_dur = None
    seg_range = None
    seg_discontinuity = False
    cur_key = None            # None means unencrypted
    cur_map = None
    total = 0.0

    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXT-X-STREAM-INF:"):
            pending_variant = parse_attributes(line.split(":", 1)[1])
            continue
        if line.startswith("#EXT-X-MEDIA:"):
            a = parse_attributes(line.split(":", 1)[1])
            uri = a.get("URI")
            out["renditions"].append({
                "type": (a.get("TYPE") or "").upper(),
                "group_id": a.get("GROUP-ID"),
                "name": a.get("NAME"),
                "language": a.get("LANGUAGE"),
                "default": (a.get("DEFAULT") or "").upper() == "YES",
                "url": _absolute(uri, base_url) if uri else None,
            })
            continue
        if line.startswith("#EXT-X-KEY:"):
            a = parse_attributes(line.split(":", 1)[1])
            method = (a.get("METHOD") or "NONE").upper()
            if method == "NONE":
                cur_key = None
            else:
                uri = a.get("URI")
                cur_key = {"method": method,
                           "uri": _absolute(uri, base_url) if uri else None,
                           "iv": a.get("IV"),
                           "keyformat": a.get("KEYFORMAT")}
                if method not in ("AES-128",):
                    out["warnings"].append(
                        "unsupported key method %s (DRM is out of scope)" % method)
            continue
        if line.startswith("#EXT-X-MAP:"):
            a = parse_attributes(line.split(":", 1)[1])
            uri = a.get("URI")
            out["has_map"] = True
            cur_map = {"url": _absolute(uri, base_url) if uri else None,
                       "range": parse_byterange(a.get("BYTERANGE"))}
            continue
        if line.startswith("#EXT-X-BYTERANGE:"):
            seg_range = parse_byterange(line.split(":", 1)[1])
            continue
        if line.startswith("#EXTINF:"):
            seg_dur = _float(line.split(":", 1)[1].split(",")[0], 0.0)
            continue
        if line.startswith("#EXT-X-DISCONTINUITY"):
            seg_discontinuity = True
            continue
        if line.startswith("#EXT-X-ENDLIST"):
            out["endlist"] = True
            continue
        if line.startswith("#EXT-X-TARGETDURATION:"):
            out["target_duration"] = _float(line.split(":", 1)[1])
            continue
        if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            out["media_sequence"] = _int(line.split(":", 1)[1], 0) or 0
            continue
        if line.startswith("#EXT-X-VERSION:"):
            out["version"] = _int(line.split(":", 1)[1])
            continue
        if line.startswith("#EXT-X-PLAYLIST-TYPE:"):
            out["playlist_type"] = (line.split(":", 1)[1] or "").strip().upper()
            continue
        if line.startswith("#"):
            continue                     # EXT-X-PROGRAM-DATE-TIME, I-FRAMES, ...
        if pending_variant is not None:
            w, h = resolution_of(pending_variant.get("RESOLUTION"))
            out["variants"].append({
                "url": _absolute(line, base_url),
                "bandwidth": _int(pending_variant.get("BANDWIDTH")),
                "average_bandwidth": _int(pending_variant.get("AVERAGE-BANDWIDTH")),
                "width": w, "height": h,
                "codecs": pending_variant.get("CODECS"),
                "frame_rate": _float(pending_variant.get("FRAME-RATE")),
                "audio_group": pending_variant.get("AUDIO"),
                "video_range": pending_variant.get("VIDEO-RANGE"),
            })
            pending_variant = None
            continue
        dur = seg_dur if seg_dur is not None else 0.0
        seg = {
            "url": _absolute(line, base_url),
            "dur": dur,
            "seq": out["media_sequence"] + len(out["segments"]),
            "start": round(total, 6),
            "end": round(total + dur, 6),
            "range": seg_range,
            "map": cur_map,
            "key": dict(cur_key) if cur_key else None,
            "discontinuity": seg_discontinuity,
        }
        total += dur
        out["segments"].append(seg)
        seg_dur, seg_range, seg_discontinuity = None, None, False

    if pending_variant is not None:
        out["warnings"].append("master playlist ended with a STREAM-INF without URI")
    if out["variants"]:
        out["type"] = "master"
    elif out["segments"] or out["target_duration"] is not None:
        out["type"] = "media"
    else:
        out["type"] = "master" if "#EXT-X-STREAM-INF" in body else "media"
        out["warnings"].append("playlist has neither variants nor segments")
    out["duration"] = round(total, 3)
    out["encrypted"] = any(s.get("key") for s in out["segments"])
    if out["encrypted"] and not out["segments"]:
        out["encrypted"] = True
    out["has_audio_renditions"] = any(r["type"] == "AUDIO" for r in out["renditions"])
    return out


def _absolute(uri, base_url):
    if not uri:
        return None
    if re.match(r"^https?://", uri, re.I):
        return uri
    import posixpath
    import urllib.parse
    if base_url:
        if uri.startswith("//"):
            scheme = urllib.parse.urlsplit(base_url).scheme or "https"
            return scheme + ":" + uri
        return urllib.parse.urljoin(base_url, uri)
    return posixpath.normpath(uri)


def is_master(parsed):
    return parsed.get("type") == "master" or bool(parsed.get("variants"))


def variant_label(variant):
    if not variant:
        return "-"
    bits = []
    if variant.get("width") and variant.get("height"):
        bits.append("%dx%d" % (variant["width"], variant["height"]))
    if variant.get("bandwidth"):
        bits.append("%dkbps" % int(round(variant["bandwidth"] / 1000.0)))
    if variant.get("codecs"):
        bits.append(str(variant["codecs"]))
    return " ".join(bits) or str(variant.get("url"))[:60]


def select_variant(parsed, prefer_height=None, max_height=None):
    """Choose a variant. None when the playlist has no variants (media playlist).

    "prefer" means closest to the requested height but never above max_height;
    without a request the top quality wins, because audio for ASR does not care
    and a frame grab does.
    """
    variants = [v for v in (parsed.get("variants") or []) if v.get("url")]
    if not variants:
        return None

    def height(v):
        return v.get("height") or 0

    pool = variants
    if max_height:
        capped = [v for v in variants if height(v) and height(v) <= max_height]
        pool = capped or [min(variants, key=height)]
    if prefer_height:
        return min(pool, key=lambda v: (abs(height(v) - prefer_height),
                                        -int(v.get("bandwidth") or 0)))
    return max(pool, key=lambda v: (height(v), int(v.get("bandwidth") or 0)))


def audio_rendition_for(parsed, variant, prefer_language="zh"):
    """Pick the EXT-X-MEDIA audio rendition belonging to this variant's group."""
    group = (variant or {}).get("audio_group")
    cands = [r for r in (parsed.get("renditions") or [])
             if r.get("type") == "AUDIO" and r.get("url")
             and (group is None or r.get("group_id") == group)]
    if not cands:
        return None
    for r in cands:
        if prefer_language and (r.get("language") or "").lower().startswith(prefer_language.lower()):
            return r
    for r in cands:
        if r.get("default"):
            return r
    return cands[0]


def segments_in_window(parsed, start=0.0, end=None):
    """Segments intersecting [start, end), plus the real covered span.

    The covered span can start before "start" (segment granularity) - callers
    must subtract the difference when mapping ASR timestamps back, instead of
    pretending the first segment begins exactly at the requested start.
    """
    segs = parsed.get("segments") or []
    total = parsed.get("duration") or 0.0
    start = max(0.0, float(start or 0.0))
    end = float(end) if end is not None else total
    if end is not None and end <= 0:
        end = total
    picked = [s for s in segs if s["end"] > start and s["start"] < end]
    if not picked:
        return {"segments": [], "start": start, "end": end,
                "covered_start": None, "covered_end": None, "covered": 0.0}
    covered_start = picked[0]["start"]
    covered_end = picked[-1]["end"]
    return {"segments": picked, "start": start, "end": end,
            "covered_start": covered_start, "covered_end": covered_end,
            "covered": round(covered_end - covered_start, 3)}


def iv_for_segment(key, seg, media_sequence=0):
    """AES-128 IV: explicit EXT-X-KEY IV, else the segment sequence number.

    RFC 8216 5.2: when IV is absent it is the media sequence number as a 128-bit
    big-endian value. Using the index in this playlist instead of the sequence
    number is the classic off-by-N that garbles every segment after a live edge.
    """
    iv = parse_hex_iv((key or {}).get("iv"))
    if iv:
        return iv
    seq = int(seg.get("seq", media_sequence))
    return seq.to_bytes(16, "big")


def decrypt_segment(data, key_bytes, iv):
    return crypto.decrypt_cbc(key_bytes, iv, data, unpad=True)


def total_duration(parsed):
    return parsed.get("duration") or 0.0

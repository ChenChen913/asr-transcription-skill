# -*- coding: utf-8 -*-
"""Unified MediaInfo contract shared by every platform adapter.

One dict, always the same keys, so that probe_media.py, video_digest.py and the
offline tests never need to branch on which platform answered. A missing value is
None (or [] for lists), never a missing key: downstream code can read
info["duration"] without guarding.

Status vocabulary is deliberately small and honest:

  ok            the adapter retrieved what it claims; media is reachable
  partial       identified, but some fields are missing (no duration yet, no
                direct stream URL, ffprobe unavailable ...)
  needs_cookie  the platform answered "log in / pass a cookie", not "no video"
  unsupported   no automatic path exists (e.g. WeChat Channels); manual import
  error         the adapter ran and failed; see "error"

"needs_cookie" and "unsupported" are NOT errors: they are a correct answer about
what is possible, and the caller should show the manual path instead of a
traceback. That distinction is why status is a first-class field instead of a
boolean.
"""
SCHEMA_VERSION = 1

STATUS_OK = "ok"
STATUS_PARTIAL = "partial"
STATUS_NEEDS_COOKIE = "needs_cookie"
STATUS_UNSUPPORTED = "unsupported"
STATUS_ERROR = "error"
STATUSES = (STATUS_OK, STATUS_PARTIAL, STATUS_NEEDS_COOKIE,
            STATUS_UNSUPPORTED, STATUS_ERROR)

STATUS_LABELS = {
    STATUS_OK: "解析成功",
    STATUS_PARTIAL: "部分解析（字段不全）",
    STATUS_NEEDS_COOKIE: "需要登录 / Cookie",
    STATUS_UNSUPPORTED: "无法自动解析（需手动导入）",
    STATUS_ERROR: "解析失败",
}

SOURCE_URL = "url"
SOURCE_LOCAL = "local"

# Every key is always present. Order is also the printing order in probe_media.
KEYS = (
    "schema_version", "platform", "platform_label", "adapter", "source_type",
    "url", "media_id", "title", "author", "published", "duration",
    "thumbnail", "formats", "video_streams", "audio_streams", "subtitles",
    "login_required", "status", "status_label", "error", "warnings",
    "playlist", "official_text", "extra", "probed_at", "probe_s",
)


def media_info(**kw):
    """Build a MediaInfo dict. Unknown keys are rejected on purpose.

    A platform adapter that invents a field is a contract bug, and it would be
    silently ignored by every consumer - so fail loudly at construction time.
    """
    unknown = [k for k in kw if k not in KEYS]
    if unknown:
        raise ValueError("unknown MediaInfo key(s): %s" % ", ".join(sorted(unknown)))
    info = {}
    for k in KEYS:
        if k == "schema_version":
            info[k] = SCHEMA_VERSION
        elif k in ("formats", "video_streams", "audio_streams", "subtitles",
                   "warnings"):
            info[k] = []
        elif k == "login_required":
            info[k] = False
        else:
            info[k] = None
    info.update(kw)
    return normalize(info)


def normalize(info):
    """Coerce one dict into the contract without losing values."""
    if not isinstance(info, dict):
        raise TypeError("MediaInfo must be a dict, got %s" % type(info).__name__)
    out = {}
    for k in KEYS:
        out[k] = info.get(k)
    out["schema_version"] = SCHEMA_VERSION
    for k in ("formats", "video_streams", "audio_streams", "subtitles", "warnings"):
        v = out.get(k)
        out[k] = list(v) if isinstance(v, (list, tuple)) else ([] if v is None else [v])
    out["login_required"] = bool(out.get("login_required"))
    status = out.get("status") or STATUS_ERROR
    if status not in STATUSES:
        out["warnings"] = list(out["warnings"]) + [
            "unknown status %r coerced to error" % status]
        status = STATUS_ERROR
    out["status"] = status
    out["status_label"] = STATUS_LABELS[status]
    if status == STATUS_ERROR and not out.get("error"):
        out["error"] = "adapter reported error without a reason"
    for k in ("platform", "platform_label", "adapter", "source_type", "title",
              "author", "media_id", "published", "thumbnail", "error",
              "probed_at"):
        if out.get(k) is not None and not isinstance(out.get(k), str):
            out[k] = str(out.get(k))
    for k in ("duration", "probe_s"):
        if out.get(k) is not None:
            try:
                out[k] = round(float(out[k]), 2)
            except (TypeError, ValueError):
                out["warnings"].append("dropped non-numeric %s" % k)
                out[k] = None
    if not isinstance(out.get("playlist"), dict):
        out["playlist"] = None
    if not isinstance(out.get("official_text"), dict):
        out["official_text"] = None
    if not isinstance(out.get("extra"), dict):
        out["extra"] = None
    out["warnings"] = [str(w) for w in out["warnings"]]
    return out


def is_usable(info):
    """True when there is something to process (not just identified)."""
    if not isinstance(info, dict):
        return False
    if info.get("status") not in (STATUS_OK, STATUS_PARTIAL):
        return False
    return bool(info.get("playlist")) or bool(info.get("extra") and
                                              info["extra"].get("direct_url"))


def hms(seconds):
    """12:34 / 1:02:03; empty string when unknown. Used in every console line."""
    try:
        t = int(round(float(seconds)))
    except (TypeError, ValueError):
        return ""
    if t < 0:
        return ""
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return ("%d:%02d:%02d" % (h, m, s)) if h else ("%d:%02d" % (m, s))


def summary_line(info):
    """One-line, aligned, human-readable digest for probe_media.py."""
    info = normalize(info)
    bits = [info["status"], info.get("platform") or "-",
            info.get("platform_label") or "-",
            (info.get("title") or "-")[:48], hms(info.get("duration")) or "-"]
    n_v = len(info.get("video_streams") or [])
    n_a = len(info.get("audio_streams") or [])
    bits.append("%dv/%da" % (n_v, n_a))
    n_s = len(info.get("subtitles") or [])
    if n_s:
        bits.append("%d sub" % n_s)
    if info.get("error"):
        bits.append("error=" + info["error"][:120])
    return "  ".join(bits)


def duration_hms(seconds):
    return hms(seconds)


TOKENISH = ("cookie", "cookies", "token", "authorization", "sessionid",
            "c_key", "ckey", "sign", "sig", "key=")
# Header-shaped tokens: everything after them is a credential blob (Cookie: a=b; c=d).
TO_END = ("cookie", "cookies", "authorization")


def redact(text, limit=300):
    """Keep cookie/token values out of logs and JSON error strings.

    Errors from HTTP layers love to echo the full request, headers included.
    A leaked cookie file path is tolerable; a leaked SESSDATA is not - and this
    function runs on every error string before it reaches a file or a console.
    """
    if text is None:
        return None
    s = str(text)
    low = s.lower()
    for token in TOKENISH:
        idx = 0
        while True:
            idx = low.find(token, idx)
            if idx < 0:
                break
            j = idx + len(token)
            # A value only follows a separator. Without this guard "Fresh
            # cookies …" became "Fresh cookie*** …" - redaction has to be
            # precise or every other error message turns to noise.
            if token.endswith("="):
                pass                      # "key=" already ends with one
            elif j >= len(s) or s[j] not in "=:":
                idx = j
                continue
            else:
                while j < len(s) and s[j] in "=: ":
                    j += 1
            k = j
            if token in TO_END:
                k = len(s)
            while k < len(s) and (s[k].isalnum() or s[k] in "-_./+="):
                k += 1
            if k > j:
                s = s[:j] + "***" + s[k:]
                low = s.lower()
            idx = j + 3
    s = s.replace("\r", " ").replace("\n", " ")
    return s if len(s) <= limit else s[:limit - 3] + "..."

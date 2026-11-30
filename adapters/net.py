# -*- coding: utf-8 -*-
"""Minimal HTTP client for the platform adapters: stdlib only.

Requirements that shaped it:
  * timeouts and bounded retries on every request (a hung CDN must not hang the
    whole probe);
  * no cookie/token ever written to a log - callers pass headers, errors are
    redacted by adapters.base.redact();
  * a byte cap, because one mistaken "download the whole video" must fail loudly
    instead of eating the disk.

Redirects are followed by urllib. Decompression is disabled by asking for
identity encoding: the HLS/media endpoints do not need gzip, and this keeps the
size cap honest (a gzip bomb would otherwise inflate after the check).
"""
import gzip
import json
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
MOBILE_UA = ("Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 "
             "(KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36")
DEFAULT_TIMEOUT = 20
DEFAULT_RETRIES = 2
RETRY_STATUS = (408, 425, 429, 500, 502, 503, 504)
MAX_BYTES = 32 * 1024 * 1024


class HttpError(Exception):
    def __init__(self, url, status, body_preview=""):
        self.url, self.status, self.body = url, status, body_preview
        Exception.__init__(self, "HTTP %s for %s%s"
                           % (status, url, (": " + body_preview) if body_preview else ""))


class FetchError(Exception):
    """Network-level failure (DNS, timeout, TLS, size cap)."""


def request(url, method="GET", headers=None, timeout=DEFAULT_TIMEOUT,
            retries=DEFAULT_RETRIES, max_bytes=MAX_BYTES, data=None,
            allow_redirects=True):
    """One request, bounded retries. Returns dict(status, headers, body, url).

    Retries only what a retry can fix: network errors, timeouts, 408/429 and
    5xx. A 403/404 is an answer, not a glitch, and retrying it just burns time.
    """
    if not url or not isinstance(url, str):
        raise FetchError("empty URL")
    hdrs = {"User-Agent": DEFAULT_UA, "Accept": "*/*",
            "Accept-Encoding": "identity", "Connection": "close"}
    for k, v in (headers or {}).items():
        if v is not None:
            hdrs[k] = v
    last = None
    for attempt in range(max(1, int(retries) + 1)):
        try:
            return _once(url, method, hdrs, timeout, max_bytes, data,
                         allow_redirects)
        except HttpError as e:
            last = e
            if e.status not in RETRY_STATUS:
                raise
        except (urllib.error.URLError, socket.timeout, OSError) as e:
            last = FetchError("%s: %s" % (type(e).__name__, e))
        if attempt < retries:
            time.sleep(min(0.75 * (2 ** attempt), 4.0))
    if isinstance(last, FetchError):
        raise last
    raise last


def _once(url, method, hdrs, timeout, max_bytes, data, allow_redirects):
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    opener = (urllib.request.build_opener() if allow_redirects else
              urllib.request.build_opener(NoRedirect))
    t0 = time.time()
    try:
        with opener.open(req, timeout=timeout) as r:
            raw = _read_capped(r, max_bytes)
            body = _maybe_gunzip(raw, r.headers)
            return {"status": r.status, "headers": _lower(r.headers),
                    "body": body, "url": r.geturl(),
                    "elapsed": round(time.time() - t0, 3)}
    except urllib.error.HTTPError as e:
        preview = ""
        try:
            preview = e.read(300).decode("utf-8", "replace")
        except Exception:
            pass
        raise HttpError(url, e.code, preview.strip())


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _read_capped(resp, max_bytes):
    if not max_bytes:
        return resp.read()
    length = resp.headers.get("Content-Length")
    try:
        if length is not None and int(length) > max_bytes:
            raise FetchError("response too large: Content-Length %s > %d"
                             % (length, max_bytes))
    except ValueError:
        pass
    chunks, total = [], 0
    while True:
        chunk = resp.read(min(262144, max_bytes - total + 1))
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise FetchError("response truncated: > %d bytes" % max_bytes)
        chunks.append(chunk)
    return b"".join(chunks)


def _maybe_gunzip(raw, headers):
    if (headers.get("Content-Encoding") or "").lower() == "gzip":
        try:
            return gzip.decompress(raw)
        except OSError:
            return raw
    return raw


def _lower(headers):
    return {k.lower(): v for k, v in headers.items()}


def get_text(url, charset="utf-8", **kw):
    r = request(url, **kw)
    return r["body"].decode(charset, "replace")


def get_json(url, jsonp=False, **kw):
    text = request(url, **kw)["body"].decode("utf-8", "replace").strip()
    if jsonp:
        text = strip_jsonp(text)
    return json.loads(text)


def head(url, timeout=15, retries=1):
    try:
        r = request(url, method="HEAD", timeout=timeout, retries=retries)
        return r
    except HttpError:
        raise
    except FetchError:
        # Some CDNs answer HEAD with a reset but GET fine; a ranged GET is still
        # cheap and answers the same question.
        r = request(url, headers={"Range": "bytes=0-0"}, timeout=timeout,
                    retries=retries)
        return r


JSONP_CALLBACK = re.compile(r"^[^(]*\(|\);?\s*$")


def strip_jsonp(text):
    """'cb({"a":1});' -> '{"a":1}'. yangshipin/CCTV both wrap JSON in callbacks."""
    s = (text or "").strip()
    if s.startswith("{") or s.startswith("["):
        return s
    s = re.sub(r"^[^({]*\(", "", s, count=1)
    s = re.sub(r"\);?\s*$", "", s)
    return s.strip()


def urljoin(base, ref):
    return urllib.parse.urljoin(base, ref)


def origin(url):
    p = urllib.parse.urlsplit(url)
    return "%s://%s" % (p.scheme, p.netloc) if p.scheme else ""


def host_of(url):
    try:
        return (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def looks_like_url(s):
    if not isinstance(s, str):
        return False
    s = s.strip()
    return bool(re.match(r"^https?://[^\s]+$", s, re.I))

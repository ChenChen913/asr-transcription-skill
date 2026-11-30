# -*- coding: utf-8 -*-
"""Generic adapter backed by yt-dlp, so 1700+ extractors are not reimplemented.

Design rules:
  * python module first, CLI second (some machines only have the executable);
  * cookies are optional and never echoed: only a path/browser name is accepted,
    and every error passes through base.redact() before it can be stored;
  * absent extractor is "unsupported", a cookie wall is "needs_cookie", a broken
    page is "error" - three different outcomes, because the user's next action
    differs for each;
  * when the site exposes HLS, the m3u8 URL is kept so the caller can fetch a
    window of audio instead of downloading the whole video.
"""
import json
import os
import shutil
import subprocess

from . import base, hls, net, tools

PLATFORM = "web"
LABEL = "通用网页"
ADAPTER_ID = "ytdlp"

try:                                     # optional dependency, by design
    import yt_dlp as _yt_dlp
except Exception:                        # noqa: BLE001
    _yt_dlp = None

EXTRACTOR_MAP = (
    ("bilibili", "bilibili", "B站"),
    ("douyin", "douyin", "抖音"),
    ("weibo", "weibo", "微博"),
    ("cctv", "cctv", "央视网"),
    ("xiaohongshu", "xiaohongshu", "小红书"),
    ("ixigua", "ixigua", "西瓜视频"),
    ("youtube", "youtube", "YouTube"),
    ("iqiyi", "iqiyi", "爱奇艺"),
    ("youku", "youku", "优酷"),
    ("vqq", "qq", "腾讯视频"),
    ("qq", "qq", "腾讯视频"),
    ("vimeo", "vimeo", "Vimeo"),
    ("kuaishou", "kuaishou", "快手"),
)

SITE_MAP = (
    ("bilibili.com", "bilibili", "B站"),
    ("b23.tv", "bilibili", "B站"),
    ("douyin.com", "douyin", "抖音"),
    ("iesdouyin.com", "douyin", "抖音"),
    ("weibo.com", "weibo", "微博"),
    ("weibo.cn", "weibo", "微博"),
    ("cctv.com", "cctv", "央视网"),
    ("cntv.cn", "cctv", "央视网"),
    ("yangshipin.cn", "yangshipin", "央视频"),
    ("xiaohongshu.com", "xiaohongshu", "小红书"),
    ("ixigua.com", "ixigua", "西瓜视频"),
    ("youtube.com", "youtube", "YouTube"),
    ("youtu.be", "youtube", "YouTube"),
    ("iqiyi.com", "iqiyi", "爱奇艺"),
    ("youku.com", "youku", "优酷"),
    ("v.qq.com", "qq", "腾讯视频"),
    ("vimeo.com", "vimeo", "Vimeo"),
    ("kuaishou.com", "kuaishou", "快手"),
    ("channels.weixin.qq.com", "channels", "微信视频号"),
)

COOKIE_HINTS = ("cookie", "log in", "login", "sign in", "sign-in", "logged-in",
                "authentication", "private video", "members-only", "premium",
                "subscription", "account", "需要登录")
GEO_HINTS = ("not available in your country", "geo-restricted", "geo restricted",
             "region", "地区")
UNSUPPORTED_HINTS = ("unsupported url", "no suitable", "no video formats found",
                     "can't find any video", "unsupported", "no video")
NOTFOUND_HINTS = ("http error 404", "not found", "does not exist", "已删除",
                  "not available")

WINDOWABLE_PROTOCOLS = ("m3u8", "hls")

# A cookie wall and a broken cookie reader both end up as needs_cookie, but the
# user's next move is different. Measured 2026-11-30 on this machine: Chrome
# said "Could not copy Chrome cookie database" (yt-dlp #7271) and Edge said
# "Failed to decrypt with DPAPI" (yt-dlp #10927) - neither is the site asking
# for a login, and telling the user to "log in" sends them in circles.
COOKIE_FIXES = (
    ("could not copy chrome cookie database",
     "Chrome 的 cookie 库被占用或新版加密：先完全退出 Chrome 再试，"
     "或导出 cookies.txt 后传 --cookies"),
    ("failed to decrypt with dpapi",
     "浏览器 cookie 用 Windows DPAPI 加密，yt-dlp 解不开："
     "用浏览器扩展导出 Netscape 格式的 cookies.txt 后传 --cookies"),
    ("could not find", "没找到该浏览器的 cookie 库：确认浏览器已安装且登录过至少一次"),
)


def _cookie_fix(message):
    low = (message or "").lower()
    for needle, fix in COOKIE_FIXES:
        if needle in low:
            return fix
    return None


class YtdlpError(Exception):
    def __init__(self, message, kind="error"):
        self.kind = kind
        Exception.__init__(self, message)


class _NullLogger(object):
    def debug(self, msg):
        pass

    def warning(self, msg):
        pass

    def error(self, msg):
        pass


def _host_platform(url):
    host = net.host_of(url)
    for suffix, pid, label in SITE_MAP:
        if host == suffix or host.endswith("." + suffix) or host.endswith(suffix):
            return pid, label
    return "web", "通用网页"


def _extractor_platform(extractor_key, url):
    key = (extractor_key or "").lower()
    for prefix, pid, label in EXTRACTOR_MAP:
        if key.startswith(prefix):
            return pid, label
    return _host_platform(url)


def _classify(message):
    low = (message or "").lower()
    if any(h in low for h in COOKIE_HINTS):
        return "needs_cookie"
    if any(h in low for h in UNSUPPORTED_HINTS):
        return "unsupported"
    if any(h in low for h in GEO_HINTS):
        return "geo"
    if any(h in low for h in NOTFOUND_HINTS):
        return "notfound"
    return "error"


def _cookies_from_browser(value):
    if not value:
        return None
    if isinstance(value, (list, tuple)):
        return tuple(value)
    parts = str(value).split(":", 1)
    return (parts[0], parts[1] if len(parts) > 1 else None, None, None)


def _ydl_opts(opts):
    o = {
        "quiet": True, "no_warnings": True, "noprogress": True,
        "skip_download": True, "noplaylist": True, "cachedir": False,
        "socket_timeout": opts.get("timeout", net.DEFAULT_TIMEOUT),
        "retries": 1, "extractor_retries": 1, "logger": _NullLogger(),
        "ignoreerrors": False, "no_color": True,
    }
    if opts.get("cookies"):
        o["cookiefile"] = opts["cookies"]
    elif opts.get("cookies_from_browser"):
        o["cookiesfrombrowser"] = _cookies_from_browser(opts["cookies_from_browser"])
    return o


def _extract_python(url, opts):
    if _yt_dlp is None:
        raise YtdlpError("python 模块 yt_dlp 未安装", "unavailable")
    try:
        with _yt_dlp.YoutubeDL(_ydl_opts(opts)) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:             # noqa: BLE001 - yt-dlp raises many types
        message = base.redact(str(exc), 400)
        raise YtdlpError(message, _classify(message))
    if not isinstance(info, dict):
        raise YtdlpError("yt-dlp 未返回元数据", "error")
    return info


def _ytdlp_cli():
    exe = shutil.which("yt-dlp") or shutil.which("yt-dlp.exe")
    if exe:
        return exe
    try:
        import sys
        cand = os.path.join(os.path.dirname(sys.executable),
                            "Scripts", "yt-dlp.exe")
        return cand if os.path.isfile(cand) else None
    except Exception:                    # noqa: BLE001
        return None


def _extract_cli(url, opts):
    exe = _ytdlp_cli()
    if not exe:
        raise YtdlpError("yt-dlp 未安装（python 模块与命令行都找不到）", "unavailable")
    cmd = [exe, "-J", "--skip-download", "--no-warnings", "--no-playlist",
           "--no-progress", "-4" if False else "--no-cache-dir",
           "--socket-timeout", str(opts.get("timeout", net.DEFAULT_TIMEOUT)), url]
    if opts.get("cookies"):
        cmd[1:1] = ["--cookies", opts["cookies"]]
    elif opts.get("cookies_from_browser"):
        cmd[1:1] = ["--cookies-from-browser", str(opts["cookies_from_browser"])]
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=int(opts.get("timeout", 20)) * 4 + 60,
                              creationflags=tools.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise YtdlpError("yt-dlp 超时", "error")
    if proc.returncode != 0:
        message = base.redact(proc.stderr.decode("utf-8", "replace")[-400:], 400)
        raise YtdlpError(message, _classify(message))
    try:
        return json.loads(proc.stdout.decode("utf-8", "replace"))
    except ValueError:
        raise YtdlpError("yt-dlp 输出不是 JSON", "error")


def extract(url, opts=None):
    """Extract metadata, python module first then CLI. Returns (info, method)."""
    opts = opts or {}
    errors = []
    if _yt_dlp is not None:
        try:
            return _extract_python(url, opts), "module"
        except YtdlpError as exc:
            if exc.kind in ("needs_cookie", "geo", "notfound", "unsupported"):
                raise
            errors.append(str(exc))
    try:
        return _extract_cli(url, opts), "cli"
    except YtdlpError as exc:
        if exc.kind == "unavailable" and errors:
            raise YtdlpError("; ".join(errors), "error")
        raise


def _iso_date(value):
    s = str(value or "")
    if len(s) == 8 and s.isdigit():
        return "%s-%s-%s" % (s[:4], s[4:6], s[6:])
    return s or None


def _format_entry(f):
    proto = (f.get("protocol") or "").lower()
    return {
        "format_id": f.get("format_id"),
        "ext": f.get("ext"),
        "protocol": proto,
        "resolution": f.get("resolution"),
        "width": f.get("width"),
        "height": f.get("height"),
        "fps": f.get("fps"),
        "tbr": f.get("tbr"),
        "abr": f.get("abr"),
        "vcodec": f.get("vcodec"),
        "acodec": f.get("acodec"),
        "filesize": f.get("filesize") or f.get("filesize_approx"),
        "format_note": f.get("format_note"),
        "language": f.get("language"),
    }


def _is_hls(entry):
    return any(h in (entry.get("protocol") or "") for h in WINDOWABLE_PROTOCOLS)


SAFE_HEADERS = ("user-agent", "referer", "origin", "accept", "accept-language")


def _safe_headers(fmt):
    """Only headers a media fetch legitimately needs - never Cookie/Authorization."""
    raw = fmt.get("http_headers") or {}
    out = {}
    for key, value in raw.items():
        if str(key).lower() in SAFE_HEADERS and value:
            out[str(key)] = str(value)
    return out


def _pick_direct(formats, want_video):
    """Best progressive http(s) URL (DASH m4s/mp4 or plain mp4) for seek-reads.

    HLS is handled by the playlist path; this is the fallback that lets an
    ASR window come from one range request instead of a full download.
    """
    cand = [f for f in formats
            if f.get("url") and not _is_hls(f)
            and (f.get("protocol") or "").startswith("http")]
    if want_video:
        cand = [f for f in cand if (f.get("vcodec") or "none") != "none"]
        key = lambda f: ((f.get("height") or 0), (f.get("tbr") or 0))
    else:
        cand = [f for f in cand if (f.get("acodec") or "none") != "none"
                and (f.get("vcodec") or "none") == "none"]
        key = lambda f: (f.get("abr") or f.get("tbr") or 0)
    if not cand:
        return None
    best = max(cand, key=key)
    return {
        "url": best.get("url"),
        "format_id": best.get("format_id"),
        "ext": best.get("ext"),
        "protocol": best.get("protocol"),
        "filesize": best.get("filesize") or best.get("filesize_approx"),
        "http_headers": _safe_headers(best),
    }


def _pick_windowable(formats, want_video):
    cand = [f for f in formats if _is_hls(f) and f.get("url")]
    if want_video:
        cand = [f for f in cand if (f.get("vcodec") or "none") != "none"]
        key = lambda f: ((f.get("height") or 0), (f.get("tbr") or 0))
    else:
        cand = [f for f in cand if (f.get("acodec") or "none") != "none"
                and (f.get("vcodec") or "none") == "none"]
        key = lambda f: (f.get("abr") or f.get("tbr") or 0)
    return max(cand, key=key) if cand else None


def _subtitles(info):
    out = []
    for lang, items in (info.get("subtitles") or {}).items():
        for it in (items or [])[:2]:
            out.append({"lang": lang, "name": it.get("name"),
                        "ext": it.get("ext"), "url": it.get("url"),
                        "kind": "official"})
    for lang, items in (info.get("automatic_captions") or {}).items():
        for it in (items or [])[:1]:
            out.append({"lang": lang, "name": it.get("name"),
                        "ext": it.get("ext"), "url": it.get("url"),
                        "kind": "auto"})
    return out[:40]


def probe(target, opts=None):
    opts = opts or {}
    url = target.strip()
    platform, label = _host_platform(url)
    try:
        info, method = extract(url, opts)
    except YtdlpError as exc:
        kind = exc.kind
        if kind == "needs_cookie":
            message = "该平台需要登录 Cookie：%s" % exc
            fix = _cookie_fix(str(exc))
            if fix:
                message += "；" + fix
            return _fail(platform, label, url, base.STATUS_NEEDS_COOKIE, message)
        if kind == "unavailable":
            return _fail(platform, label, url, base.STATUS_ERROR,
                         "yt-dlp 不可用：%s" % exc)
        if kind == "unsupported":
            return _fail(platform, label, url, base.STATUS_UNSUPPORTED,
                         "yt-dlp 没有可用解析路径：%s" % exc)
        if kind == "geo":
            return _fail(platform, label, url, base.STATUS_ERROR,
                         "地区限制（需要代理）：%s" % exc)
        return _fail(platform, label, url, base.STATUS_ERROR, str(exc))

    entries = info.get("entries")
    warnings = []
    if entries:
        picks = [e for e in entries if isinstance(e, dict)]
        if not picks:
            return _fail(platform, label, url, base.STATUS_ERROR, "播放列表为空")
        info = picks[0]
        warnings.append("链接是合集/播放列表，只取第一条（%d 条）" % len(picks))

    extractor = info.get("extractor_key") or info.get("extractor") or ""
    pid, plabel = _extractor_platform(extractor, url)
    if platform == "web" and pid != "web":
        platform, label = pid, plabel
    formats_raw = [f for f in (info.get("formats") or []) if isinstance(f, dict)]
    formats = [_format_entry(f) for f in formats_raw]
    video_streams = [f for f in formats
                     if (f.get("vcodec") or "none") != "none"]
    audio_streams = [f for f in formats
                     if (f.get("acodec") or "none") != "none"
                     and (f.get("vcodec") or "none") == "none"]
    subs = _subtitles(info)
    if subs and not any(s["kind"] == "official" for s in subs):
        warnings.append("只有平台自动字幕（平台 ASR 生成），不能当官方文字稿")
    if info.get("is_live"):
        warnings.append("这是直播流：本工具面向点播，直播请先录制")
    duration = info.get("duration")
    if duration is None:
        warnings.append("yt-dlp 未给出时长（页面元数据缺失）")

    window_audio = _pick_windowable(formats_raw, want_video=False)
    window_video = _pick_windowable(formats_raw, want_video=True)
    direct_audio = _pick_direct(formats_raw, want_video=False)
    direct_video = _pick_direct(formats_raw, want_video=True)
    if window_audio:
        playlist = {"type": "hls", "url": window_audio.get("url"),
                    "base": window_audio.get("url"),
                    "headers": _safe_headers(window_audio),
                    "source": "yt-dlp format %s" % window_audio.get("format_id")}
    elif window_video:
        playlist = {"type": "hls", "url": window_video.get("url"),
                    "base": window_video.get("url"),
                    "headers": _safe_headers(window_video),
                    "source": "yt-dlp format %s" % window_video.get("format_id")}
    else:
        playlist = {"type": "ytdlp", "url": info.get("webpage_url") or url,
                    "source": "yt-dlp"}

    status = base.STATUS_OK
    if not formats or not duration:
        status = base.STATUS_PARTIAL
    if not formats:
        warnings.append("没有取到任何可下载格式（可能需要登录或该页无视频）")
    extra = {
        "ytdlp": {
            "method": method,
            "extractor": extractor,
            "extractor_version": info.get("extractor_version"),
            "webpage_url": info.get("webpage_url"),
            "format_count": len(formats),
            "windowable_audio": bool(window_audio),
            "windowable_video": bool(window_video),
            "hls_audio_url": (window_audio or {}).get("url"),
            "hls_video_url": (window_video or {}).get("url"),
            "direct_audio": direct_audio,
            "direct_video": direct_video,
            "best_audio_format_id": ((audio_streams or [{}])[0]).get("format_id"),
            "best_video_format_id": ((video_streams or [{}])[0]).get("format_id"),
            "subtitles_official": sum(1 for s in subs if s["kind"] == "official"),
            "subtitles_auto": sum(1 for s in subs if s["kind"] == "auto"),
        },
        "cookies_used": bool(opts.get("cookies") or opts.get("cookies_from_browser")),
    }
    official = None
    if any(s["kind"] == "official" for s in subs):
        official = {"source": "platform", "kind": "subtitle-track",
                    "languages": [s["lang"] for s in subs if s["kind"] == "official"],
                    "note": "平台字幕轨，仍需抽出来核对完整性才能当全文"}
    return base.media_info(
        platform=platform, platform_label=label, adapter=ADAPTER_ID,
        source_type=base.SOURCE_URL, url=url,
        media_id=str(info.get("id")) if info.get("id") is not None else None,
        title=info.get("title"), author=info.get("uploader") or info.get("channel"),
        published=_iso_date(info.get("upload_date")),
        duration=duration, thumbnail=info.get("thumbnail"),
        formats=formats, video_streams=video_streams, audio_streams=audio_streams,
        subtitles=subs, login_required=False, status=status, warnings=warnings,
        playlist=playlist, official_text=official, extra=extra)


def _fail(platform, label, url, status, error):
    return base.media_info(
        platform=platform, platform_label=label, adapter=ADAPTER_ID,
        source_type=base.SOURCE_URL, url=url, status=status,
        login_required=(status == base.STATUS_NEEDS_COOKIE),
        error=base.redact(error, 400))


def matches(target):
    return isinstance(target, str) and net.looks_like_url(target)

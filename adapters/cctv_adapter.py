# -*- coding: utf-8 -*-
"""央视网 (tv.cctv.com / cntv.cn) - distinct from 央视频, and handled twice.

央视网 pages are covered by yt-dlp's CCTV extractor, so that is the first route:
maintained upstream, one less thing to own. The native vdn.apps.cntv.cn fallback
exists because the extractor gives a single low-quality HLS rendition and because
a page-layout change upstream is exactly when a fallback earns its keep.

The fallback is not a full reimplementation: guide -> vdn JSON -> hls_url or
chapter mp4 URLs. If both routes fail the yt-dlp answer is returned (it carries
the better error message), so this adapter never hides useful diagnostics.
"""
import json
import re
import time

from . import base, hls, net

PLATFORM = "cctv"
LABEL = "央视网"
ADAPTER_ID = "cctv"

HOSTS = ("tv.cctv.com", "cctv.com", "cntv.cn", "cctv.cn")
VDN = "https://vdn.apps.cntv.cn/api/getHttpVideoInfo.do"
GUID_RES = (
    re.compile(r"""var\s+guid\s*=\s*["']([0-9a-fA-F]{32})["']"""),
    re.compile(r"""["']videoCenterId["']\s*:\s*["']([0-9a-fA-F]{32})["']"""),
    re.compile(r"""videoCenterId\s*=\s*["']([0-9a-fA-F]{32})["']"""),
    re.compile(r"""["']guid["']\s*:\s*["']([0-9a-fA-F]{32})["']"""),
)
TITLE_RE = re.compile(r"<title>(.*?)</title>", re.I | re.S)


def matches(target):
    if not isinstance(target, str) or not net.looks_like_url(target):
        return False
    host = net.host_of(target)
    return any(host == h or host.endswith("." + h) for h in HOSTS)


def _find_guid(html):
    for rx in GUID_RES:
        m = rx.search(html or "")
        if m:
            return m.group(1)
    return None


def _page_title(html):
    m = TITLE_RE.search(html or "")
    if not m:
        return None
    title = re.sub(r"\s+", " ", m.group(1)).strip()
    for tail in ("_央视网(cctv.com)", "-央视网(cctv.com)", "_央视网", "-央视网"):
        if title.endswith(tail):
            title = title[:-len(tail)].strip()
    return title or None


def _abs(url):
    if not url:
        return None
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("http"):
        return url
    return net.urljoin("https://tv.cctv.com/", url)


def _vdn(guid, page_url, opts):
    params = {
        "pid": guid, "client": "flash", "im": "0",
        "tsp": str(int(time.time() * 1000)),
        "vn": "2049", "vc": "2001", "uid": "", "muid": "",
    }
    qs = "&".join("%s=%s" % (k, v) for k, v in params.items())
    text = net.get_text(VDN + "?" + qs,
                        headers={"Referer": page_url,
                                 "User-Agent": net.DEFAULT_UA},
                        timeout=opts.get("timeout", net.DEFAULT_TIMEOUT))
    data = json.loads(net.strip_jsonp(text))
    if not isinstance(data, dict):
        raise RuntimeError("vdn 返回异常")
    return data


def _native(url, opts, warnings):
    page = net.get_text(url, headers={"User-Agent": net.DEFAULT_UA},
                        timeout=opts.get("timeout", net.DEFAULT_TIMEOUT))
    guid = _find_guid(page)
    if not guid:
        raise RuntimeError("页面里没有找到播放 guid（可能是图文页或已下架）")
    data = _vdn(guid, url, opts)
    video = data.get("video") or {}
    title = data.get("title") or _page_title(page)
    duration = None
    try:
        duration = float(video.get("totalLength"))
    except (TypeError, ValueError):
        chapters = video.get("chapters") or []
        total = 0.0
        for ch in chapters:
            try:
                total += float(ch.get("duration") or 0)
            except (TypeError, ValueError):
                pass
        duration = total or None
    hls_url = _abs(data.get("hls_url") or data.get("hlsUrl"))
    chapter_urls = []
    for ch in video.get("chapters") or []:
        u = _abs(ch.get("url"))
        if u:
            chapter_urls.append({"url": u,
                                 "duration": ch.get("duration"),
                                 "title": ch.get("title")})
    if hls_url:
        playlist = {"type": "hls", "url": hls_url, "source": "cntv vdn hls_url"}
        segs = 0
        if not opts.get("no_network"):
            try:
                parsed = hls.parse_m3u8(
                    net.get_text(hls_url, headers={"User-Agent": net.DEFAULT_UA},
                                 timeout=opts.get("timeout", net.DEFAULT_TIMEOUT)),
                    hls_url)
                segs = len(parsed.get("segments") or [])
                if parsed.get("duration"):
                    duration = parsed.get("duration")
                playlist.update({"segment_count": segs,
                                 "master": hls.is_master(parsed),
                                 "encrypted": parsed.get("encrypted")})
                warnings.extend(parsed.get("warnings") or [])
            except Exception as exc:      # noqa: BLE001
                warnings.append("m3u8 解析失败（不影响取流）: %s"
                                % base.redact(str(exc), 160))
    elif chapter_urls:
        playlist = {"type": "http", "url": chapter_urls[0]["url"],
                    "chapters": chapter_urls, "source": "cntv chapters"}
        warnings.append("没有 HLS，只有 %d 个 mp4 分章直链" % len(chapter_urls))
    else:
        raise RuntimeError("vdn 既没有 hls_url 也没有 chapter 直链")
    return base.media_info(
        platform=PLATFORM, platform_label=LABEL, adapter=ADAPTER_ID,
        source_type=base.SOURCE_URL, url=url, media_id=guid, title=title,
        duration=duration, status=base.STATUS_OK, warnings=warnings,
        formats=[{"format_id": "cctv", "ext": "m3u8", "protocol": "hls"}],
        playlist=playlist,
        extra={"guid": guid, "api": "vdn.apps.cntv.cn",
               "chapter_count": len(chapter_urls), "route": "native-vdn"})


def probe(target, opts=None):
    opts = opts or {}
    url = target.strip()
    warnings = []
    from . import ytdlp_adapter
    first = None
    if not opts.get("no_network"):
        try:
            first = ytdlp_adapter.probe(url, opts)
        except Exception as exc:          # noqa: BLE001
            warnings.append("yt-dlp 路线异常: %s" % base.redact(str(exc), 160))
    if first and first["status"] in (base.STATUS_OK, base.STATUS_PARTIAL):
        first["platform"], first["platform_label"] = PLATFORM, LABEL
        first["adapter"] = ADAPTER_ID
        first["warnings"] = list(first["warnings"]) + [
            "元数据经 yt-dlp CCTV extractor（native vdn 备用）"]
        first["extra"] = dict(first.get("extra") or {})
        first["extra"]["route"] = "yt-dlp"
        return first
    if opts.get("no_network"):
        return base.media_info(
            platform=PLATFORM, platform_label=LABEL, adapter=ADAPTER_ID,
            source_type=base.SOURCE_URL, url=url, status=base.STATUS_ERROR,
            error="离线模式下无法探测央视网页面")
    try:
        return _native(url, opts, warnings)
    except Exception as exc:              # noqa: BLE001
        message = base.redact("%s: %s" % (type(exc).__name__, exc), 300)
        if first is not None and first.get("error"):
            message = "%s（yt-dlp: %s）" % (message, first["error"])
        return base.media_info(
            platform=PLATFORM, platform_label=LABEL, adapter=ADAPTER_ID,
            source_type=base.SOURCE_URL, url=url,
            status=(first["status"] if first and first["status"] in
                    (base.STATUS_NEEDS_COOKIE, base.STATUS_UNSUPPORTED)
                    else base.STATUS_ERROR),
            error=message, warnings=warnings)

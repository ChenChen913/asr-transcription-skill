# -*- coding: utf-8 -*-
"""Adapter registry: pick a parser for a target, isolate failures.

Rules that matter:
  * order is explicit and by specificity (a yangshipin short link must not be
    swallowed by the generic yt-dlp adapter; a .m3u8 direct URL must not be
    handed to a platform extractor that expects a page);
  * one adapter failing never prevents the next one from trying - unless the
    first adapter said something authoritative ("needs_cookie"), because
    guessing past that would just produce a worse error;
  * every failure comes back as a MediaInfo with status=error, never as an
    exception, so batch runs survive one bad link.
"""
import importlib
import time

from . import base, net

# (platform id, module, human label) - order = specificity, highest first
ADAPTERS = (
    ("yangshipin", "adapters.yangshipin_adapter", "央视频"),
    ("cctv", "adapters.cctv_adapter", "央视网"),
    ("direct", "adapters.direct_adapter", "直链 / HLS / DASH"),
    ("ytdlp", "adapters.ytdlp_adapter", "yt-dlp 通用解析"),
    ("local", "adapters.local_adapter", "本地文件"),
)

# Platform catalogue for --list-platforms: what users can paste, and how far the
# adapter chain can honestly get. Keep in sync with references/11-platforms.md.
PLATFORMS = (
    {"id": "local", "label": "本地文件", "group": "P0", "adapter": "local",
     "note": "音频/视频文件，ffprobe 读元数据"},
    {"id": "douyin", "label": "抖音", "group": "P0", "adapter": "ytdlp",
     "note": "yt-dlp Douyin extractor"},
    {"id": "bilibili", "label": "B站", "group": "P0", "adapter": "ytdlp",
     "note": "yt-dlp BiliBili extractor，字幕常需登录"},
    {"id": "kuaishou", "label": "快手", "group": "P0", "adapter": "none",
     "note": "yt-dlp 无快手 extractor：手动下载后按本地文件处理"},
    {"id": "weibo", "label": "微博", "group": "P0", "adapter": "ytdlp",
     "note": "yt-dlp Weibo extractor"},
    {"id": "channels", "label": "微信视频号", "group": "P0", "adapter": "none",
     "note": "无公开解析路径，需手动导入或浏览器辅助"},
    {"id": "cctv", "label": "央视网", "group": "P0", "adapter": "cctv",
     "note": "tv.cctv.com 页面 -> vdn 接口 / yt-dlp CCTV"},
    {"id": "yangshipin", "label": "央视频", "group": "P0", "adapter": "yangshipin",
     "note": "专用 playvinfo + cKey 签名"},
    {"id": "youtube", "label": "YouTube", "group": "P1", "adapter": "ytdlp",
     "note": "yt-dlp YouTube extractor，需可访问"},
    {"id": "xiaohongshu", "label": "小红书", "group": "P1", "adapter": "ytdlp",
     "note": "yt-dlp XiaoHongShu extractor，常需 Cookie"},
    {"id": "ixigua", "label": "西瓜视频", "group": "P1", "adapter": "ytdlp",
     "note": "yt-dlp Ixigua extractor"},
    {"id": "qq", "label": "腾讯视频", "group": "P1", "adapter": "ytdlp",
     "note": "vqq extractor 常能拿到直链，但标题/时长元数据缺失"},
    {"id": "iqiyi", "label": "爱奇艺", "group": "P1", "adapter": "ytdlp",
     "note": "yt-dlp iqiyi extractor"},
    {"id": "youku", "label": "优酷", "group": "P1", "adapter": "ytdlp",
     "note": "yt-dlp youku extractor"},
    {"id": "vimeo", "label": "Vimeo", "group": "P1", "adapter": "ytdlp",
     "note": "yt-dlp vimeo extractor"},
)


# Hosts we know have no automatic route here. A generic "unsupported" is
# technically true but useless; the note tells the user what to do instead.
KNOWN_MANUAL = (
    ("channels.weixin.qq.com", "微信视频号",
     "视频号没有公开网页播放地址：录屏或用手机保存后按本地文件处理"),
    ("kuaishou.com", "快手",
     "yt-dlp 没有快手 extractor：手动下载后按本地文件处理"),
    ("chenzhongtech.com", "快手",
     "yt-dlp 没有快手 extractor：手动下载后按本地文件处理"),
)


class UnknownTarget(ValueError):
    pass


def manual_hint(url):
    host = net.host_of(url) if isinstance(url, str) else ""
    for suffix, label, note in KNOWN_MANUAL:
        if host == suffix or host.endswith("." + suffix):
            return label, note
    return None, None


def default_opts():
    """Probe options. A dict (not an object) because adapters are plain modules."""
    return {
        "cookies": None,
        "cookies_from_browser": None,
        "timeout": net.DEFAULT_TIMEOUT,
        "retries": net.DEFAULT_RETRIES,
        "prefer_height": None,
        "max_height": None,
        "defn": None,
        "no_network": False,
        "ffmpeg": None,
        "ffprobe": None,
    }


def merge_opts(opts=None):
    out = default_opts()
    if opts:
        out.update({k: v for k, v in dict(opts).items() if v is not None})
    return out


def load_module(module_name):
    return importlib.import_module(module_name)


def candidates(target, opts=None):
    """[(platform_id, module)] whose matches() accepts this target, in order."""
    out = []
    for platform_id, module_name, _label in ADAPTERS:
        try:
            mod = load_module(module_name)
        except Exception:
            continue                 # a broken optional adapter is not fatal
        try:
            ok = bool(mod.matches(target))
        except Exception:
            ok = False
        if ok:
            out.append((platform_id, mod))
    return out


def detect_kind(target):
    if not isinstance(target, str):
        return "unknown"
    s = target.strip()
    if net.looks_like_url(s):
        return "url"
    return "path"


def _error_info(module, target, exc):
    platform = getattr(module, "PLATFORM", "unknown")
    label = getattr(module, "LABEL", platform)
    return base.media_info(
        platform=platform, platform_label=label,
        adapter=getattr(module, "ADAPTER_ID", platform),
        source_type=(base.SOURCE_URL if detect_kind(target) == "url"
                     else base.SOURCE_LOCAL),
        url=target if detect_kind(target) == "url" else None,
        status=base.STATUS_ERROR,
        error=base.redact("%s: %s" % (type(exc).__name__, exc)),
    )


def probe(module, target, opts):
    """Run one adapter under a timeout/exception shield and stamp probe timing."""
    t0 = time.time()
    try:
        info = module.probe(target, opts)
        info = base.normalize(info)
    except Exception as exc:         # noqa: BLE001 - isolation is the contract
        info = _error_info(module, target, exc)
    info["probe_s"] = round(time.time() - t0, 3)
    info["probed_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    return info


def resolve(target, opts=None):
    """Probe one target through the adapter chain. Never raises for a bad target."""
    opts = merge_opts(opts)
    if not isinstance(target, str) or not target.strip():
        raise UnknownTarget("empty target")
    target = target.strip()
    cands = candidates(target, opts)
    if not cands:
        label, note = manual_hint(target)
        if note:
            return base.media_info(
                platform=label, platform_label=label, adapter="none",
                source_type=detect_kind(target), url=target,
                status=base.STATUS_UNSUPPORTED, error=note)
        hint = ""
        host = net.host_of(target) if net.looks_like_url(target) else ""
        if host:
            hint = "未识别的站点 %s；可先用 yt-dlp 支持的通用链接，或下载后用本地文件模式" % host
        else:
            hint = "路径不存在或不是可识别的媒体文件"
        if isinstance(target, str) and not net.looks_like_url(target):
            import os
            if os.path.isdir(target.strip().strip('"')):
                hint = "这是目录：请用 batch_transcribe.py --input 批处理"
        return base.media_info(
            platform="unknown", platform_label="未识别",
            adapter="none", source_type=detect_kind(target),
            url=target if detect_kind(target) == "url" else None,
            status=base.STATUS_UNSUPPORTED, error=hint)
    last = None
    for _platform_id, mod in cands:
        info = probe(mod, target, opts)
        if info["status"] in (base.STATUS_OK, base.STATUS_PARTIAL,
                              base.STATUS_NEEDS_COOKIE):
            return info
        last = info
    if last is not None and last["status"] in (base.STATUS_UNSUPPORTED,
                                                base.STATUS_ERROR):
        # Sites we know have no automatic route here: call them unsupported
        # with an actionable note instead of surfacing a transport error, but
        # keep the raw error in warnings so nothing is hidden.
        label, note = manual_hint(target)
        if note:
            if last.get("error"):
                last["warnings"] = list(last["warnings"]) + [last["error"]]
            last["status"] = base.STATUS_UNSUPPORTED
            last["status_label"] = base.STATUS_LABELS[base.STATUS_UNSUPPORTED]
            last["error"] = note
            last["platform_label"] = label
            last["login_required"] = False
    return last


def resolve_all(targets, opts=None):
    """Batch probe with per-target failure isolation (order preserved)."""
    out = []
    for t in targets:
        try:
            out.append(resolve(t, opts))
        except Exception as exc:     # noqa: BLE001 - last-resort shield
            out.append(base.media_info(
                platform="unknown", platform_label="未识别", adapter="none",
                source_type=detect_kind(t), status=base.STATUS_ERROR,
                error=base.redact("%s: %s" % (type(exc).__name__, exc))))
    return out


def list_platforms(available_only=False):
    out = []
    for row in PLATFORMS:
        entry = dict(row)
        module_name = dict((p, m) for p, m, _ in ADAPTERS).get(row["adapter"])
        if module_name:
            try:
                load_module(module_name)
                entry["adapter_installed"] = True
            except Exception:
                entry["adapter_installed"] = False
        else:
            entry["adapter_installed"] = False
        if available_only and not entry["adapter_installed"]:
            continue
        out.append(entry)
    return out

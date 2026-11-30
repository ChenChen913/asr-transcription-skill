# -*- coding: utf-8 -*-
"""央视频 (yangshipin) - the one platform kept from video-digest, on purpose.

央视频 has no yt-dlp extractor, and its API needs a signed cKey, so this is the
custom parser worth maintaining. The algorithm is a faithful port of ysp.js:

  short link -> m.yangshipin.cn/video?vid=... -> playvv.yangshipin.cn/playvinfo
  cKey = "--01" + AES-128-CBC(fixed key/iv, "|" + signed32(hash) + plain)

Two details in that sentence are load-bearing:
  * the hash must be a SIGNED 32-bit int (writing it unsigned makes the API reply
    em=85, exem=-12), hence the manual two's-complement wrap in hash32();
  * node's cipher padded the plaintext, so PKCS#7 padding is included. A test
    vector for ckey() is pinned in tests/run_stream_unit.py.

央视频 is NOT 央视网: different products, different APIs (see cctv_adapter.py).
Conflating them was a real mistake in the old documentation.
"""
import json
import re
import time
import urllib.parse

from . import base, crypto, hls, net

PLATFORM = "yangshipin"
LABEL = "央视频"
ADAPTER_ID = "yangshipin"

APPVER = "1.2.3"
PLATFORM_ID = "4330701"
GUID = "l29u6mj9_e5kopm32to5"
KEY_HEX = "4E2918885FD98109869D14E0231A0BF4"
IV_HEX = "16B17E519DDD0CE5B79D7A63A4DD801C"
PLAYINFO = "https://playvv.yangshipin.cn/playvinfo"
PLAY_REFERER = "https://m.yangshipin.cn/"
DEFNS = ("fhd", "shd", "hd")

VID_RE = re.compile(r"[?&](?:vid|vpid)=([0-9A-Za-z_-]+)")
CID_RE = re.compile(r"[?&]cid=([0-9A-Za-z_-]+)")
REFRESH_RE = re.compile(r"URL='([^']+)'", re.I)


def matches(target):
    if not isinstance(target, str):
        return False
    host = net.host_of(target)
    return host.endswith("yangshipin.cn") or host.endswith("yspapp.cn")


def hash32(text):
    """JS 'q = (q << 5) - q + code; q |= 0' - signed 32-bit, wrap by hand."""
    q = 0
    for ch in text:
        q = ((q << 5) - q + ord(ch)) & 0xFFFFFFFF
        if q >= 0x80000000:
            q -= 0x100000000
    return q


def ckey(vid, tm, app_ver=APPVER, guid=GUID, platform=PLATFORM_ID):
    plain = ("|%s|%s|mg3c3b04ba|%s|%s|%s|https://w.yangshipin.cn/"
             "|mozilla/5.0 (windows nt ||Mozilla|Netscape|Win32|"
             % (vid, tm, app_ver, guid, platform))
    payload = "|%d" % hash32(plain) + plain
    return "--01" + crypto.encrypt_cbc_hex_upper(KEY_HEX, IV_HEX, payload)


def parse_ids(url):
    vid = VID_RE.search(url or "")
    cid = CID_RE.search(url or "")
    return (vid.group(1) if vid else None, cid.group(1) if cid else None)


def resolve_vid(url, opts=None, depth=0):
    """Follow the short-link redirect / meta refresh until a vid appears."""
    vid, cid = parse_ids(url)
    if vid:
        return vid, cid
    if depth > 3:
        raise RuntimeError("短链跳转超过 3 层仍未找到 vid")
    page = net.get_text(url, headers={"User-Agent": net.MOBILE_UA},
                        timeout=(opts or {}).get("timeout", net.DEFAULT_TIMEOUT))
    m = REFRESH_RE.search(page)
    if m:
        return resolve_vid(net.urljoin(url, m.group(1)), opts, depth + 1)
    m = VID_RE.search(page)
    if m:
        c = CID_RE.search(page)
        return m.group(1), (c.group(1) if c else None)
    raise RuntimeError("未能从链接中找到 vid")


def playinfo(vid, defn="fhd", opts=None):
    opts = opts or {}
    tm = str(int(time.time()))
    params = {
        "guid": GUID, "platform": PLATFORM_ID, "vid": vid, "defn": defn,
        "charge": "0", "defaultfmt": "auto", "otype": "json", "defnpayver": "1",
        "appVer": APPVER, "sphttps": "1", "sphls": "1", "spwm": "4", "dtype": "3",
        "defsrc": "2", "encryptVer": "8.1", "sdtfrom": PLATFORM_ID,
        "cKey": ckey(vid, tm), "flowid": GUID,
    }
    url = PLAYINFO + "?" + urllib.parse.urlencode(params, safe="")
    text = net.get_text(url, headers={"User-Agent": net.MOBILE_UA,
                                      "Referer": PLAY_REFERER},
                        timeout=opts.get("timeout", net.DEFAULT_TIMEOUT))
    try:
        data = json.loads(net.strip_jsonp(text))
    except ValueError:
        raise RuntimeError("playvinfo 返回非 JSON（可能被风控拦截）")
    if str(data.get("s")) != "o":
        raise RuntimeError("playvinfo 失败 em=%s exem=%s"
                           % (data.get("em"), data.get("exem")))
    return data


def _pick_source(vi):
    for item in (vi.get("ul") or {}).get("ui") or []:
        base_dir = item.get("url") or ""
        pt = ((item.get("hls") or {}).get("pt")) or ""
        if base_dir:
            return base_dir + pt, base_dir
    return None, None


def probe(target, opts=None):
    opts = opts or {}
    vid, cid = resolve_vid(target, opts)
    defn = (opts.get("defn") or "fhd").lower()
    if defn not in DEFNS:
        defn = "fhd"
    data = playinfo(vid, defn, opts)
    vis = ((data.get("vl") or {}).get("vi")) or []
    if not vis:
        return base.media_info(platform=PLATFORM, platform_label=LABEL,
                               adapter=ADAPTER_ID, source_type=base.SOURCE_URL,
                               url=target, media_id=vid,
                               status=base.STATUS_ERROR,
                               error="playvinfo 未返回播放信息（可能仅会员可见）")
    vi = vis[0]
    m3u8, base_dir = _pick_source(vi)
    warnings = []
    if not m3u8:
        return base.media_info(platform=PLATFORM, platform_label=LABEL,
                               adapter=ADAPTER_ID, source_type=base.SOURCE_URL,
                               url=target, media_id=vid, title=vi.get("ti"),
                               duration=vi.get("td"),
                               status=base.STATUS_PARTIAL,
                               error="未取到 m3u8 地址（可能需要登录或换清晰度）")
    playlist = {"type": "hls", "url": m3u8, "base": base_dir,
                "defn": data.get("defn") or defn}
    variants, segs, duration = [], 0, vi.get("td")
    if not opts.get("no_network"):
        try:
            text = net.get_text(m3u8, headers={"User-Agent": net.MOBILE_UA},
                                timeout=opts.get("timeout", net.DEFAULT_TIMEOUT))
            parsed = hls.parse_m3u8(text, m3u8)
            segs = len(parsed.get("segments") or [])
            variants = parsed.get("variants") or []
            if parsed.get("duration"):
                duration = parsed.get("duration")
            playlist.update({"segment_count": segs,
                             "master": hls.is_master(parsed),
                             "encrypted": parsed.get("encrypted"),
                             "duration": parsed.get("duration")})
            warnings.extend(parsed.get("warnings") or [])
            if not parsed.get("endlist"):
                warnings.append("播放列表没有 EXT-X-ENDLIST（直播/事件流），时长可能不完整")
        except Exception as exc:     # noqa: BLE001 - metadata is best-effort
            warnings.append("m3u8 解析失败（不影响按需取流）: %s"
                            % base.redact(str(exc), 160))
    return base.media_info(
        platform=PLATFORM, platform_label=LABEL, adapter=ADAPTER_ID,
        source_type=base.SOURCE_URL, url=target, media_id=vid,
        title=vi.get("ti"), author=None, published=None, duration=duration,
        thumbnail=None,
        formats=[{"format_id": playlist["defn"], "ext": "m3u8",
                  "protocol": "hls", "width": vi.get("vw"),
                  "height": vi.get("vh"), "fps": vi.get("fps"),
                  "tbr": vi.get("br"), "note": "央视频"}],
        video_streams=[{"format_id": playlist["defn"], "codec": None,
                        "width": vi.get("vw"), "height": vi.get("vh"),
                        "fps": vi.get("fps"), "bitrate": vi.get("br"),
                        "protocol": "hls", "url": m3u8}],
        audio_streams=[], subtitles=[],
        status=base.STATUS_OK, warnings=warnings, playlist=playlist,
        extra={"cid": cid, "defn": playlist["defn"],
               "bytes": vi.get("fs"), "segment_count": segs,
               "variants": variants,
               "api": "playvv.yangshipin.cn/playvinfo"},
    )

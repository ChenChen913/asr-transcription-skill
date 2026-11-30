# -*- coding: utf-8 -*-
"""Local media files: the original, always-available input path.

ffprobe is the only source of truth here. Anything it cannot read is reported as
an error with ffprobe's own words, because "video not found" from a platform
adapter and "this file is not decodable" are different problems and must not be
confused.
"""
import os

from . import base, net, tools

PLATFORM = "local"
LABEL = "本地文件"
ADAPTER_ID = "local"

MEDIA_EXTS = {
    ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma", ".amr",
    ".mp4", ".mkv", ".mov", ".avi", ".flv", ".webm", ".ts", ".m4v", ".3gp",
    ".mpg", ".mpeg", ".m2ts", ".wmv", ".rmvb", ".mts",
}
SUB_EXTS = {".srt", ".vtt", ".ass", ".ssa", ".sub"}


def _clean(target):
    return (target or "").strip().strip('"').strip("'")


def matches(target):
    if not isinstance(target, str) or net.looks_like_url(target):
        return False
    p = _clean(target)
    if not os.path.isfile(p):
        return False
    ext = os.path.splitext(p)[1].lower()
    return ext in MEDIA_EXTS or ext in SUB_EXTS


def _fps(value):
    if not value or "/" not in str(value):
        try:
            return round(float(value), 3)
        except (TypeError, ValueError):
            return None
    num, _, den = str(value).partition("/")
    try:
        return round(float(num) / float(den), 3) if float(den) else None
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _num(value, cast=float):
    try:
        return cast(value)
    except (TypeError, ValueError):
        return None


def probe(target, opts=None):
    opts = opts or {}
    path = os.path.abspath(_clean(target))
    if not os.path.exists(path):
        return base.media_info(platform=PLATFORM, platform_label=LABEL,
                               adapter=ADAPTER_ID, source_type=base.SOURCE_LOCAL,
                               status=base.STATUS_ERROR,
                               error="文件不存在: %s" % path)
    ext = os.path.splitext(path)[1].lower()
    if os.path.isdir(path):
        return base.media_info(platform=PLATFORM, platform_label=LABEL,
                               adapter=ADAPTER_ID, source_type=base.SOURCE_LOCAL,
                               status=base.STATUS_UNSUPPORTED,
                               error="目录请交给 batch_transcribe.py --input 批处理")
    if ext in SUB_EXTS:
        return base.media_info(
            platform=PLATFORM, platform_label=LABEL, adapter=ADAPTER_ID,
            source_type=base.SOURCE_LOCAL, title=os.path.basename(path),
            status=base.STATUS_UNSUPPORTED,
            error="这是字幕文件：用 extract_subs.py 直接读取，不必转写")

    warnings = []
    try:
        meta = tools.ffprobe_json(path, opts.get("ffprobe"), timeout=60)
    except tools.ToolError as exc:
        return base.media_info(platform=PLATFORM, platform_label=LABEL,
                               adapter=ADAPTER_ID, source_type=base.SOURCE_LOCAL,
                               title=os.path.basename(path),
                               status=base.STATUS_ERROR, error=base.redact(str(exc)))
    fmt = meta.get("format") or {}
    streams = meta.get("streams") or []
    duration = _num(fmt.get("duration"))
    video_streams, audio_streams, subtitles = [], [], []
    for st in streams:
        kind = st.get("codec_type")
        tags = st.get("tags") or {}
        if kind == "video":
            video_streams.append({
                "index": st.get("index"), "codec": st.get("codec_name"),
                "width": _num(st.get("width"), int),
                "height": _num(st.get("height"), int),
                "fps": _fps(st.get("r_frame_rate")),
                "bitrate": _num(st.get("bit_rate"), int),
                "language": tags.get("language"),
                "note": st.get("codec_long_name"),
            })
        elif kind == "audio":
            audio_streams.append({
                "index": st.get("index"), "codec": st.get("codec_name"),
                "channels": _num(st.get("channels"), int),
                "sample_rate": _num(st.get("sample_rate"), int),
                "bitrate": _num(st.get("bit_rate"), int),
                "language": tags.get("language"),
                "note": tags.get("title"),
            })
        elif kind == "subtitle":
            subtitles.append({
                "index": st.get("index"), "codec": st.get("codec_name"),
                "language": tags.get("language"), "title": tags.get("title"),
                "kind": "embedded", "path": None, "url": None,
            })
    stem = os.path.splitext(path)[0]
    for sext in sorted(SUB_EXTS):
        side = stem + sext
        if os.path.isfile(side):
            subtitles.append({"index": None, "codec": sext.lstrip("."),
                              "language": None, "title": os.path.basename(side),
                              "kind": "sidecar", "path": side, "url": None})
    if duration is None:
        warnings.append("ffprobe 未给出时长，下游按需实际解码计算")
    if not video_streams and not audio_streams:
        warnings.append("未发现音视频流，可能不是媒体文件")
    status = base.STATUS_OK if (video_streams or audio_streams) else base.STATUS_PARTIAL
    return base.media_info(
        platform=PLATFORM, platform_label=LABEL, adapter=ADAPTER_ID,
        source_type=base.SOURCE_LOCAL, url=None, title=os.path.basename(path),
        media_id=None, duration=duration, thumbnail=None,
        formats=[{"format_id": "local", "ext": ext.lstrip("."),
                  "protocol": "file",
                  "note": fmt.get("format_long_name") or fmt.get("format_name"),
                  "size": _num(fmt.get("size"), int),
                  "bitrate": _num(fmt.get("bit_rate"), int)}],
        video_streams=video_streams, audio_streams=audio_streams,
        subtitles=subtitles, status=status, warnings=warnings,
        playlist={"type": "file", "url": path},
        extra={"path": path, "size_bytes": _num(fmt.get("size"), int),
               "container": fmt.get("format_name"),
               "duration_source": "ffprobe format.duration" if duration else None},
    )

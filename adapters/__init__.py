# -*- coding: utf-8 -*-
"""Platform adapters: turn a URL or a local path into one MediaInfo dict.

The layers above this package (scripts/probe_media.py, media_stream.py,
frame_grab.py, online_transcribe.py, video_digest.py) never talk to a platform
directly; they go through registry.resolve(). Adding a platform means adding one
module with NAME/matches()/probe() - never touching the ASR core.
"""
from . import base, crypto, hls, net, registry

__all__ = ["base", "crypto", "hls", "net", "registry",
           "resolve", "resolve_all", "list_platforms"]

resolve = registry.resolve
resolve_all = registry.resolve_all
list_platforms = registry.list_platforms

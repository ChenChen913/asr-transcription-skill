# -*- coding: utf-8 -*-
"""External tool discovery and safe subprocess calls (ffmpeg / ffprobe).

Windows-specific detail that has bitten this project before: spawning ffmpeg
without CREATE_NO_WINDOW flashes a console window, and a missing ffprobe binary
raises FileNotFoundError deep inside a run. Both are handled here once.

Nothing in this module deletes or modifies anything: it only runs read-only
probes and media conversions whose output path the caller owns.
"""
import json
import os
import shutil
import subprocess
import sys

CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class ToolError(Exception):
    def __init__(self, tool, message, stderr_tail=""):
        self.tool, self.stderr = tool, stderr_tail
        Exception.__init__(self, "%s: %s" % (tool, message))


def find_tool(name, explicit=None, env_var=None):
    """explicit arg > env var > PATH > None. Never guesses install locations."""
    if explicit:
        return explicit
    if env_var:
        v = os.environ.get(env_var)
        if v and os.path.isfile(v):
            return v
    return shutil.which(name)


def find_ffmpeg(explicit=None):
    return find_tool("ffmpeg", explicit, "FFMPEG")


def find_ffprobe(explicit=None):
    p = find_tool("ffprobe", explicit, "FFPROBE")
    if p:
        return p
    ff = find_ffmpeg()
    if ff:
        cand = os.path.join(os.path.dirname(ff),
                            "ffprobe.exe" if os.name == "nt" else "ffprobe")
        if os.path.isfile(cand):
            return cand
    return None


def run(cmd, timeout=120, input_bytes=None, cwd=None):
    """Run a command, capture output, never print it. Bytes out, tail on error."""
    try:
        proc = subprocess.run(cmd, input=input_bytes, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=timeout, cwd=cwd,
                              creationflags=CREATE_NO_WINDOW)
    except FileNotFoundError:
        raise ToolError(cmd[0], "not found (install it or pass the full path)")
    except subprocess.TimeoutExpired:
        raise ToolError(cmd[0], "timed out after %ss" % timeout)
    if proc.returncode != 0:
        tail = proc.stderr.decode("utf-8", "replace")[-800:].strip()
        raise ToolError(cmd[0], "exit %s: %s" % (proc.returncode, tail), tail)
    return proc.stdout


def run_both(cmd, timeout=120, cwd=None):
    """Like run() but returns (stdout, stderr) on success.

    Scene detection needs ffmpeg's showinfo timestamps, which live on stderr;
    discarding them would force a second pass over the same frames.
    """
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=timeout, cwd=cwd,
                              creationflags=CREATE_NO_WINDOW)
    except FileNotFoundError:
        raise ToolError(cmd[0], "not found (install it or pass the full path)")
    except subprocess.TimeoutExpired:
        raise ToolError(cmd[0], "timed out after %ss" % timeout)
    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    if proc.returncode != 0:
        raise ToolError(cmd[0], "exit %s: %s" % (proc.returncode, err[-800:].strip()),
                        err[-800:])
    return out, err


def ffprobe_json(path, ffprobe=None, timeout=60, extra=None):
    """ffprobe -show_streams -show_format. local path or URL alike."""
    exe = ffprobe or find_ffprobe()
    if not exe:
        raise ToolError("ffprobe", "not found (install ffmpeg, or pass --ffprobe)")
    cmd = [exe, "-v", "error", "-print_format", "json",
           "-show_format", "-show_streams"]
    cmd += list(extra or [])
    cmd += [path]
    out = run(cmd, timeout=timeout)
    try:
        return json.loads(out.decode("utf-8", "replace") or "{}")
    except ValueError:
        raise ToolError("ffprobe", "returned non-JSON output")

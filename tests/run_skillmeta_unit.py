# -*- coding: utf-8 -*-
"""Offline guard for the SKILL.md frontmatter.

Why this exists: the skill loader parses SKILL.md's YAML header before it ever
reads a line of prose. A plain (unquoted) `description:` value that contains
": " is not a scalar to a YAML parser - it is a nested mapping, and the whole
file fails with "mapping values are not allowed in this context". The skill
then silently does not show up at all, which is the hardest kind of failure
for a user to diagnose (see PR #1 / docs/实测报告_20261130_新闻周刊.md §四.5).

The check is deliberately zero-dependency (no PyYAML): it re-implements the
one rule that matters for `key: value` lines. If PyYAML happens to be
installed, the real parser is run as well.

Run: python tests/run_skillmeta_unit.py
"""
import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SKILL = os.path.join(ROOT, "SKILL.md")

PASS = 0
FAILS = []


def check(cond, msg):
    global PASS
    if cond:
        PASS += 1
    else:
        FAILS.append(msg)


def eq(got, want, label):
    check(got == want, "%s\n    got:  %r\n    want: %r" % (label, got, want))


# Values longer than this are rejected by some skill loaders (1024 chars).
MAX_DESCRIPTION = 1024
ALLOWED_KEYS = {"name", "description", "license", "metadata", "allowed-tools",
                "agent_created"}


def split_frontmatter(text):
    """Return (lines, error). Only the leading `---` block is frontmatter."""
    if not text.startswith("---"):
        return None, "file does not start with '---'"
    # Normalise newlines so CRLF checkouts parse the same way.
    body = text.replace("\r\n", "\n").replace("\r", "\n")
    if not body.startswith("---\n"):
        return None, "no newline after the opening '---'"
    parts = body[3:].split("\n---", 1)   # the next '---' line closes the block
    if len(parts) < 2:
        return None, "closing '---' not found"
    block = parts[0]
    return block.split("\n"), None


def check_value(key, raw):
    """Return a list of problems with one `key: value` line (raw = value text)."""
    problems = []
    if "\t" in raw:
        problems.append("%s: tab character in value" % key)
    if raw == "":
        problems.append("%s: empty value" % key)
        return problems
    if raw[0] in "\"'":
        q = raw[0]
        if len(raw) < 2 or raw[-1] != q:
            problems.append("%s: quoted value is not closed" % key)
        elif q in raw[1:-1].replace("\\" + q, ""):
            problems.append("%s: unescaped %s inside quoted value" % (key, q))
        return problems
    # Plain scalar: ": " starts a mapping, " #" starts a comment.
    if ": " in raw or raw.endswith(":"):
        problems.append("%s: plain value contains ': ' - quote the value" % key)
    if " #" in raw:
        problems.append("%s: plain value contains ' #' - quote the value" % key)
    return problems


def validate(text):
    """Return (meta, problems). meta maps key -> unquoted value."""
    lines, err = split_frontmatter(text)
    if err:
        return {}, [err]
    meta, problems = {}, []
    for i, line in enumerate(lines, 1):
        if not line.strip():
            continue
        m = re.match(r"^([A-Za-z][A-Za-z0-9_-]*):(.*)$", line)
        if not m:
            problems.append("line %d: not a `key: value` line: %r" % (i, line[:60]))
            continue
        key, raw = m.group(1), m.group(2).strip()
        problems.extend(check_value(key, raw))
        meta[key] = raw[1:-1] if raw[:1] in "\"'" and raw[-1:] == raw[:1] else raw
    for key in meta:
        if key not in ALLOWED_KEYS:
            problems.append("unexpected key: %s" % key)
    return meta, problems


def test_validator_catches_the_real_failure():
    """The validator must reproduce the exact bug from PR #1."""
    bad = "---\nname: x\ndescription: Also use it for online video links: resolving a URL\n---\n"
    meta, problems = validate(bad)
    check(any(": " in p for p in problems),
          "unquoted ': ' inside description must be reported")
    check("description" in meta, "key is still recognised on failure")

    good = "---\nname: x\ndescription: \"Also use it for online video links: resolving a URL\"\n---\n"
    _meta, problems = validate(good)
    eq(problems, [], "quoted value with ': ' is accepted")

    _meta, problems = validate("---\nname: x\ndescription: \"unterminated\n---\n")
    check(any("not closed" in p for p in problems), "unterminated quote reported")

    _meta, problems = validate("---\nname: x\ndescription: \"abc\" trailing\n---\n")
    check(any("not closed" in p for p in problems), "quote followed by trailing text reported")

    _meta, problems = validate("---\nname: x\ndescription: a # comment\n---\n")
    check(any("#" in p for p in problems), "plain value with ' #' reported")

    _meta, problems = validate("no frontmatter here\n")
    check(problems and "start" in problems[0], "missing opening '---' reported")

    meta, problems = validate("---\r\nname: x\r\ndescription: \"ok: yes\"\r\n---\r\n")
    eq(problems, [], "CRLF frontmatter parses")
    eq(meta["description"], "ok: yes", "quotes are stripped from the value")


def test_skill_md():
    with io.open(SKILL, encoding="utf-8") as fh:
        text = fh.read()
    meta, problems = validate(text)
    eq(problems, [], "SKILL.md frontmatter is valid for a YAML loader")
    check(meta.get("name") == "asr-transcription", "name is asr-transcription")
    desc = meta.get("description", "")
    check(len(desc) > 0, "description is not empty")
    check(len(desc) <= MAX_DESCRIPTION,
          "description is %d chars, loaders cap it at %d" % (len(desc), MAX_DESCRIPTION))
    for word in ("转写", "Whisper", "m3u8", "OCR"):
        check(word in desc, "description mentions %s" % word)
    # The body must still be there and the file must stay lean.
    body = text.replace("\r\n", "\n")
    check("# 音视频转写成可读文稿" in body, "H1 title still present")
    check(body.count("\n") <= 200, "SKILL.md stays under 200 lines")
    import yaml  # optional: the real parser when available
    fm = body[3:].split("\n---", 1)[0]
    try:
        data = yaml.safe_load(fm)
    except Exception as exc:  # the real loader would reject the file here
        check(False, "PyYAML rejects the frontmatter: %s" % str(exc).splitlines()[0])
        return
    eq(sorted(data), sorted(meta), "PyYAML sees the same keys as the zero-dependency check")
    eq(data["description"], desc, "PyYAML returns the same description text")


if __name__ == "__main__":
    test_validator_catches_the_real_failure()
    test_skill_md()
    if FAILS:
        print("run_skillmeta_unit: %d checks passed, %d FAILED" % (PASS, len(FAILS)))
        for f in FAILS:
            print("FAIL:", f)
        sys.exit(1)
    print("%d assertions, 0 failures. SKILL.md frontmatter is loadable; "
          "no PyYAML required (used only if installed)." % PASS)

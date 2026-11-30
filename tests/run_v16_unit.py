# -*- coding: utf-8 -*-
"""Unit tests for the v1.6 changes (no network, no model, ffmpeg optional).

Covers what docs/实测报告_20261130_新闻周刊.md asked for:
  text_norm        traditional->simplified + rule punctuation + the auto gate
  transcribe       CPU default beam, --vocab, --punct, URL/video input plumbing
  extract_subs     http(s) links through adapters -> ffprobe with headers
  check_env        real ffmpeg/ffprobe tone probe, CPU-only silence
  cleanup          dry-run default, refusals, only listed items removed

Run: python tests/run_v16_unit.py
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, ROOT)

import check_env as ce         # noqa: E402
import cleanup as cu           # noqa: E402
import extract_subs as es      # noqa: E402
import media_stream as ms      # noqa: E402
import text_norm as tn         # noqa: E402
import transcribe as tr        # noqa: E402

checks = [0]
failures = []


def ok(cond, label):
    checks[0] += 1
    if not cond:
        failures.append(label)


def run_py(args, cwd=None):
    # encoding is explicit: these scripts print Chinese, and CI's Windows
    # runner decodes pipes as cp1252. With text=True and no encoding the
    # reader thread dies on UnicodeDecodeError and stdout comes back None.
    r = subprocess.run([sys.executable] + args, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120,
                       cwd=cwd or ROOT,
                       env=dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8"))
    return r.returncode, r.stdout or "", r.stderr or ""


def make_wav(path, seconds=1.0):
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * int(16000 * seconds))


class FakeSeg:
    def __init__(self, s, e, t):
        self.start, self.end, self.text = s, e, t


class FakeInfo:
    language = "zh"
    duration = 3.0


def fake_model_dir(tmp):
    d = os.path.join(tmp, "model")
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "model.bin"), "wb").write(b"x")
    return d


def run_main(argv, segments):
    def build(model_dir, device, compute, threads):
        return object()

    def infer(model, wav, a, prompt):
        return [FakeSeg(*s) for s in segments], FakeInfo()

    tr.build_model = build
    tr.transcribe = infer
    old_argv = sys.argv
    sys.argv = ["transcribe.py"] + argv
    code = 0
    try:
        with contextlib.redirect_stderr(io.StringIO()), \
                contextlib.redirect_stdout(io.StringIO()):
            tr.main()
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else 1
    finally:
        sys.argv = old_argv
    return code


# ------------------------------------------------------------------ text_norm
def case_text_norm():
    s, n = tn.to_simplified("觀眾朋友大家好這個節目")
    ok(s == "观众朋友大家好这个节目" and n == 5, "t2s: 觀眾/這/個/節 -> simplified (%s, %d)" % (s, n))
    ok(tn.to_simplified("赣州干州")[0] == "赣州干州", "t2s: simplified text untouched")
    ok(tn.to_simplified("hello 世界")[0] == "hello 世界", "t2s: mixed text untouched")
    ok(not any(s in tn.T2S for s in tn.T2S.values()), "t2s: no simplified char is also a key")
    ok(len(tn.T2S) >= 600, "t2s: table size %d" % len(tn.T2S))

    p, commas = tn.punctuate("今天我们聊一下这个话题然后看看结果如何")
    ok(p.endswith("？"), "punct: question tail -> ？ (%s)" % p)
    ok(commas == 1 and "，然后" in p, "punct: comma before 然后 (%s)" % commas)
    p2, c2 = tn.punctuate("最后一点很重要")
    ok(c2 == 0 and "，" not in p2, "punct: no comma before ambiguous 最后")
    p3, _ = tn.punctuate("好的。")
    ok(p3 == "好的。", "punct: existing terminal mark kept")
    ok(tn.needs_punctuation("今天我们聊一下这个话题然后看看结果如何"), "needs_punct: raw text")
    ok(not tn.needs_punctuation("好，好的。"), "needs_punct: punctuated text")

    items = [{"s": 0, "e": 2, "t": "觀眾朋友大家好"},
             {"s": 2, "e": 4, "t": "今天我們聊一下這個話題然後看看結果如何"}]
    exp_t2s = tn.to_simplified(items[0]["t"])[1] + tn.to_simplified(items[1]["t"])[1]
    rep = tn.normalize_items(items, "zh")
    ok(rep["punct"] == "rule" and rep["applied"], "normalize auto: rule applied on raw text %s" % rep)
    ok(items[0]["t"] == "观众朋友大家好。" , "normalize auto: t2s + 。 (%s)" % items[0]["t"])
    ok(items[1]["t"].endswith("？") and "，然后" in items[1]["t"], "normalize auto: second (%s)" % items[1]["t"])
    ok(exp_t2s >= 5 and rep["simplified_chars"] == exp_t2s,
       "normalize auto: simplified_chars=%s (expected %d)" % (rep["simplified_chars"], exp_t2s))
    ok(rep["commas_added"] == 1, "normalize auto: commas_added=%s" % rep["commas_added"])

    items2 = [{"s": 0, "e": 2, "t": "正常文本，用于校验。"}]
    rep2 = tn.normalize_items(items2, "zh")
    ok(rep2["punct"] == "none" and items2[0]["t"] == "正常文本，用于校验。", "normalize auto: punctuated text untouched")
    items3 = [{"s": 0, "e": 2, "t": "正常文本，用于校验。"}]
    rep3 = tn.normalize_items(items3, "zh", punct="rule")
    ok(rep3["punct"] == "rule" and items3[0]["t"] == "正常文本，用于校验。", "normalize rule: forced, text unchanged")
    items4 = [{"s": 0, "e": 2, "t": "觀眾朋友大家好"}]
    rep4 = tn.normalize_items(items4, "zh", punct="off")
    ok(rep4["punct"] == "none" and items4[0]["t"] == "观众朋友大家好", "normalize off: only t2s")
    items5 = [{"s": 0, "e": 2, "t": "觀眾朋友大家好"}]
    rep5 = tn.normalize_items(items5, "zh", simplified=False)
    ok(items5[0]["t"] == "觀眾朋友大家好。" and rep5["simplified_chars"] == 0, "normalize: simplified=False keeps 繁体")
    items6 = [{"s": 0, "e": 2, "t": "hello world"}]
    rep6 = tn.normalize_items(items6, "en")
    ok(rep6["punct"] == "none" and items6[0]["t"] == "hello world", "normalize: non-zh untouched")
    ok("模型输出无标点" in tn.note({"punct": "rule", "raw_punct_per_100": 0}),
       "note: raw wording")
    ok("强制开启" in tn.note({"punct": "rule", "raw_punct_per_100": 12.5}),
       "note: forced wording")
    ok(tn.note({}) == "", "note: empty")


# ------------------------------------------------------------------ transcribe
def case_transcribe(tmp):
    ok(tr.resolve_beam_size(None, "cpu") == (1, "cpu-default"), "beam: cpu default 1")
    ok(tr.resolve_beam_size(None, "cuda") == (5, "gpu-default"), "beam: gpu default 5")
    ok(tr.resolve_beam_size(3, "cpu") == (3, "explicit"), "beam: explicit wins")

    vocab = os.path.join(tmp, "vocab.txt")
    with open(vocab, "w", encoding="utf-8-sig") as fh:
        fh.write("# comment\n赣州, 干州\n新闻周刊、赣州\n\n")
    terms = tr.load_vocab(vocab)
    ok(terms == ["赣州", "干州", "新闻周刊"], "vocab: parse/dedupe/comment (%s)" % terms)
    ns = type("NS", (), {})()
    ns.vocab, ns.no_prompt = vocab, False
    prompt, info = tr.build_prompt(ns)
    ok("专有名词：赣州、干州、新闻周刊。" in prompt and info == {"file": "vocab.txt", "terms": 3},
       "vocab: injected into prompt %s" % info)
    ns.no_prompt = True
    prompt2, _ = tr.build_prompt(ns)
    ok(prompt2 == "专有名词：赣州、干州、新闻周刊。", "vocab: --no-prompt keeps only glossary")
    ns.vocab = None
    ok(tr.build_prompt(ns)[1] == {"file": None, "terms": 0}, "vocab: none")
    empty = os.path.join(tmp, "empty.txt")
    open(empty, "w").write("# nothing\n")
    ns.vocab, ns.no_prompt = empty, False
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            tr.build_prompt(ns)
        ok(False, "vocab: empty file exits 2")
    except SystemExit as e:
        ok(e.code == 2, "vocab: empty file exits 2 (%s)" % e.code)
    big = os.path.join(tmp, "big.txt")
    open(big, "w", encoding="utf-8").write("\n".join("词%d" % i for i in range(500)))
    ok(len(tr.load_vocab(big)) == tr.MAX_VOCAB_TERMS, "vocab: capped at %d" % tr.MAX_VOCAB_TERMS)

    # input: wav
    wav = os.path.join(tmp, "a.wav")
    make_wav(wav)
    ns2 = type("NS", (), {})()
    ns2.wav, ns2.ffmpeg = wav, "ffmpeg"
    w, block, td = tr.prepare_input(ns2)
    ok(w == wav and block == {"kind": "wav"} and td is None, "input: wav passthrough")

    # input: local video decoded through media_stream (real ffmpeg)
    mp4 = os.path.join(tmp, "a.mp4")
    have_ff = shutil.which("ffmpeg") is not None
    if have_ff:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                        "sine=frequency=440:duration=1", mp4], check=True,
                       capture_output=True, timeout=60)
        ns2.wav = mp4
        w, block, td = tr.prepare_input(ns2)
        ok(block["kind"] == "decoded" and block["source"] == "a.mp4" and os.path.isfile(w),
           "input: mp4 decoded to wav (%s)" % block)
        ok(td and os.path.basename(td).startswith("asr_input_"), "input: temp dir named asr_input_*")
        ok(os.path.getsize(w) > 16000, "input: decoded wav not empty")
        shutil.rmtree(td, ignore_errors=True)
    ns2.wav = os.path.join(tmp, "missing.mp4")
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            tr.prepare_input(ns2)
        ok(False, "input: missing file exits 2")
    except SystemExit as e:
        ok(e.code == 2, "input: missing file exits 2")

    # input: URL through mocked media_stream
    url = "https://example.com/watch?v=1"
    info = {"platform": "web", "platform_label": "web", "status": "ok", "usable": True,
            "duration": 120.0, "title": "T", "playlist": {"type": "hls", "url": "https://cdn/x.m3u8"}}
    calls = {}

    def fake_probe(target, opts=None):
        calls["probe"] = target
        return dict(info)

    def fake_fetch(inf, start, end, out_wav, opts=None):
        calls["fetch"] = (start, end)
        make_wav(out_wav, 1.0)
        return {"method": "hls", "warnings": [], "timeline": {"reliable": False, "incomplete": False}}

    old_probe, old_fetch = ms.probe, ms.fetch_audio
    ms.probe, ms.fetch_audio = fake_probe, fake_fetch
    try:
        ns3 = type("NS", (), {})()
        ns3.wav, ns3.ffmpeg, ns3.cookies, ns3.cookies_from_browser = url, "ffmpeg", None, None
        w, block, td = tr.prepare_input(ns3)
        ok(calls.get("probe") == url and block["kind"] == "url", "input: url probed (%s)" % block.get("kind"))
        ok(block["platform"] == "web" and block["source_duration"] == 120.0, "input: url block fields")
        ok(tr.timeline_verdict(block)[0] == "needs_review", "input: unreliable timeline -> needs_review")
        shutil.rmtree(td, ignore_errors=True)
        info["duration"] = ms.MAX_WINDOW_SECONDS + 10
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                tr.prepare_input(ns3)
            ok(False, "input: over-limit exits 2")
        except SystemExit as e:
            ok(e.code == 2, "input: over-limit exits 2 (%s)" % e.code)
        info["duration"] = 120.0
        info["usable"] = False
        info["status"] = "needs_cookie"
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                tr.prepare_input(ns3)
            ok(False, "input: unusable link exits 2")
        except SystemExit as e:
            ok(e.code == 2, "input: unusable link exits 2 (%s)" % e.code)
    finally:
        ms.probe, ms.fetch_audio = old_probe, old_fetch
    ok(tr.timeline_verdict({"kind": "wav"}) == ("completed", []), "timeline: wav -> completed")
    ok(tr.timeline_verdict({"kind": "url", "timeline": {"incomplete": True,
                                                          "missing_intervals": [[0, 2]]}})[0] == "partial",
       "timeline: incomplete -> partial")

    # main(): CPU default beam + text_norm + input keys in JSON; fallback beam
    model = fake_model_dir(tmp)
    out = os.path.join(tmp, "cpu.json")
    code = run_main(["--wav", wav, "--model", model, "--out", out, "--device", "cpu",
                     "--punct", "rule"],
                    [(0.0, 1.0, "觀眾朋友大家好然後我們開始"), (1.0, 2.0, "這是第二句")])
    d = json.load(open(out, encoding="utf-8"))
    ok(code == 0 and d["params"]["beam_size"] == 1 and d["params"]["beam_size_source"] == "cpu-default",
       "main: cpu default beam recorded (%s)" % d["params"].get("beam_size_source"))
    ok(d["input"] == {"kind": "wav"}, "main: input block in JSON")
    ok(d["text_norm"]["simplified_chars"] == tn.to_simplified("觀眾朋友大家好然後我們開始這是第二句")[1]
       and d["text_norm"]["punct"] == "rule",
       "main: text_norm in JSON %s" % d["text_norm"])
    ok(d["segments"][0]["t"] == "观众朋友大家好，然后我们开始。" , "main: text normalised (%s)" % d["segments"][0]["t"])
    ok(d["segments"][1]["t"] == "这是第二句。", "main: second segment")
    md = open(os.path.splitext(out)[0] + ".md", encoding="utf-8").read()
    ok("CPU 默认档" in md and "规则补全标点" in md, "main: MD mentions CPU default + rule punctuation")

    out2 = os.path.join(tmp, "gpu.json")
    code = run_main(["--wav", wav, "--model", model, "--out", out2, "--beam-size", "7"],
                    [(0.0, 1.0, "你好。")])
    d2 = json.load(open(out2, encoding="utf-8"))
    ok(d2["params"]["beam_size"] == 7 and d2["params"]["beam_size_source"] == "explicit",
       "main: explicit beam recorded")

    out3 = os.path.join(tmp, "vocab.json")
    code = run_main(["--wav", wav, "--model", model, "--out", out3, "--device", "cpu", "--vocab", vocab],
                    [(0.0, 1.0, "你好。")])
    d3 = json.load(open(out3, encoding="utf-8"))
    ok(d3["params"]["vocab"] == {"file": "vocab.txt", "terms": 3}, "main: vocab info in JSON")
    ok("专有名词" in d3["params"]["initial_prompt"], "main: vocab in initial_prompt")

    out4 = os.path.join(tmp, "nosimp.json")
    run_main(["--wav", wav, "--model", model, "--out", out4, "--device", "cpu", "--no-simplified",
              "--punct", "off"], [(0.0, 1.0, "觀眾朋友")])
    d4 = json.load(open(out4, encoding="utf-8"))
    ok(d4["segments"][0]["t"] == "觀眾朋友" and d4["params"]["simplified"] is False,
       "main: --no-simplified keeps traditional")

    # fallback: gpu-default beam must become cpu-default on the CPU retry
    seen = {}

    def build_fail(model_dir, device, compute, threads):
        if device == "cuda":
            raise RuntimeError("cuDNN error")
        return object()

    def infer(model, wav, a, prompt):
        seen["beam"] = a.beam_size
        return [FakeSeg(0.0, 1.0, "好。")], FakeInfo()

    tr.build_model, tr.transcribe = build_fail, infer
    out5 = os.path.join(tmp, "fb.json")
    old_argv = sys.argv
    sys.argv = ["transcribe.py", "--wav", wav, "--model", model, "--out", out5]
    try:
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            tr.main()
    finally:
        sys.argv = old_argv
    d5 = json.load(open(out5, encoding="utf-8"))
    ok(d5["device"] == "cpu" and seen["beam"] == 1 and d5["params"]["beam_size_source"] == "cpu-default",
       "fallback: CPU retry uses cpu default beam (%s)" % d5["params"])

    # CLI surface
    r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "transcribe.py"), "--help"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=60,
                       env=dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8"))
    for flag in ("--beam-size", "--vocab", "--punct", "--no-simplified", "--ffmpeg",
                 "--keep-audio", "--cookies", "--cookies-from-browser"):
        ok(flag in (r.stdout or ""), "cli: transcribe --help has %s" % flag)
    for script, flags in (("online_transcribe.py", ("--vocab", "--punct", "--no-simplified", "--beam-size")),
                          ("video_digest.py", ("--vocab", "--punct", "--no-simplified", "--beam-size"))):
        r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", script), "--help"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=60,
                           env=dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8"))
        for flag in flags:
            ok(flag in (r.stdout or ""), "cli: %s --help has %s" % (script, flag))


# --------------------------------------------------------------- extract_subs
def case_extract_subs():
    def fake_probe(target, opts=None):
        if "hls" in target:
            return {"platform": "web", "status": "ok", "usable": True,
                    "playlist": {"type": "hls", "url": "https://cdn/master.m3u8",
                                 "headers": {"Referer": "https://example.com/"}}}
        if "direct" in target:
            return {"platform": "bilibili", "status": "ok", "usable": True, "title": "t",
                    "playlist": {"type": "ytdlp", "url": target},
                    "extra": {"ytdlp": {"direct_video": {
                        "url": "https://cdn/v.mp4", "http_headers": {"Referer": "https://bilibili.com/"}}}}}
        if "page" in target:
            return {"platform": "x", "status": "ok", "usable": True,
                    "playlist": {"type": "ytdlp", "url": target}}
        return {"platform": "x", "status": "needs_cookie", "usable": False, "error": "cookie"}

    old = ms.probe
    ms.probe = fake_probe
    try:
        for k in (es.INPUT_HEADERS, es.INPUT_ALIASES, es.LINK_INFO):
            k.clear()
        s, inf, err = es.resolve_link("https://example.com/hls1")
        ok(err is None and s == "https://cdn/master.m3u8", "subs link: hls stream picked (%s, %s)" % (s, err))
        h = es.input_args(s)
        ok(h[0] == "-headers" and "Referer: https://example.com/\r\n" in h[1] and "User-Agent" in h[1],
           "subs link: headers passed to ffmpeg %s" % h)
        ok(es.display_name(s) == "hls1" and es.LINK_INFO[s]["input"]["kind"] == "url",
           "subs link: alias/display name")
        s2, _, err2 = es.resolve_link("https://example.com/direct1")
        ok(err2 is None and s2 == "https://cdn/v.mp4", "subs link: ytdlp direct video picked")
        ok("Referer: https://bilibili.com/\r\n" in es.input_args(s2)[1], "subs link: safe headers from format")
        s3, _, err3 = es.resolve_link("https://example.com/page1")
        ok(s3 is None and "whole-file" in err3, "subs link: no-stream link refused (%s)" % err3)
        s4, _, err4 = es.resolve_link("https://example.com/cookie1")
        ok(s4 is None and "cookie" in (err4 or ""), "subs link: unusable info refused (%s)" % err4)
    finally:
        ms.probe = old
    ok(es.input_args("C:/x.mp4") == [], "subs: file input gets no headers")
    ok(es.display_name("C:/dir/clip.mp4") == "clip.mp4", "subs: file display name")
    ok(es.URL_RE.match("https://a.b") and not es.URL_RE.match("C:/x"), "subs: URL regex")
    ok("http(s) links" in (es.__doc__ or ""), "subs: docstring mentions links")


# ----------------------------------------------------------------- check_env
def case_check_env():
    if shutil.which("ffmpeg") and shutil.which("ffprobe"):
        r = ce.ffmpeg_probe()
        ok(r["ok"] is True, "check_env: real ffmpeg/ffprobe tone probe ok (%s)" % r["detail"])
    r = ce.ffmpeg_probe("definitely-not-a-ffmpeg-binary", "ffprobe")
    ok(r["ok"] is False and "render" in r["detail"], "check_env: fake ffmpeg detected (%s)" % r["detail"])
    if shutil.which("ffmpeg"):
        r = ce.ffmpeg_probe("ffmpeg", "definitely-not-ffprobe")
        ok(r["ok"] is False and "read" in r["detail"], "check_env: fake ffprobe detected (%s)" % r["detail"])
    base = {"modules": {"faster_whisper": "1", "ctranslate2": "2", "av": "3"},
            "ffmpeg": "ffmpeg version x", "ffprobe": "ffprobe version x"}
    ok(ce.problems(dict(base, ffmpeg_probe={"ok": True, "detail": ""}), []) == [],
       "check_env: clean env -> no problems")
    p = ce.problems(dict(base, ffmpeg_probe={"ok": False, "detail": "boom"}), [])
    ok(len(p) == 1 and "boom" in p[0], "check_env: probe failure is a problem")
    p = ce.problems(dict(base, ffmpeg_probe={"ok": True, "detail": ""},
                         infer_probe={"ok": False, "detail": "cublas"}), [])
    ok(len(p) == 1 and "cublas" in p[0], "check_env: inference failure is a problem")
    p = ce.problems(dict(base, cuda_devices=0, ffmpeg_probe={"ok": True, "detail": ""}), [])
    ok(p == [], "check_env: no CUDA is not a problem")
    ok(":" in ce.disk_roots()[0] or ce.disk_roots()[0] == "/", "check_env: disk roots %s" % ce.disk_roots()[:1])
    code, out, _ = run_py([os.path.join(ROOT, "scripts", "check_env.py"), "--json"])
    ok(code in (0, 1), "check_env: CLI runs (exit %s)" % code)
    if code == 0:
        j = json.loads(out)
        ok("ffmpeg_probe" in j and "platform" in j, "check_env: JSON has ffmpeg_probe + platform")
        ok(j["cuda_compute_types"] is None if not j["cuda_devices"] else isinstance(j["cuda_compute_types"], list),
           "check_env: CPU-only JSON is quiet (cuda_compute_types=%s)" % j["cuda_compute_types"])


# -------------------------------------------------------------------- cleanup
def case_cleanup(tmp):
    t = os.path.join(tempfile.gettempdir(), "asr_window_unit_" + os.urandom(3).hex())
    os.makedirs(t)
    open(os.path.join(t, "x.wav"), "wb").write(b"0" * 4096)
    d = os.path.join(tmp, "out")
    os.makedirs(d)
    for name in ("a.part", "b.tmp", "c.lock", "keep.json", "w.wav"):
        open(os.path.join(d, name), "wb").write(b"0" * 100)

    class A:
        dirs, wav, pycache, model_dir = [d], False, False, None
    items = cu.plan(A)
    listed = {i["path"]: i["kind"] for i in items if not i["reason"]}
    ok(all(k in ("scratch", "temp") for k in listed.values()), "cleanup: only scratch/temp categories (%s)" % sorted(set(listed.values())))
    ok(t in listed and listed[t] == "temp", "cleanup: our asr_window_* dir listed")
    ok(sum(1 for p, k in listed.items() if k == "scratch") == 3, "cleanup: 3 scratch files listed")
    ok(all(os.path.exists(i["path"]) for i in items), "cleanup: dry-run deletes nothing")
    A.wav = True
    ok(any(i["kind"] == "wav" for i in cu.plan(A)), "cleanup: --wav lists wav")
    ok(not any("keep.json" in i["path"] for i in cu.plan(A)), "cleanup: keep.json never listed")
    A.wav, A.model_dir = False, "C:\\" if os.name == "nt" else "/"
    ref = [i for i in cu.plan(A) if i["reason"]]
    ok(ref and "protected root" in ref[0]["reason"], "cleanup: drive root refused")
    A.model_dir = ROOT
    ok("protected root" in [i for i in cu.plan(A) if i["reason"]][0]["reason"], "cleanup: repo refused")
    A.model_dir = os.path.join(tmp, "notamodel")
    os.makedirs(A.model_dir, exist_ok=True)
    ok("model.bin" in [i for i in cu.plan(A) if i["reason"]][0]["reason"], "cleanup: non-model dir refused")
    A.model_dir = os.path.join(tmp, "model")
    os.makedirs(A.model_dir, exist_ok=True)
    open(os.path.join(A.model_dir, "model.bin"), "wb").write(b"1")
    open(os.path.join(A.model_dir, "config.json"), "wb").write(b"{}")
    ok(not [i for i in cu.plan(A) if i["reason"]], "cleanup: real model dir accepted")
    A.model_dir = None
    mine = [i for i in cu.plan(A) if i["path"] == t or i["path"].startswith(d + os.sep)]
    done, failed = cu.execute(mine)
    ok(len(done) == 4 and not failed and not os.path.exists(t), "cleanup: execute removes listed only")
    ok(os.path.exists(os.path.join(d, "keep.json")) and os.path.exists(os.path.join(d, "w.wav")),
       "cleanup: unlisted files survive")
    code, out, _ = run_py([os.path.join(ROOT, "scripts", "cleanup.py"), "--model-dir", ROOT])
    ok(code == 2 and "REFUSED" in out, "cleanup: refusal exits 2")
    code, out, _ = run_py([os.path.join(ROOT, "scripts", "cleanup.py"), "--json"])
    ok(code == 0 and '"mode": "dry-run"' in out, "cleanup: default is dry-run")
    doc = open(os.path.join(ROOT, "scripts", "cleanup.py"), encoding="utf-8").read()
    for flag in ("--yes", "--dirs", "--wav", "--pycache", "--model-dir"):
        ok(flag in doc, "cleanup: %s documented in module docstring" % flag)
    ok("pip" in doc and "never touches" in doc, "cleanup: docstring says pip is untouched")


def main():
    # CI's Windows runner uses cp1252 for the console; a Chinese failure label
    # must not turn a logic failure into a UnicodeEncodeError.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    tmp = tempfile.mkdtemp(prefix="asr_v16_unit_")
    try:
        case_text_norm()
        case_transcribe(tmp)
        case_extract_subs()
        case_check_env()
        case_cleanup(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("run_v16_unit: %d passed, %d failed" % (checks[0] - len(failures), len(failures)))
    for f in failures:
        print("  FAIL " + f)
    if failures:
        sys.exit(1)
    print("No network / model required. ffmpeg optional (decode + probe cases skip without it).")


if __name__ == "__main__":
    main()

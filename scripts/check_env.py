# -*- coding: utf-8 -*-
"""Read-only environment check for the asr-transcription skill.

Prints Python/dependency versions, CUDA device count, GPU info, disk space,
ffmpeg availability and model-directory completeness. Never writes files
except its own scratch tone under the system temp dir (removed afterwards).

v1.6: `ffmpeg -version` answering is not proof that media can be decoded
(the ARM/proot report had a stub ffprobe that passed). check_env now renders
a 0.3 s tone with ffmpeg and reads it back with ffprobe; a failed probe is
a [FAIL]. `--infer-model DIR` additionally loads the model and decodes that
tone once, so "the stack works" is backed by a real inference.
On a machine without NVIDIA CUDA the GPU section is quiet instead of three
warnings: CPU-only is a supported path.
"""
import argparse
import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

MODULES = ["faster_whisper", "ctranslate2", "onnxruntime", "av", "numpy",
           "torch", "sherpa_onnx", "rapidocr_onnxruntime"]
MODEL_FILES = ["config.json", "preprocessor_config.json", "tokenizer.json",
               "vocabulary.json", "model.bin"]
TONE_SECONDS = 0.3
HERE = os.path.dirname(os.path.abspath(__file__))


def run(cmd, timeout=10):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.stdout.strip() if r.returncode == 0 else ""
    except Exception:
        return ""


def _tone(ffmpeg, wav, seconds):
    r = subprocess.run([ffmpeg, "-y", "-v", "error", "-f", "lavfi",
                        "-i", "sine=frequency=440:duration=%s" % seconds,
                        "-ac", "1", "-ar", "16000", wav],
                       capture_output=True, text=True, timeout=30)
    return r


def ffmpeg_probe(ffmpeg="ffmpeg", ffprobe="ffprobe"):
    """Real decode round-trip: ffmpeg renders a tone, ffprobe measures it.

    Returns {"ok": bool, "detail": str}. ok=False means the binaries exist
    but cannot process media - the state a version string never reveals.
    """
    tmpdir = tempfile.mkdtemp(prefix="asr_envprobe_")
    wav = os.path.join(tmpdir, "tone.wav")
    try:
        r = _tone(ffmpeg, wav, TONE_SECONDS)
        if r.returncode != 0 or not os.path.isfile(wav) or os.path.getsize(wav) < 1000:
            return {"ok": False, "detail": "ffmpeg could not render a test tone: %s"
                    % (r.stderr.strip() or r.stdout.strip())[:160]}
        r = subprocess.run([ffprobe, "-v", "error", "-show_entries",
                            "format=duration:stream=sample_rate,channels",
                            "-of", "json", wav], capture_output=True, text=True, timeout=30)
        try:
            info = json.loads(r.stdout or "{}")
            dur = float((info.get("format") or {}).get("duration") or 0)
        except Exception:
            dur = 0.0
        if r.returncode != 0 or dur < TONE_SECONDS * 0.5:
            return {"ok": False, "detail": "ffprobe could not read the tone back: %s"
                    % (r.stderr.strip() or r.stdout.strip())[:160]}
        return {"ok": True, "detail": "rendered %.2fs tone, ffprobe read %.2fs" % (TONE_SECONDS, dur)}
    except subprocess.TimeoutExpired:
        return {"ok": False, "detail": "ffmpeg/ffprobe timed out on a 0.3 s tone"}
    except FileNotFoundError as exc:
        return {"ok": False, "detail": "cannot render/read the tone, binary missing: %s"
                % getattr(exc, "filename", exc)}
    except Exception as exc:
        return {"ok": False, "detail": "%s: %s" % (type(exc).__name__, exc)}
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def infer_probe(model_dir, ffmpeg="ffmpeg", device="auto"):
    """Load the model and decode one tone. Returns {"ok","detail"}."""
    tmpdir = tempfile.mkdtemp(prefix="asr_infer_")
    wav = os.path.join(tmpdir, "tone.wav")
    try:
        if _tone(ffmpeg, wav, 1.0).returncode != 0:
            return {"ok": False, "detail": "ffmpeg could not render a tone"}
        from faster_whisper import WhisperModel
        import time
        t0 = time.time()
        if device == "auto":
            try:
                import ctranslate2
                device = "cuda" if ctranslate2.get_cuda_device_count() else "cpu"
            except Exception:
                device = "cpu"
        if device == "cuda" and os.name == "nt":
            # same DLL-directory fix transcribe.py applies; without it a
            # pip-installed cublas is "present" but never loads.
            if HERE not in sys.path:
                sys.path.insert(0, HERE)
            import transcribe as tr
            tr.prepare_cuda_dlls()
        model = WhisperModel(model_dir, device=device, compute_type="auto")
        segments, _info = model.transcribe(wav, beam_size=1, language="zh")
        list(segments)
        return {"ok": True, "detail": "%s: model loaded and decoded 1.0s in %.1fs" % (device, time.time() - t0)}
    except Exception as exc:
        return {"ok": False, "detail": "%s: %s" % (type(exc).__name__, str(exc)[:200])}
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def disk_roots():
    if os.name == "nt":
        return [d + ":/" for d in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.exists(d + ":/")]
    return ["/"] + [p for p in ("/home", "/data", "/sdcard", "/storage/emulated")
                    if os.path.isdir(p)]


def cuda_dlls():
    """Locate cublas/cudnn bin dirs and report which key DLL files exist."""
    import site
    bases = []
    for getter in ("getusersitepackages", "getsitepackages"):
        try:
            v = getattr(site, getter)()
            bases += v if isinstance(v, list) else [v]
        except Exception:
            pass
    want = {"cublas": ["cublas64_12.dll", "cublasLt64_12.dll"],
            "cudnn": ["cudnn64_9.dll", "cudnn_ops64_9.dll"]}
    found = {}
    for b in bases:
        for sub, files in want.items():
            d = os.path.join(b, "nvidia", sub, "bin")
            if os.path.isdir(d):
                found[sub] = {"dir": d,
                              "dlls": {f: os.path.isfile(os.path.join(d, f)) for f in files}}
    return found


def main():
    ap = argparse.ArgumentParser(description="Read-only ASR environment check")
    ap.add_argument("--models", nargs="*", default=[],
                    help="model directories to verify (expects the 5 CT2 files)")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--infer-model", default=None, metavar="DIR",
                    help="also load this model and decode a 1 s tone (real inference)")
    a = ap.parse_args()

    out = {"python": sys.version.split()[0], "executable": sys.executable,
           "platform": sys.platform, "modules": {}, "cuda_devices": None, "gpu": "",
           "ffmpeg": "", "ffprobe": "", "disks": {}, "models": {}}

    for name in MODULES:
        try:
            m = importlib.import_module(name)
            out["modules"][name] = getattr(m, "__version__", "installed")
        except Exception:
            out["modules"][name] = None
    try:
        import ctranslate2 as c
        out["cuda_devices"] = c.get_cuda_device_count()
    except Exception:
        pass
    has_cuda = bool(out["cuda_devices"])

    if has_cuda:
        out["gpu"] = run(["nvidia-smi", "--query-gpu=name,memory.total,memory.free,driver_version",
                          "--format=csv,noheader"])
        out["cuda_dlls"] = cuda_dlls()
        try:
            import ctranslate2 as c
            out["cuda_compute_types"] = list(c.get_supported_compute_types("cuda"))
        except Exception as e:
            out["cuda_compute_types"] = "UNAVAILABLE: " + str(e)[:120]
    else:
        out["gpu"] = ""
        out["cuda_dlls"] = {}
        out["cuda_compute_types"] = None

    out["ffmpeg"] = run(["ffmpeg", "-version"]).splitlines()[:1]
    out["ffprobe"] = run(["ffprobe", "-version"]).splitlines()[:1]
    out["ffmpeg"] = out["ffmpeg"][0] if out["ffmpeg"] else ""
    out["ffprobe"] = out["ffprobe"][0] if out["ffprobe"] else ""
    if out["ffmpeg"] and out["ffprobe"]:
        out["ffmpeg_probe"] = ffmpeg_probe()
    else:
        out["ffmpeg_probe"] = {"ok": False, "detail": "ffmpeg/ffprobe missing, probe not run"}

    for d in disk_roots():
        try:
            t, u, f = shutil.disk_usage(d)
            out["disks"][d] = {"total_gb": round(t / 1024 ** 3, 1),
                               "free_gb": round(f / 1024 ** 3, 1)}
        except Exception:
            out["disks"][d] = None

    for p in a.models:
        present = [f for f in MODEL_FILES if os.path.isfile(os.path.join(p, f))]
        out["models"][p] = {"complete": len(present) == len(MODEL_FILES),
                            "found": len(present), "expected": len(MODEL_FILES),
                            "missing": [f for f in MODEL_FILES if f not in present]}
    if a.infer_model:
        out["infer_probe"] = infer_probe(a.infer_model)

    if a.json:
        out["problems"] = problems(out, a.models)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return

    print("=== ASR environment (read-only) ===")
    print("Python      :", out["python"], "|", out["executable"])
    for k, v in out["modules"].items():
        print("  %-22s %s" % (k, v if v else "not installed"))
    if has_cuda:
        print("CUDA devices:", out["cuda_devices"])
        print("CUDA compute types:", out["cuda_compute_types"])
        for sub, v in out["cuda_dlls"].items():
            ok = sum(v["dlls"].values())
            print("  %-7s DLL %d/%d present | %s" % (sub, ok, len(v["dlls"]), v["dir"]))
        if not out["cuda_dlls"]:
            print("  WARNING: no cublas/cudnn bin directories found")
        print("  NOTE: DLL file presence does NOT prove they load; run one real inference.")
        print("GPU         :", out["gpu"] or "nvidia-smi unavailable")
    else:
        print("CUDA        : not available -> CPU-only mode is supported (transcribe.py --device cpu)")
    print("ffmpeg      :", out["ffmpeg"] or "NOT FOUND")
    print("ffprobe     :", out["ffprobe"] or "NOT FOUND")
    probe = out["ffmpeg_probe"]
    print("probe       : %s (%s)" % ("OK" if probe["ok"] else "FAILED", probe["detail"]))
    if "infer_probe" in out:
        ip = out["infer_probe"]
        print("inference   : %s (%s)" % ("OK" if ip["ok"] else "FAILED", ip["detail"]))
    for d, v in out["disks"].items():
        if v:
            print("Disk %-6s total %.1f GB / free %.1f GB" % (d, v["total_gb"], v["free_gb"]))
    for p, v in out["models"].items():
        print("Model %-48s %s (%d/%d)%s" % (
            p, "OK" if v["complete"] else "INCOMPLETE", v["found"], v["expected"],
            " missing=" + ",".join(v["missing"]) if v["missing"] else ""))
    print()
    print("Reminder: pin av<19 on faster-whisper 1.2.1; verify cublas/cudnn DLLs")
    print("are reachable before inference, not just at model load time.")

    issues = problems(out, a.models)
    if issues:
        print()
        print("[FAIL] %d problem(s):" % len(issues))
        for item in issues:
            print("  - " + item)
        sys.exit(1)
    print("[OK] required pieces present and ffmpeg decoded a test tone%s"
          % ("; one real inference ran" if (out.get("infer_probe") or {}).get("ok")
             else " (still not a real inference)"))


def problems(out, models):
    """What would actually stop a transcription run.

    Kept separate from the printout so --json and the exit code cannot drift
    apart. A missing GPU is deliberately NOT a problem: --device cpu is a
    supported path. A missing OCR runtime is not a problem either - only
    ocr_subs.py needs it, and that script says so on its own.
    """
    issues = []
    for name in ("faster_whisper", "ctranslate2", "av"):
        if not out["modules"].get(name):
            issues.append("%s is not installed" % name)
    if not out["ffmpeg"] or not out["ffprobe"]:
        issues.append("ffmpeg/ffprobe is not on PATH (needed to extract audio)")
    elif (out.get("ffmpeg_probe") or {}).get("ok") is False:
        issues.append("ffmpeg/ffprobe failed the real decode probe: %s"
                      % out["ffmpeg_probe"]["detail"])
    if (out.get("infer_probe") or {}).get("ok") is False:
        issues.append("model inference failed: %s" % out["infer_probe"]["detail"])
    for path in models:
        info = out["models"].get(path) or {}
        if not info.get("complete"):
            issues.append("model %s is incomplete (%d/%d)%s" % (
                path, info.get("found", 0), info.get("expected", 5),
                " missing=" + ",".join(info["missing"]) if info.get("missing") else ""))
    return issues


if __name__ == "__main__":
    main()

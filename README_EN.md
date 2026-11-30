<h1 align="center">asr-transcription</h1>

<p align="center">
  <a href="./README.md">简体中文</a> | <b>English</b>
  <br><br>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="License: MIT"></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.13.x-3776ab.svg" alt="Python 3.13.x"></a>
  <img src="https://img.shields.io/badge/platform-Windows%2011%20%C2%B7%20verified-lightgrey.svg" alt="Platform: Windows 11, verified">
  <img src="https://img.shields.io/badge/tests-2581%20offline%20%2B%20220%20ffmpeg%20assertions-brightgreen.svg" alt="2581 offline + 220 ffmpeg assertions">
  <a href="https://github.com/ChenChen913/asr-transcription-skill/actions/workflows/tests.yml"><img src="https://github.com/ChenChen913/asr-transcription-skill/actions/workflows/tests.yml/badge.svg" alt="tests"></a>
</p>

An agent-loadable Chinese audio/video transcription skill: **hearing** (speech transcription) + **seeing** (subtitle-track extraction / on-screen OCR) + **cross-checking the two** — and it can take an online video link directly: parse the platform first and fetch only the window it needs, never the whole video. 2581 offline assertions + 220 real-ffmpeg media assertions included.

> [!NOTE]
> This repository is AI-assisted. Every script and number has been verified by hand, and the process is recorded in [`ROADMAP.md`](ROADMAP.md). Platforms that were not tested are never described as supported — see [Known limitations](#known-limitations).

```mermaid
flowchart LR
    A["source mp4 / mkv"] -->|"hearing: FFmpeg"| B["16 kHz mono WAV"]
    A -->|"seeing: is there a subtitle track?"| S["extract_subs.py<br/>sidecar srt / embedded text track"]
    A -->|"seeing: picture only"| O["ocr_subs.py<br/>PP-OCR, frame by frame"]
    B --> C["transcribe.py<br/>faster-whisper turbo · GPU"]
    C -->|"error is genuinely CUDA"| C2["fall back to CPU int8"]
    C --> W["heard: JSON + MD"]
    C2 --> W
    S --> W2["seen: JSON + MD"]
    O --> W3["seen: JSON + MD"]
    W --> M["merge_sources.py<br/>hearing/seeing cross-check"]
    W2 --> M
    W3 --> M
    M --> R["only the disagreeing segments"]
    R --> E["qc_check.py + manual three checks"]
    B -.->|optional| H["SenseVoice q8 GGUF<br/>independent second opinion"]
```

With the dependencies installed, one audio file takes three commands:

```powershell
python -m pip install "faster-whisper==1.2.1" "ctranslate2==4.8.1" "av<19"
python scripts/transcribe.py --wav "01.wav" --model "<model-dir>" --out "out/01.json" --tag "01"
python scripts/qc_check.py "out/01.json"
```

The full prerequisites and the self-check steps are in [Quick start](#quick-start).

## Table of contents

- [Why this project](#why-this-project)
- [Two senses: hearing and seeing](#two-senses-hearing-and-seeing)
- [Online video: parse first, fetch on demand](#online-video-parse-first-fetch-on-demand)
- [Quick start](#quick-start)
- [Usage](#usage)
- [Configuration](#configuration)
- [Project structure](#project-structure)
- [Development](#development)
- [FAQ](#faq)
- [Known limitations](#known-limitations)
- [Third-party projects and licenses](#third-party-projects-and-licenses)
- [Contributing](#contributing)
- [License](#license)

## Why this project

The starting point was a real transcription job, not a framework looking for a use case. Turning a batch of Chinese talking-head videos into verbatim transcripts, and trying several stacks along the way, made one thing clear: failures rarely come from the model itself.

- The opening prompt gets read aloud into the transcript
- The ending invents sign-off lines such as "thanks for watching"
- A whole passage in the middle disappears, and the output gives no hint
- The GPU's cuBLAS / cuDNN DLLs cannot be found even though the files are on disk
- `--json` redirected to a file comes out as GBK bytes, no longer valid JSON

Switching models does not fix any of these. They are process problems: how the environment is pinned, how parameters are set, how results are verified, and whether numbers can be extrapolated. That is why this repository is about process, not models.

The scripts automate the four things that can be automated: environment self-check, single-file transcription, batch transcription, and transcript QC. Judgement stays with the human and the agent: listen back to the opening and the ending, cross-check long gaps, and never report an accuracy figure without a reference.

Three hard rules are written in `SKILL.md`, and repeated here:

1. **Always run the three checks after transcribing**: the first 30 seconds, the last 30 seconds, and any gap between adjacent segments greater than 8 seconds. Passing all four numeric metrics does not exempt you.
2. **Never report accuracy without a trustworthy reference**: only a human transcript or official subtitles count as a character-error reference; on-screen subtitle OCR is supporting evidence only; a difference score is not accuracy.
3. **Two versions of the same family are not two pairs of eyes**: turbo is a decoder-pruned large-v3 and shares the encoder, so their errors are highly correlated. An independent second opinion requires a different architecture.

What it is not: it does not train models, publish weights, run a cloud service, or contain any audio material. The repository holds only process, scripts, and attribution records.

## Two senses: hearing and seeing

Two routes to the same text, and they fail in different places:

| | Hearing (`transcribe.py`) | Seeing (`extract_subs.py` / `ocr_subs.py`) |
|---|---|---|
| Input | The audio track | A subtitle track, or the pixels of the picture |
| Strength | Covers the whole clip, has sentence boundaries, natural punctuation | Proper nouns, jargon and numbers are usually more accurate; the punctuation is the author's |
| Typical failure | Homophones: `RAG`→`RAW`, `Rerank 精排`→`RUNK 金牌` | Look-alike or dropped characters: `懵逼`→`憎逼`; titles and watermarks taken as subtitles |

A real pair from one video (`懂王AI面试合集` item 66, 183 s):

- heard: `TOPK出牌, RUNK金牌, 大模型` / seen: `Top K粗排, Rerank精排, 大模型` — seeing got this line right
- heard: `蒙逼了` / seen: `憎逼了` — hearing got this line right

A full measurement over 25 real interview videos (2026-11-06, 48.7 minutes, none with a subtitle track):

- **Hearing produced a transcript for all 25, zero failures**; seeing produced 24, and the remaining one genuinely has no text on the picture, so refusing was correct.
- **English proper nouns are where hearing breaks**: `RAG` was heard as `RIG` / `REG` **32 times**, versus 0 for seeing; `DeepSeek`, `LangChain` and `Claude` were **never once spelled right** by hearing, while seeing got them right 6 / 6 / 4 times.
- **Chinese look-alike characters are where seeing breaks**: OCR read `Agent` as `a整` / `急诊` **15 times**, against only 2 errors for hearing.
- The median cross-check similarity drops from **0.90** (talking head with synced subtitles) to **0.64** (the picture is busy animated captions). The dirtier the picture, the more false disagreements.

The resulting default: **hearing produces the draft; seeing is only used to correct proper nouns and numbers**. Where seeing has no coverage, English terms can only be backed by a glossary.

So the answer is not to pick one of the two, and not to blend both into one file. The correct usage is three steps:

1. **Hearing first**: produce a timestamped transcript. It covers the whole clip and has sentence boundaries; it is the closest thing to a "script".
2. **Seeing second**: extract the subtitle track if there is one, otherwise OCR. It is an independent piece of evidence, not a patch for the transcript.
3. **Cross-check last**: `merge_sources.py` aligns the two segment by segment and lists only where they disagree and where only one side has content. A human reads just those segments instead of both documents.

The cross-check also answers two questions along the way: how many seconds the subtitles lag the speech overall (routine in edited short videos), and which numbers or terms are written differently on the two sides.

## Online video: parse first, fetch on demand

Since v1.3 the input can be a local file or a video link. The principle is one sentence: **first see clearly what it is and what it has, then decide how much to spend** — no full-video download, no "transcribe first and think later".

```mermaid
flowchart LR
    U["video link"] --> P["probe_media.py<br/>platform resolution · no download"]
    P --> D{"official subtitle track<br/>or user's official text?"}
    D -->|"yes, with enough coverage"| T["use the text directly<br/>(record source and coverage)"]
    D -->|"none / coverage too low"| A["online_transcribe.py<br/>fetch only the needed time window"]
    P --> F["frame_grab.py<br/>one frame, one segment only"]
    A --> S["the same transcribe<br/>model / params / GPU fallback"]
    S --> G["video_digest.py<br/>JSON + MD + extractive summary"]
    T --> G
    F --> G
    G --> Q["qc_check.py + manual three checks"]
```

**Platform support is graded by actual measurement** (2026-11-30, yt-dlp `2026.07.23.234303`; full evidence and re-test commands in [references/11-platforms.md](references/11-platforms.md)):

| Platform | Status | Measured evidence |
|---|---|---|
| CCTV Video (央视频) | ✅ Verified | Dedicated adapter (pure Python, not via yt-dlp). `yspapp.cn/6Ifc` *News Weekly* 2511.12 s / 1080p HLS 243 segments; windowed audio, frame extraction and an online windowed ASR run (60–75 s, QC OK) all ran for real |
| Bilibili (B站) | ✅ Verified | `BV1Xf1xzoEiG`, 109.9 s, 15 formats, no subtitle track (subtitles burned into the picture), no cookie needed; online windowed audio + ASR (5–25 s, QC OK) and frame extraction (10 s, 960×540) both really ran |
| Weibo (微博) | ✅ Verified | 918 s, 4 formats, no cookie needed |
| CCTV.com (央视网) | ✅ Verified | A 5572.8 s programme, 460p HLS only — **a different platform from CCTV Video** |
| YouTube | ✅ Verified | 213 s, 49 formats, multi-language subtitles (on this machine through the system proxy) |
| Tencent Video (腾讯视频) | ⚠️ Partial | Can get a 720p direct link, but the title is a placeholder and the duration is null |
| Douyin / Xigua / Youku / Vimeo | ⚠️ Needs cookie | These platforms explicitly require a logged-in session; reported as needs_cookie, never faked as success |
| Xiaohongshu / iQIYI | ❌ Currently failing | No video formats found! / Can't find any video |
| Kuaishou / WeChat Channels | ❌ Manual import | No extractor / no public playback address; the user is told to screen-record or import a local file |

**What this path explicitly does not do**:

- **It does not circumvent DRM** (Widevine / PlayReady / FairPlay). Paid, encrypted, or login-restricted content is only reported as "cannot fetch"; no guessing, no trying.
- **It does not download the whole video.** A 41-minute programme is about 350 MB as a whole; a two-minute ASR window is 1–3 MB, and one frame is about 1 MB. When windowed fetching is not possible, state the cost first and then decide.
- **It does not treat a parse failure as "the video does not exist".** needs_cookie, unsupported and error are reported separately; Kuaishou / WeChat Channels get a manual-import path.
- **It does not pretend to understand the picture.** Without a vision model, the summary does text extraction only: `summary.visual.available=false` with the reason written next to it.
- **Cookies never touch disk or logs.** `--cookies` only passes a file path, and error summaries are redacted before printing.

## Quick start

### Prerequisites

| Item | Requirement |
|---|---|
| OS | Windows 11 (the only tested platform; for other platforms see [Known limitations](#verified-platforms)) |
| Python | 3.13.x (3.13.14 measured on 2026-11-06) |
| FFmpeg | `ffmpeg` and `ffprobe` both on `PATH`. Needed for audio extraction, subtitle-track extraction, frame grabbing and the online path; single-file transcription and pure-WAV batches do not call it |
| yt-dlp (optional) | Only needed for online platform resolution; without it local transcription works as usual, and the online adapters report an explicit error |
| GPU (optional) | NVIDIA, CUDA 12.x / cuDNN 9, at least 8 GB VRAM; without one add `--device cpu` |
| Model | A CTranslate2 directory with 5 files: `config.json` / `model.bin` / `preprocessor_config.json` / `tokenizer.json` / `vocabulary.json` |
| Disk | turbo about 1.51 GiB, large-v3 about 2.88 GiB |

Model weights are **not** in this repository; download them yourself (Hugging Face or a mirror). Without a model, `check_env.py` and all sixteen offline test suites still run.

### Install

```powershell
git clone https://github.com/ChenChen913/asr-transcription-skill.git "$env:USERPROFILE\.workbuddy\skills\asr-transcription"
cd "$env:USERPROFILE\.workbuddy\skills\asr-transcription"
python -m pip install -r requirements.txt          # hearing: faster-whisper / CTranslate2 / av
python -m pip install -r requirements-ocr.txt      # seeing: only ocr_subs.py needs this, optional
python -m pip install yt-dlp                        # online platform resolution (optional; Bilibili/Weibo/CCTV.com/YouTube etc.)
```

Versions are all pinned in the files (`faster-whisper==1.2.1`, `ctranslate2==4.8.1`, `av<19`; on the OCR side `rapidocr-onnxruntime==1.2.3`, `onnxruntime==1.24.2`, because rapidocr 2.x changed its result structure).

### Download the models

Both models go in plain local directories; point `--model` at one of them.

```powershell
python -m pip install huggingface_hub
# In mainland China, set the mirror first: $env:HF_ENDPOINT = "https://hf-mirror.com"

hf download mobiuslabsgmbh/faster-whisper-large-v3-turbo `
  --local-dir D:\hf-models\faster-whisper-large-v3-turbo     # 1.51 GiB, the workhorse
hf download Systran/faster-whisper-large-v3 `
  --local-dir D:\hf-models\faster-whisper-large-v3           # 2.88 GiB, hard-case review, optional
```

> `hf` is the huggingface_hub 1.x command; in 0.x it is called `huggingface-cli download`, with the same arguments. The turbo CTranslate2 conversion is provided by `mobiuslabsgmbh/faster-whisper-large-v3-turbo`, the repository name registered by faster-whisper itself; the community version `deepdml/faster-whisper-large-v3-turbo-ct2` also works, but it is not the same conversion.

Then run the self-check. `check_env.py` is read-only and writes nothing; **it exits with code 1 when a dependency, ffmpeg, or a model is missing**, so it can be used directly as a CI gate. `run_smoke.py` needs no model, GPU or network:

```powershell
python scripts/check_env.py --models "D:\hf-models\faster-whisper-large-v3-turbo"
python tests/run_smoke.py
```

### Run your first transcript

```powershell
# 1. Normalise everything to 16 kHz mono PCM WAV
ffmpeg -y -i "<source>.mp4" -vn -ac 1 -ar 16000 -c:a pcm_s16le "01.wav"

# 2. Transcribe; fall back to CPU automatically when the GPU fails with a genuine CUDA error
python scripts/transcribe.py --wav "01.wav" --model "<model-dir>" --out "out/01.json" --tag "01"

# 3. QC
python scripts/qc_check.py "out/01.json"
```

After the run, look at three places: `out/01.json` (structured), `out/01.md` (readable timestamped transcript), and the `device` field in the JSON (`cuda` or `cpu`). **Do not trust the `--device` CLI argument alone**: the actual device of a task that fell back is recorded in the output.

When all you have is a video link, parse first and then decide how much to spend:

```powershell
# 1. Parse only, no download: platform, title, duration, streams, subtitles, status
python scripts/probe_media.py "https://www.bilibili.com/video/BV1Xf1xzoEiG"

# 2. Transcribe only 20-50 seconds of it; the audio window is only a few hundred KB
python scripts/online_transcribe.py "https://www.bilibili.com/video/BV1Xf1xzoEiG" --model "<model-dir>" --out "out/bili.json" --start 20 --end 50 --qc

# 3. For the finished product (transcript + frames + summary + QC), one command
python scripts/video_digest.py "https://www.yspapp.cn/6Ifc" --out-dir "digest" --start 60 --end 140 --frames 4
```

### Without the Skill mechanism

The scripts are plain Python 3 programs: put the repository anywhere and call `python scripts/transcribe.py ...` directly, with no agent runtime needed. Dependencies fall into three places: `transcribe.py` / `online_transcribe.py` need faster-whisper / CTranslate2 plus a model, `ocr_subs.py` needs `rapidocr_onnxruntime` and `onnxruntime`, and online resolution needs yt-dlp (optional); `adapters/` and the remaining scripts are mostly standard library, and `ffmpeg` is only needed when extracting audio or frames. A missing dependency is named explicitly rather than silently degraded.

To load it as a Skill inside another agent tool, follow that tool's documented directory and metadata conventions. **Only the WorkBuddy user-level Skill has been tested here; this repository does not claim compatibility with other tools.**


## Usage

### How much is automated

| Step | Owner | Where |
|---|---|---|
| Environment self-check | Automated | `scripts/check_env.py` |
| Subtitle track extraction (seeing) | Automated | `scripts/extract_subs.py` |
| On-screen hard-subtitle OCR (seeing) | Automated, needs the OCR runtime | `scripts/ocr_subs.py` |
| Single-file transcription (hearing) | Automated | `scripts/transcribe.py` |
| Batch transcription | Automated | `scripts/batch_transcribe.py` |
| Transcript QC | Automated | `scripts/qc_check.py` |
| Hearing/seeing cross-check | Automated | `scripts/merge_sources.py` |
| Platform resolution (online) | Automated, needs yt-dlp (except CCTV Video) | `scripts/probe_media.py`, `adapters/` |
| Windowed stream fetching (online) | Automated | `scripts/media_stream.py` |
| Frame grabbing | Automated, needs FFmpeg | `scripts/frame_grab.py` |
| Online on-demand transcription | Automated | `scripts/online_transcribe.py` |
| Video transcript/summary orchestration | Automated | `scripts/video_digest.py` |
| Regression tests | Automated | sixteen offline suites + one real-ffmpeg media suite under `tests/` |
| Audio extraction, cross-engine comparison, diff alignment, editing, record keeping | Agent workflow | The Skill tells the agent which command to run and how to read the result; no script |
| Listening to the first/last segment, building a glossary, providing the reference transcript, checking commercial licences | Manual | Requires human judgement |

> "The workflow is documented" does not mean "the tool implements it". SenseVoice q8 GGUF has commands but no wrapper script; it is an optional independent comparison.

### Subtitle track extraction

When the source already carries subtitles, start here: no inference, no model load, a few seconds per file.

```powershell
python scripts/extract_subs.py --input "01.mp4" --out-dir "out" --list   # list tracks only, extract nothing
python scripts/extract_subs.py --input "01.mp4" --out-dir "out"          # sidecar srt first, then embedded text track
python scripts/extract_subs.py --input "01.mp4" --out-dir "out" --lang zh
python scripts/extract_subs.py --input "https://www.bilibili.com/video/BV…" --out-dir "out" --list   # v1.6: platform links directly
```

The output uses the **same schema** as transcription (`out/01.json` + `out/01.md`), plus `out/01.srt` saved alongside; the JSON carries `"engine": "subtitle-track"`. Only **text** tracks are handled: bitmap tracks such as PGS / VobSub are refused explicitly with a hint that OCR is needed, and subtitles burned into the picture are out of scope. The container duration is probed as well, so a sidecar that covers only part of the runtime cannot report the video as shorter than it is. Exit code `3` means nothing was extracted; proceed with transcription as usual.

Platform links (v1.6) are resolved through `adapters/`; the stream URL and the **safe request headers** (UA / Referer, never Cookie) are handed to ffprobe / ffmpeg, so `Invalid data found when processing input` no longer appears. `--cookies` / `--cookies-from-browser` cover platforms that need a login. A link whose only route is a whole-file download (no seekable stream) is refused with a clear message. The JSON `input` block records `kind: url` and the original link. Note: most platforms ship subtitles as separate files, not as tracks inside the stream, so the common outcome is still exit code 3 → transcribe.

> A subtitle is not a verbatim transcript: the author drops filler words, merges long sentences, and brings their own sentence splitting. The MD header states this, and `qc_check.py` skips the two character/segment density warnings — but overlaps, long gaps and closing phrases are still checked.

### On-screen subtitles (OCR)

Use this when the subtitles are already burned into the pixels and there is no text subtitle track. The OCR runtime must be installed first (~13 MB of models ship inside the wheel; nothing extra to download):

```text
python -m pip install -r requirements-ocr.txt
```

```text
# Probe first: is there a burned-in band at all? (16 frames, a few seconds)
python scripts/ocr_subs.py --input "01.mp4" --list

# If yes, read it frame by frame; produces the same schema of JSON + MD
python scripts/ocr_subs.py --input "01.mp4" --out-dir "out" --fps 1.0
```

The position of the subtitle band is not guessed; it is **inferred from OCR's own boxes**, in three steps:

1. First cut by character size: keep only boxes whose height is at or above the 60th percentile of this clip. The dozens of lines of UI text in a screen recording drop out here, and because the clip's own percentile is used, no per-resolution threshold is needed.
2. Then score a ±5% window around each box centre: `support × min(distinct texts, 8) × size weight`. A window whose text never changes (logo, watermark, fixed title) scores close to 0 and drops out on its own.
3. Finally tighten to subtitle-sized boxes (`h ≥ 0.6 × median line height`), keep 5% of the frame height above and below, and crop.

That padding in step 3 is not slack, it is **required**: PP-OCR's detector needs vertical context around a line, and when the crop line sits on the glyph outline it reads a whole line as fragments — measured on the same frame, `Topk要用最小的值获得` came out as `doL` with 1.2% padding and read correctly with 5%.

So yellow subtitles need no special handling — they are just text, not a colour problem.

**A subtitle band, though, usually holds more than one line.** Finding the right position only answers "which part of the picture has text"; it does not answer "which line is being spoken". Two other kinds of line are common in real material, and both ruin the transcript:

- **Bilingual subtitles**: the translation is printed under the dialogue, both lines change in sync, and there is no clue in the picture that says which one was spoken. Take it by `--language` (default `zh`) — keep Chinese, drop the translation. Not dropping it has a concrete price: measured characters 692 → 2816, and the English dragged `merge_sources.py` similarity down so far that nearly every pair was judged "differ".
- **Fixed set-dressing**: bullet lists, chapter labels and flowcharts often sit below the subtitles. They have the same font size and the same position as the subtitles, and the only difference is **how slowly they change** — dialogue changes every second, a bullet block every ten-odd seconds. So drop by "how many consecutive frames a run stays almost unchanged": measured 2 frames for dialogue and 9–17 frames for the bullet block. What gets deleted is the long stay, not the whole position: in the same position a chapter label stayed for 17 seconds and a line of dialogue flashed in between, and that line survives (measured: `发票要寄到上海办公室` was saved exactly this way). Two safeguards: only act when the other lines change at least 2.5× faster, and never go below an absolute floor of 5 seconds; when the whole clip changes slowly (lyrics, say), nothing on the line is touched. **A chart that animates on every frame still cannot be separated** — its rhythm is as fast as the dialogue; only 7 of the 25 clips still contain this kind of residue.

Both the removals and the choices are written into the artefact header and `params` — no characters are dropped quietly.

By default only the lower half of the picture is read (`--region 0.50,0.995`), sampled at 1 fps. The cost is speed: about 0.38 s per frame, so a 3-minute video takes about a minute — slower than transcribing it. That is why this is an **on-demand second opinion**, not the default path. Exit code `3` means no file had a readable subtitle band.

> The older pure-Pillow approach (brightness + low saturation + row projection) was abandoned: on the same material, the row containing a white shirt scored 117.8, higher than the real subtitle band; and "saturation ≤ 70" excluded yellow text outright. The decision record is under v0.7 in `ROADMAP.md`.


### Single file

```powershell
python scripts/transcribe.py `
    --wav "01.wav" --model "<model-dir>" --out "out/01.json" --tag "01" `
    --device cuda --compute float16
```

Since v1.6 `--wav` accepts **more than WAV**: a local video / audio container is decoded to 16 kHz WAV in a temp directory (removed afterwards, kept with `--keep-audio`; exit 2 without ffmpeg), and an `http(s)` link is resolved by `adapters/` and fetched whole (exit 2 above the 1800 s single-window limit, pointing at `online_transcribe.py`). The input kind goes into the JSON `input` block (`wav` / `decoded` / `url`); for links, the fetch timeline feeds `task_status`: unreliable → `needs_review`, gaps → `partial`.

CPU-only machines (phone proot, no GPU) get a default parameter profile since v1.6: without `--beam-size`, CPU runs `beam_size=1` (GPU stays 5). `params.beam_size` is the value actually used and `params.beam_size_source` says where it came from (`explicit` / `cpu-default` / `gpu-default`); a GPU→CPU fallback switches to the CPU default too.

Text post-processing (`scripts/text_norm.py`, v1.6): Chinese output is **normalised traditional→simplified per character** by default (`--no-simplified` disables); when the raw text has fewer than one punctuation mark per 100 characters, **rule punctuation** is applied automatically (only sentence-final `。` / `？` and a comma before common connectives; `--punct auto|rule|off`), reported in `text_norm`. It is not a model judgement — it exists so an extractive summary does not collapse the whole transcript into one sentence.

Proper nouns: `--vocab terms.txt` (one per line, `#` comments) appends「专有名词：…。」to `initial_prompt`; `params.vocab` records the count. **A hint, not a guarantee** — 赣州 → 干州 style errors still need it first and a human listen second.

The fallback has a precondition: it only switches to CPU when the error message matches `cuda / cublas / cudnn / cudart / nvml / gpu / out of memory / no kernel image`. A corrupt model file, undecodable audio, or an invalid argument does not trigger it — CPU would fail the same way, and falling back would only bury the real error. Disable fallback with `--no-fallback`.

| Exit code | Meaning |
|---|---|
| `0` | Success |
| `2` | Input or model directory unusable |
| `3` | The current device failed and no fallback was attempted |
| `4` | Both GPU and CPU failed |

### Batch transcription

One folder, or several. **Videos do not have to be converted to WAV by hand first**: matched `.mp4/.mov/.mkv/.m4a/.mp3/.flac` etc. are first decoded to 16 kHz mono WAV with ffmpeg, cached in `_batch/audio/`, reused on a re-run and re-extracted only with `--force`; pure-WAV input never touches ffmpeg at all, so a machine without ffmpeg can still batch WAV.

```powershell
# Look at the plan first: no model loaded, no files written
python scripts/batch_transcribe.py --input "<dir-a>" "<dir-b>" --out-dir "out" --dry-run

# Then start
python scripts/batch_transcribe.py --input "<dir-a>" "<dir-b>" --out-dir "out" --model "<model-dir>"
```

It does exactly four things:

1. **Serial**: one model instance at a time. GPU and CPU runs never overlap, so resource readings do not contaminate each other.
2. **Skip finished files**: the criterion is a complete set of artefacts (JSON + MD), not a single file.
3. **Isolate failures**: a non-zero exit or a timeout on one file is recorded once and does not affect the others.
4. **One independent artefact pair per file**: same schema as a single run, ready to feed `qc_check.py`.

Artefact layout:

```text
out/
├── <key>.json          one structured transcript per input
├── <key>.md            the readable transcript with the same stem
├── <key>.json.prev     exists only during a re-run or after a failed re-run; not a completion
├── <key>.md.prev
├── _batch/summary.json process counts + per-file outcome + batch task_status / task_counts, written after every file
└── _batch/audio/       16 kHz mono decoded copies of non-WAV inputs, reused on retry
```

Two easy gotchas:

- **`json` and `md` are one set**. The skip criterion requires both to be complete, and `--force` renames both to `.prev` together. The writer renames the MD first and the JSON after, so "JSON exists ⇒ MD exists"; a task killed halfway is retried next round instead of being skipped forever.
- **Non-WAV input is decoded automatically**. Matched `.mp4/.mov/.mkv/.m4a/.mp3/.flac` etc. are converted with ffmpeg to 16 kHz mono WAV in `_batch/audio/` and reused on retry (`--force` re-extracts). A pure-WAV batch never calls ffmpeg; when a non-WAV file is matched but ffmpeg is not on `PATH`, it stops before starting with exit code 2 instead of failing file by file.

Exit codes: `0` everything succeeded | `1` some failed or timed out | `2` usage error, no match, or a non-WAV match without ffmpeg.

### QC

```powershell
python scripts/qc_check.py "out/*.json"
python scripts/qc_check.py "out/*.json" --json      # strict JSON, CI-friendly
```

Here is one real run's output (a synthetic sample, shown to demonstrate the grading):

```text
--- demo.json [REVIEW]
    (62.40s, 34 chars, 3 segs)
    punct/100=11.76  chars/min=32.7  segs/min=2.9  maxgap=10.50s  tail=38.40s  overrun=-38.40s
    [RED/REVIEW] LONG GAP 10.50s at 9.6-20.1s
    [warn] tail gap 38.40s > 10.0s (possible truncation)
    [warn] char density 32.7/min outside (200.0, 450.0)
```

| Marker | Meaning | Action |
|---|---|---|
| `[ERROR]` / `"errors"` | A deterministic input-data problem: missing field, non-numeric, `NaN` / `Infinity`, negative number, out of order, invalid `duration` | Fix the input or the producing script; **do not read it as "the transcript was wrong"** |
| ↳ invalid timeline | Negative start / `end < start` / out of order: numbers parse, but no valid timeline | Set the three time metrics to `null`, `has_timestamps=false`, write `INVALID TIMELINE` in `note`; text metrics such as `chars` still work |
| ↳ audio window incomplete / timeline unreliable | The online HLS window has missing segments (padded with silence) or the decoded duration does not match: `AUDIO WINDOW INCOMPLETE` / `TIMELINE UNRELIABLE` | The text and timestamps in those intervals cannot be trusted: listen back or re-fetch the window, and do not treat it as a complete transcript; check `timeline.reliable` / `timeline.incomplete` in the JSON |
| `[RED/REVIEW]` / `"red"` | A risk signal: overlap, empty text, overrun, long gap, prompt echo, no timestamps | Review the corresponding interval by hand; **this is not proof of an error** |
| `[warn]` | A coarse metric is out of range: character density, segment count, empty tail | Reference only; does not affect the exit code by itself |

The thresholds are strict greater-than: `gap > 8.00 s` (8.00 passes, 8.01 reports), `overrun > 0.50 s`. Adjust with `--gap` / `--tail`. When there is any ERROR or RED, both text and `--json` mode return exit code 1.

### Hearing/seeing cross-check

Once both transcripts exist, do not compare them by hand from the top:

```text
python scripts/merge_sources.py --heard "out/01.json" --seen "out/01-ocr.json" --out "out/01.merge.md"
```

It aligns the two by time, scores each pair, and sorts the result into five buckets: agree / near / differ / heard-only / seen-only. The MD lists **only the segments a human needs to read**, sorted by suspiciousness, with both texts for each segment plus any terms and numbers that appear on one side only. The same-named `.json` carries the full result.

Four deliberate designs:

- **It does not produce a "merged transcript"**. Both sides are unreliable; mixing them only makes a less reliable document that can no longer be verified.
- **A differing number is always judged "differ"**, even if the whole sentence scores 0.95 — the difference between `K=50` and `K=60` is invisible to both homophone and glyph similarity.
- **The time offset is measured first**. Subtitles in short videos often lag the speech by a second or two; without correction every segment would be misjudged as "differ". The offset is written into the report, but **the original timestamps on both sides are never changed**.
- **A different sentence split is not a contradiction**. One subtitle cue often covers two spoken segments, so whole-sentence similarity is discounted and looks like "said it wrong". The script instead checks how many characters of the shorter side can be found in the longer side; at ≥ 80% it downgrades to "near" and states the reason — but if the missing part is a number, it still judges "differ".


### Online video probing

Once you have a link, do not transcribe it yet — first see clearly what it is and what it has:

```powershell
python scripts/probe_media.py --list-platforms                                   # platform catalogue and tool availability, no network
python scripts/probe_media.py "https://www.bilibili.com/video/BV1Xf1xzoEiG"      # human-readable summary
python scripts/probe_media.py "https://www.yspapp.cn/6Ifc" --json                # full MediaInfo
python scripts/probe_media.py "https://weibo.com/..." --out-dir probe            # one JSON per target
```

It returns a unified 26-key `MediaInfo`; the key items are: `platform` / `title` / `duration` / `formats` / `video_streams` / `audio_streams` / `subtitles` / `login_required` / `playlist` / `status` / `error` / `warnings`. `status` has only five values, and **failure causes are reported separately**, never collapsed into one "video unavailable":

| status | Meaning | Next step |
|---|---|---|
| `ok` | Parsed successfully, media is obtainable | Go straight to transcription / frame grabbing / summary |
| `partial` | Direct link obtained but metadata incomplete (e.g. Tencent title placeholder, null duration) | Usable, but do not trust the title or the duration |
| `needs_cookie` | The platform wants a logged-in session | Use `--cookies` or `--cookies-from-browser`, or treat it as a manual import |
| `unsupported` | No usable resolution path (Kuaishou, WeChat Channels) | Download or screen-record manually, then process as a local file |
| `error` | The parser reported an error (site redesign, anti-bot, expiry) | Report the original error; **this does not mean the video does not exist** |

Exit codes: `0` everything usable, `1` something unusable, `2` the probe itself failed.

### Windowed stream fetching and frame grabbing

`media_stream.py` fetches only the needed stretch and never writes the whole video:

```powershell
python scripts/media_stream.py "https://www.yspapp.cn/6Ifc" --list
python scripts/media_stream.py "https://www.yspapp.cn/6Ifc" --audio "win.wav" --start 60 --end 75
```

What `--audio` produces is a 16 kHz mono WAV **trimmed exactly** to the window (HLS segments are atomic, so the covered range may be wider, but the WAV is always trimmed to the requested start and end). Measured: a 41-minute programme is about 350 MB whole, a two-minute audio window is 1–3 MB. HLS master/media playlists, multiple renditions, relative and absolute segment URLs, `EXT-X-MAP` init sections, `EXT-X-BYTERANGE`, `EXT-X-DISCONTINUITY` and AES-128 are all handled; **DRM (Widevine / PlayReady / FairPlay) is explicitly unsupported and is not attempted**.

Frame grabbing likewise downloads only the one segment covering the target time:

```powershell
python scripts/frame_grab.py "https://www.yspapp.cn/6Ifc" --out-dir frames --at 65,120
python scripts/frame_grab.py "https://www.bilibili.com/video/BV1Xf1xzoEiG" --out-dir frames --count 4 --start 5 --end 60
python scripts/frame_grab.py "loc.mp4" --out-dir frames --scene --start 0 --end 90
```

The output is `frames/f_MMSS.jpg` plus a `frames/index.json` (time, source method, byte size, fingerprint, and segment of each frame). Duplicate frames are detected with an 8×8 RGB fingerprint (default threshold 8.0); skipped ones are not written to disk but recorded under `duplicates`; `--reuse` reuses the times already in the index instead of downloading again. **A frame is about 1 MB, so 120 frames are still only on the order of one segment.**

### Online on-demand transcription

```powershell
python scripts/online_transcribe.py "https://www.bilibili.com/video/BV1Xf1xzoEiG" `
    --model "D:\hf-models\faster-whisper-large-v3-turbo" --out "out/bili.json" `
    --start 20 --end 50 --qc
```

It reuses `transcribe.py`'s model loading, parameters, GPU/CPU fallback and artefact writing, and **the model is loaded only once**: a long programme is split into windows by `--chunk`, and each window's audio is fetched, transcribed, has the window start added to its timestamps, and merged. The output JSON has the same schema as local transcription, plus:

- `duration` is the **end of the original timeline** (not the window length), and `window{start,end,seconds}` records the window itself — this way `qc_check.py` still computes tail/long-gap checks against the real timeline, density checks use the window's content duration, and short windows (< 60 s) skip the density warning.
- `windows[]` records each window's audio-fetch method, `covered_start/covered_end`, segment count, missing segments, bytes, and elapsed time; `failed_windows` records a single failed window, logs the error and continues.
- The `source` block keeps the source information: platform, title, original URL, subtitle tracks, etc.

Exit codes: `0` success, `2` input/model unavailable, `3` device failure, `4` both GPU and CPU failed; if all windows fail it returns non-zero — **it never produces half a fake transcript**.

### Video transcript and summary

```powershell
python scripts/video_digest.py "https://www.yspapp.cn/6Ifc" --out-dir digest --start 60 --end 140 --frames 4
python scripts/video_digest.py "https://www.youtube.com/watch?v=..." --mode auto --allow-auto-captions
python scripts/video_digest.py "loc.mp4" --mode official --official-text "official.srt" --no-frames
```

One command strings together "find text → on-demand ASR → frame grabbing → summary → QC", producing:

| File | Content |
|---|---|
| `digest.json` | Unified JSON: source, range, `text_source`, `transcript`, `frames`, `summary`, `qc`, `warnings` |
| `digest.md` | Readable transcript: header with source and coverage, timestamped body, frame list, summary, QC summary |
| `transcript.json/.md` | The raw transcription artefacts when ASR is used (same schema as `transcribe.py`) |
| `frames/` | The extracted frames and `index.json` |

Text sources are ordered by trustworthiness: user's official text > platform official subtitle track > local subtitle track > platform auto captions (requires `--allow-auto-captions`) > ASR. `assess_text` computes coverage and density, and **only declares a "reliable full text" when the timeline is reliable and coverage is ≥ 80%**, which is the only case where ASR is skipped; user-provided official text is always marked `reliable_full_text=false` with a notice that it was "not automatically compared with the video". The summary is extractive only: duplicate sentences are dropped, time buckets spread the picks across the whole video when a timeline is available, each picked sentence keeps its original timestamps and its source label (`asr` / `official`), and a combined summary identical to the speech summary is not rendered twice; **without a vision model it does not pretend to understand the picture**: `summary.visual.available=false`, the reason is written inside, and the picture only contributes frames for a human to inspect.


### Task status and subtitle export

Since v1.4, every product JSON carries a pair of top-level fields: `task_status` (`completed` / `partial` / `needs_review` / `failed`) and `task_reasons` (a list of reasons, written in Chinese). They answer "did this task actually complete", which is not the same question as the existing `status` / `qc.status` / `windows`:

| Value | Meaning |
|---|---|
| `completed` | The requested product exists and nothing is known to be missing |
| `partial` | A product exists, but its known coverage is less than requested: an online window lacks audio, the subtitles cover only part of the clip, or some files in a batch failed |
| `needs_review` | A product exists, but known signals say it may be untrustworthy: the timeline is unreliable, QC returned REVIEW, or the cross-check has a disagreement waiting for adjudication |
| `failed` | No usable product: no text/segments, QC returned ERROR, or every window failed |

`transcribe.py` / `extract_subs.py` / `ocr_subs.py` / `online_transcribe.py` / `merge_sources.py` / `video_digest.py` all write the pair; `batch_transcribe.py` writes it at the top level of `_batch/summary.json`. **Writing the MD and exit code 0 do not mean `completed`** — for example, an online transcription that lost a window still exits 0, but `task_status=partial`, with the reasons in `task_reasons`.

A segment-level timeline is enough to make subtitles: `to_subtitle.py` exports SRT / VTT straight from an existing JSON, without re-running ASR or changing the source JSON:

```powershell
python scripts/to_subtitle.py "out/01.json"                  # writes 01.srt + 01.vtt beside it
python scripts/to_subtitle.py "out/*.json" --format srt --out-dir subs
python scripts/to_subtitle.py "out/01.json" --force          # overwrite the existing same-named .srt/.vtt
```

Timestamps are rounded to whole milliseconds with `int(round(seconds × 1000))` and are not truncated past the hour; newlines inside a cue are collapsed to spaces (a blank line would cut the cue short), and VTT additionally escapes `&` / `<` / `>` / `-->`. Segments that cannot be represented (invalid, negative, non-finite, `e <= s`, out of order, empty text) are skipped and counted — **timestamps are never silently rewritten**; an existing same-named `.srt` is not overwritten by default (the source video may bring its own sidecar subtitle). Exit codes: 0 clean, 1 at least one file was written but some cues were skipped or an input failed, 2 nothing was written at all (including when the same-named `.srt` / `.vtt` already exists and `--force` was not given). Export **reads only the segment timeline of an existing JSON** and never re-runs ASR; when the JSON is `needs_review` / `partial` the subtitles are still written, but `to_subtitle.py` reports the source file's status and reasons, and the trustworthiness of the subtitles follows the source JSON.

#### How batch status relates to per-file status (v1.5)

`_batch/summary.json` written by `batch_transcribe.py` carries two layers of fact; do not read one as the other:

- `counts` (`ok` / `skipped` / `failed` / `timeout`) and `results[].status` are the **process layer**: did the child exit 0, is the artefact pair complete. Exit 0 + JSON/MD present only proves that "something was written".
- `task_counts` (`completed` / `partial` / `needs_review` / `failed`) and `results[].task_status` / `task_reasons` / `task_status_origin` are the **task layer**: the producer's verdict inherited verbatim from each file's JSON (`origin=declared`), or `failed` for a process-level failure (`origin=process`).

Top-level `task_status` is aggregated with the following fixed priority (`judge_task`; reasons are kept per file with the key and the cause):

| File situation | Batch `task_status` |
|---|---|
| Every file `completed` and the batch ran to the end | `completed` |
| Any file `needs_review`, unless every file failed | `needs_review` (takes precedence over `partial`) |
| Some files `failed` / `timeout` but others produced usable output, or any file `partial` | `partial` |
| Every file `failed` / `timeout`, or no input matched | `failed` |
| Batch interrupted (`finished=false`) | at least `partial`; an existing `needs_review` is kept |

So "`done: 3 ok`, exit code 0" and "batch `completed`" are not the same thing: a file that transcribed to empty text (`needs_review`) still counts as `ok` with exit code 0 at the process layer, but the batch is `needs_review`, the console prints a `task status:` line and tags the file with `task=needs_review`. Exit-code semantics stay as in v1.4 (1 = some file failed or timed out); **CI should decide on `task_status` in `summary.json`**.

Legacy JSON: artefacts written before v1.4 have no `task_status`. The batch does not treat "file exists" as `completed`; it infers from existing fields (`task_status_origin=inferred`): `error` or `qc.status=ERROR` → `failed`; empty segments, `timestamps=false`, QC REVIEW, `timeline.reliable=false` → `needs_review`; `timeline.incomplete` / non-empty `missing_intervals` → `partial`; non-empty segments with no negative signal → `completed` (still marked `inferred`, i.e. not declared by the producer). An artefact that declares `task_status=failed` is no longer treated as "done" and skipped forever; it is re-run next time.

#### Effect of missing HLS segments / discontinuities

Online fetching pulls segments by playlist position, so **a missing segment never shifts later audio earlier**: the gap is filled with silence in place, `timeline.incomplete=true`, `missing_intervals` lists the absolute ranges on the original video, `qc_check.py` raises `AUDIO WINDOW INCOMPLETE`, and the task status drops to `partial` (audio has holes but the timeline stays trustworthy). If a continuous run decodes to a length that does not match the requested range (typically a corrupt / undecodable segment), `timeline.reliable=false`, QC raises `TIMELINE UNRELIABLE` and the task status drops to `needs_review` — deliberately conservative: at that point there is no guarantee every sample sits at its original position, so a human should check. `EXT-X-DISCONTINUITY` and `EXT-X-MAP` changes split runs that are decoded separately and placed at their playlist positions; a window crossing such a boundary only produces a warning and does not change the status. v1.5 verified placement error ≤ 20 ms on real TS / fMP4 playlists generated with ffmpeg (PTS reset, sample-rate and channel changes, missing and corrupt segments) in `tests/run_media_unit.py`. **Discontinuity playlists on real online platforms have not been sampled specifically**; only the local real-media test is claimed here.

### Output format

The JSON from `transcribe.py` has segment-level timestamps only, no word-level `words`:

| Field | Meaning |
|---|---|
| `tag` / `engine` / `model` | Task label, engine, model directory name |
| `device` / `compute` | Device and precision actually used; `cpu` after a fallback |
| `duration` | Audio duration in seconds |
| `segments[]` | `s` / `e` / `t` per segment: start seconds, end seconds, text |
| `stats` | `chars_per_min` / `segs_per_min` / `punct_per_100` / `max_gap_s` / `tail_gap_s` |
| `load_s` / `asr_s` / `rtf_x` | Load time / pure inference time / real-time factor, **larger is faster** (`duration / asr_s`; the same 20 s clip runs at about 11× on GPU and 3.4× on CPU). `asr_s` excludes loading |
| `input` | v1.6: what the input was — `{"kind":"wav"}` / `{"kind":"decoded","source":…}` / `{"kind":"url","url":…,"platform":…,"method":…,"source_duration":…,"timeline":…}` |
| `params.beam_size` / `params.beam_size_source` | v1.6: the beam width actually used and its source (`explicit` / `cpu-default` / `gpu-default`) |
| `params.vocab` / `params.simplified` / `params.punct` | v1.6: glossary term count, traditional→simplified on/off, punctuation policy |
| `text_norm` | v1.6: `simplified_chars` / `punct` / `commas_added` / `raw_punct_per_100` / `applied` / `rule_punctuated` — what text post-processing did; `punct: none` when nothing happened |
| `fallback` / `fallback_load_s` | Non-null means a fallback happened, with the original exception; the latter is the load time already spent on the failed attempt |
| `error` | Failure reason, `null` on success |
| `task_status` / `task_reasons` | Whether the task really completed (`completed` / `partial` / `needs_review` / `failed`) and why; see [Task status and subtitle export](#task-status-and-subtitle-export) |

Extra fields in the online / digest artefacts (none of the original keys has moved; new keys are additive):

| Field | Appears in | Meaning |
|---|---|---|
| `source` | online_transcribe / digest | platform, title, original URL, adapter, subtitle tracks, status |
| `window` | online_transcribe | `start` / `end` / `seconds` / `requested_start` / `requested_end`: the processed range |
| `windows[]` / `failed_windows[]` | online_transcribe | per-window fetch method, coverage, bytes, elapsed time; a failed window is recorded without aborting |
| `schema_version` | digest | fixed `digest-1` |
| `range` | digest | processed range and timeline basis (always `original`) |
| `text_source` | digest | where the text came from — `asr` / `platform-subtitle` / `local-subtitle` / `user-file` / `none` — with confidence, coverage, `reliable_full_text` |
| `summary` | digest | four parts: `speech` / `official` / `visual` (false + reason when unavailable) / `combined` |
| `frames` | digest | frame count, directory, per-frame time and file |
| `qc` | digest / online_transcribe --qc | separate QC results for the ASR and for the text |
| `task_status` / `task_reasons` | all products | completion state and reasons (same table as above) |
| `timeline` | online_transcribe / media_stream | `reliable` / `incomplete` / `requested` / `audio_intervals` / `missing_intervals` / `audio_seconds` / `coverage_ratio` / `missing_segments` / `discontinuity_crossed`: which intervals of audio were actually obtained |


### The three post-run checks

| What to check | How to judge |
|---|---|
| First 30 seconds | Was the prompt read aloud into the transcript? Did intro phrasing slip in? Was the real opening swallowed whole? |
| Last 30 seconds | Did an invented "thanks everyone / thanks for watching" appear? Does the last segment's end time exceed the total audio duration? |
| Long gaps in the middle | Any gap > 8 seconds between adjacent segments: listen back, or compare that interval against an independent engine |

A negative "tail gap" is not a pass — it means hallucinated segments were added. These three are hard checks, not reference values.


## Configuration

There is **no config file and no API key or account**. Every parameter is a CLI flag. The only environment variable the scripts read is `PATH` (`transcribe.py` uses it to find CUDA DLL directories).

### extract_subs.py

| Flag | Default | Meaning |
|---|---|---|
| `--input` | required | One or more media files / directories / `http(s)` video links (v1.6) |
| `--out-dir` | required | Output directory (`<key>.json` / `.md` / `.srt`) |
| `--stream` | auto | Take the N-th subtitle stream (0-based, in human order) |
| `--lang` | auto | Accept only a text track in this language; refuse if none is found, **never switch silently** |
| `--no-sidecar` | off | Ignore a same-stem `.srt/.ass/.ssa/.vtt` in the same directory |
| `--recursive` | off | Descend into subdirectories |
| `--list` | off | List subtitle tracks only, extract nothing |
| `--force` | off | Re-extract even when output exists |
| `--timeout` | `120` | Per ffmpeg / ffprobe call, in seconds |
| `--ffmpeg` / `--ffprobe` | PATH | Explicit executables |
| `--cookies` / `--cookies-from-browser` | none | v1.6: for link inputs that need a login; path only, never printed |

### ocr_subs.py

| Flag | Default | Meaning |
|---|---|---|
| `--input` | required | One or more video files / directories |
| `--out-dir` | not needed with `--list` | Output directory (`<key>.json` / `.md`) |
| `--fps` | `1.0` | Sampled frames per second; runtime is strictly proportional |
| `--region` | `0.50,0.995` | Vertical search window, as a fraction of frame height |
| `--min-score` | `0.5` | Lines below this confidence are dropped outright |
| `--language` | `zh` | Which line to keep in bilingual subtitles: `zh` keeps Chinese and drops the translation, `en` the reverse. If nothing matches anywhere, everything is kept — a wrong flag never produces an empty transcript |
| `--no-band` | off | Skip subtitle band detection and read the whole `--region` (debugging only; it reads titles and watermarks too) |
| `--calib-frames` | `16` | Sample frames used to locate the subtitle band |
| `--max-frames` | `900` | Frame cap; beyond it the fps is lowered automatically and the output says so |
| `--list` | off | Probe for burned-in subtitles only, write nothing |
| `--recursive` / `--force` / `--timeout` / `--ffmpeg` / `--ffprobe` | as `extract_subs.py` | Recursion, re-run, timeout, executables |

### merge_sources.py

| Flag | Default | Meaning |
|---|---|---|
| `--heard` | required | The heard JSON (`transcribe.py` output) |
| `--seen` | required | The seen JSON (`extract_subs.py` or `ocr_subs.py` output) |
| `--out` | required | Report `.md` path; the same-named `.json` goes beside it |
| `--agree` | `0.85` | Similarity at or above this counts as agreement |
| `--near` | `0.55` | At or above this is "near"; below is "differ" |
| `--limit` | `40` | Max segments listed in the MD (the JSON has the full set) |
| `--title` | the heard tag | Report title |

### transcribe.py

| Flag | Default | Meaning |
|---|---|---|
| `--wav` | required | 16 kHz mono PCM WAV; since v1.6 also local video/audio files (ffmpeg decode) and `http(s)` links (whole fetch, ≤ 1800 s) |
| `--model` | required | CTranslate2 directory (5 files) |
| `--out` | required | Output `.json` path; the `.md` is written next to it |
| `--tag` | empty | Task label; defaults to the output file name |
| `--device` | `cuda` | `cuda` or `cpu` |
| `--compute` | automatic | `float16` on `cuda`, `int8` on `cpu` |
| `--language` | `auto` | Recognition language; `auto` lets the model detect it and injects no Chinese prompt. A wrong code is worse than none (an English clip forced through `zh` came back as hallucination and still reported completed) |
| `--beam-size` | automatic | v1.6: 5 on `cuda`, 1 on `cpu` (CPU default profile) unless given |
| `--vocab` | none | v1.6: glossary text file, one term per line (`#` comments), injected into `initial_prompt`; max 200 terms |
| `--punct` | `auto` | v1.6: `auto` rule punctuation only when the raw text has none / `rule` always / `off` |
| `--no-simplified` | off | v1.6: skip traditional→simplified normalisation |
| `--ffmpeg` | PATH | v1.6: decoder path for non-WAV / link inputs |
| `--keep-audio` | off | v1.6: keep the decoded 16 kHz temp WAV |
| `--cookies` / `--cookies-from-browser` | none | v1.6: for link inputs that need a login |
| `--min-silence` | `300` | VAD (voice activity detection) minimum silence, in ms |
| `--no-vad` | off | Disable VAD |
| `--no-prompt` | off | Disable `initial_prompt`. **Ablation only, never for production**: with it off, punctuation density collapses to nearly zero |
| `--hallucination-silence-threshold` | unset | Hallucination silence threshold, passed through to faster-whisper |
| `--cpu-threads` | `8` | CPU thread count |
| `--no-fallback` | off | Never fall back; report the CUDA error as-is |

### batch_transcribe.py

| Flag | Default | Meaning |
|---|---|---|
| `--input` | required | One or more directories, or explicit files |
| `--out-dir` | required | Output directory; `_batch/summary.json` also lives here |
| `--model` | empty | May be omitted with `--dry-run` |
| `--pattern` | WAV plus common video/audio containers | File-name pattern, case-insensitive; non-WAV matches are decoded automatically with ffmpeg, and a missing ffmpeg aborts before the run with a hint |
| `--recursive` | off | Descend into subdirectories |
| `--force` | off | Ignore existing output and re-run |
| `--dry-run` | off | Print the plan only |
| `--timeout` | `1800` | Per-file timeout in seconds |
| `--device` / `--compute` / `--language` | same as a single run | Passed through to `transcribe.py` |

### qc_check.py and check_env.py

| Flag | Default | Meaning |
|---|---|---|
| `qc_check.py files...` | required | JSON files or glob patterns |
| `qc_check.py --gap` | `8.0` | Long-gap threshold, strictly greater-than |
| `qc_check.py --tail` | `10.0` | Empty-tail warning threshold |
| `qc_check.py --json` | off | Machine-readable output |
| `check_env.py --models` | none | Model directories to verify, one or more |
| `check_env.py --json` | off | Machine-readable output |
| `check_env.py --infer-model` | none | v1.6: load this model and decode a real 1 s clip (applies the DLL-directory fix on CUDA) |

Since v1.6 `check_env.py` **runs a real probe**: ffmpeg renders a 0.3 s tone and ffprobe reads it back; failure is a `[FAIL]` — `ffmpeg -version` printing something proves nothing about decoding (a stub ffprobe on an ARM phone under proot passes the version check). On a machine without NVIDIA CUDA the GPU section stays quiet and only notes that CPU-only works. `ffmpeg_probe` and the optional `infer_probe` are in `--json`.

### cleanup.py (v1.6)

| Flag | Default | Meaning |
|---|---|---|
| `--yes` | off | Actually delete; **default is a dry-run that only lists** |
| `--dirs` | none | Scan one level of these directories for `*.part` / `*.tmp` / `*.lock` |
| `--wav` | off | Also list `*.wav` under `--dirs` |
| `--pycache` | off | Also list `__pycache__` inside the repository |
| `--model-dir` | none | Only when given explicitly; must contain `model.bin` + `config.json`; drive roots, home, the repo and the temp root are always refused |
| `--json` | off | Machine-readable output |

It only ever touches four categories: this tool's temp dirs (`%TEMP%/asr_window_*` etc.), scratch files under `--dirs`, `--pycache`, and an explicitly named model directory. **Never pip packages, pip/HF caches, or anything not on the list**; exit code 2 when something was refused.

### Online scripts (probe_media / media_stream / frame_grab / online_transcribe / video_digest)

The five scripts share one set of "source parameters": `--cookies PATH` / `--cookies-from-browser SPEC` / `--timeout` / `--retries` / `--prefer-height` / `--max-height` / `--defn` / `--proxy URL` / `--no-proxy` / `--ffmpeg`. Cookies are only ever passed as a path; **they are never printed and never written into artefacts**. Without `--proxy`, `HTTPS_PROXY` / `HTTP_PROXY` / `ALL_PROXY` is used automatically — ffmpeg does not read those variables itself, so they have to be handed over explicitly.

**probe_media.py**

| Flag | Default | Meaning |
|---|---|---|
| `target...` | required | Video URL or local file, one or more |
| `--json` | off | Output the full MediaInfo (26 keys) |
| `--all` | off | Run every adapter once, to see how each platform answers |
| `--list-platforms` | off | List the platform catalogue and tool availability, no network |
| `--out-dir` | empty | Write one `.json` per target, convenient for re-test comparison |
| `--no-network` | off | Local recognition only (for offline tests) |

**media_stream.py**

| Flag | Default | Meaning |
|---|---|---|
| `--list` | off | List only: renditions, segment count, encryption, duration |
| `--audio OUT.wav` | empty | Fetch one audio stretch, convert to 16 kHz mono WAV |
| `--start` / `--end` | 0 / end of video | Window start/end (seconds); single window max 1800 s |
| `--workers` | 4 | Segment concurrency (max 8) |
| `--probe-json` | empty | Reuse the `probe_media --json` result instead of resolving twice |
| `--keep-temp` | off | Keep temporary segments, for debugging |

**frame_grab.py**

| Flag | Default | Meaning |
|---|---|---|
| `--at 65,120` / `--at 1:30` | empty | Grab frames at specific time points |
| `--interval SEC` | empty | Cover `--start/--end` at an interval |
| `--count N` | 8 | Take N frames evenly spaced in the range |
| `--scene` | off | Grab on scene changes (FFmpeg scene detection locally; step sampling + dedup online) |
| `--reuse` | off | Reuse existing time points in `index.json`, no re-extraction |
| `--max-frames` | 120 | Count cap (hard cap 500) |
| `--no-dedup` / `--dedup-threshold` | off / 8.0 | Disable dedup / adjust the near-duplicate threshold |

**online_transcribe.py**

| Flag | Default | Meaning |
|---|---|---|
| `target` / `--out` / `--model` | required | Source, output JSON, CTranslate2 model directory |
| `--start` / `--end` / `--chunk` | 0 / end of video / 600 | Processed range and per-window seconds (max 1800) |
| `--device` / `--compute` / `--no-fallback` | same as `transcribe.py` | The model loads once, windows are transcribed one by one |
| `--audio-dir` / `--keep-audio` | temp directory / off | Where window audio is written; deleted after transcription by default |
| `--qc` | off | Run `qc_check` afterwards and write the result into the `qc` block |

**video_digest.py**

| Flag | Default | Meaning |
|---|---|---|
| `--mode auto` | auto | `auto` decides ASR from reliable text; `transcript` forces text; `frames` grabs the picture only; `official` accepts only official text |
| `--text-source` | auto | `asr` / `subtitle` / `file` |
| `--official-text PATH` | empty | User-provided official text (plain text or subtitle file) |
| `--allow-auto-captions` | off | Allow platform machine-recognised captions to stand in for ASR (refused by default) |
| `--frames N` / `--no-frames` | 8 / off | Frame count; with `--mode frames` a grab always happens |
| `--summary-chars` / `--summary-sentences` | 600 / 6 | Extractive summary caps on characters and sentences |

**to_subtitle.py**

| Flag | Default | Meaning |
|---|---|---|
| `inputs...` | required | One or more product JSONs (transcribe / online_transcribe / extract_subs / ocr_subs / digest all work) |
| `--out-dir` | empty | Write the subtitles to this directory; defaults to the same directory as the JSON |
| `--format` | `both` | `srt` / `vtt` / `both` |
| `--force` | off | Overwrite an existing same-named `.srt` / `.vtt`; by default it does not overwrite, because the file could be the source video's own subtitles |
| `--json` | off | Machine-readable report |


## Project structure

```text
asr-transcription/
├── SKILL.md                  # main file (179 lines): trigger conditions + dual local/online workflow + routing table + three hard rules
├── README.md / README_EN.md  # this file and the Chinese original
├── ROADMAP.md                # version log, conditional items, red lines, maintenance checks
├── NOTICE.md                 # scope of the licence and third-party attribution
├── LICENSE                   # MIT
├── facts.md                  # single source of truth for the README numbers
├── requirements.txt          # version pins for the hearing path
├── requirements-ocr.txt      # version pins for the seeing path
├── references/               # 13 files, routed by problem, one at a time
│   ├── 01-selection.md       # selection, five-question decision, reference magnitudes
│   ├── 02-workflow.md        # standard workflow, material sources, batch engineering
│   ├── 03-parameters.md      # parameters, GPU DLLs, fallback, version pins
│   ├── 04-quality.md         # QC, the three checks, references, hallucination shapes
│   ├── 05-vocabulary.md      # proper nouns
│   ├── 06-environment.md     # environment, resource guardrails, installs and downloads
│   ├── 07-pitfalls.md        # pitfall list
│   ├── 08-methodology.md     # methodology limits, unresolved items
│   ├── 09-attribution.md     # third-party attribution (the full version of the tables here)
│   ├── 10-commands.md        # command cheat sheet (bash + PowerShell)
│   ├── 11-platforms.md       # platform support matrix: measured grading, evidence, re-test commands
│   ├── 12-online-video.md    # online path: resolution, HLS features, windowed use, cost
│   └── 13-official-text.md   # text source priority, coverage checks, summary semantics
├── adapters/                 # online platform layer (mostly standard library, 12 modules in total)
│   ├── base.py               # MediaInfo 26-key contract, status constants, redaction, normalisation
│   ├── net.py                # HTTP GET/HEAD, timeout retries, size caps, JSONP
│   ├── crypto.py             # pure-Python AES-128-CBC (HLS decryption and CCTV Video signing)
│   ├── hls.py                # m3u8 parsing: master/media, MAP, BYTERANGE, AES-128, windows
│   ├── registry.py           # target dispatch, platform catalogue, manual-import hints, failure isolation
│   ├── ytdlp_adapter.py      # generic base: yt-dlp module first, CLI fallback, error classification
│   ├── yangshipin_adapter.py # CCTV Video specific (short link → playvinfo → cKey signature)
│   ├── cctv_adapter.py       # CCTV.com specific (page guid → vdn API, yt-dlp as fallback)
│   ├── direct_adapter.py     # m3u8 / mpd / direct-link video and audio
│   ├── local_adapter.py      # local files: ffprobe metadata + same-directory subtitles
│   ├── tools.py              # executable discovery, subprocess wrapper
│   └── __init__.py           # package exports: resolve / resolve_all / list_platforms
├── scripts/
│   ├── extract_subs.py       # seeing: extract a text subtitle track, same schema JSON + MD
│   ├── ocr_subs.py           # seeing: on-screen hard-subtitle OCR (PP-OCR, lower half frame by frame)
│   ├── merge_sources.py      # hearing/seeing cross-check, list only the disagreeing segments
│   ├── transcribe.py         # hearing: transcription, JSON + MD (v1.6: video/link input, CPU default profile, glossary)
│   ├── text_norm.py          # v1.6: hand-written 616-entry traditional→simplified table + rule punctuation; Chinese only, sentence-final marks and connective commas only
│   ├── batch_transcribe.py   # serial batch runner
│   ├── qc_check.py           # input validation + four coarse metrics + three checks (window-aware)
│   ├── check_env.py          # read-only environment check (v1.6: real ffmpeg probe, optional real inference, quiet on CPU-only)
│   ├── cleanup.py            # v1.6: remove this tool's temp dirs / scratch / an explicit model dir; dry-run by default
│   ├── probe_media.py        # online: parse only, download volume zero
│   ├── media_stream.py       # online: windowed audio / single frame, never the whole video
│   ├── frame_grab.py         # frame grabbing: time point/interval/count/scene + dedup + index
│   ├── online_transcribe.py  # online on-demand transcription: reuses transcribe's model and fallback
│   ├── video_digest.py       # orchestration: text first → ASR → frames → summary → QC
│   ├── task_status.py        # shared four-state task status (completed/partial/needs_review/failed)
│   └── to_subtitle.py        # export SRT/VTT from an existing JSON, no re-running ASR, no editing the source JSON
├── tests/                    # sixteen zero-dependency offline suites (2581) + one ffmpeg-backed real-media suite (220)
└── docs/
    ├── 实测报告_20261130_新闻周刊.md  # v1.6: ARM phone proot CPU-only field report and issue list (PR #2; v1.6 fixes follow it)
    ├── 转写经验_通用版.md      # the unsplit original notes; references win when they conflict
    ├── 字幕识别与OCR_调研与设计.md  # three routes and measurements; subtitle track → v0.6, hard subtitles → v0.7
    ├── 参考项目评估_native-subtitle-quote-image.md  # upstream portability review (band detection, frame difference)
    └── 融合架构.md            # v1.3: eight-layer abstraction, video-digest migrated/not migrated, key decisions
```

Three loading levels: `name` + `description` always resident → `SKILL.md` after the trigger → one `references/` file on demand. Scripts execute directly; they never need to enter the context window.

## Development

### Tests

```powershell
python -m compileall -q scripts tests adapters
python tests/run_smoke.py            # QC contract: 43 input classes x text/JSON
python tests/run_transcribe_unit.py  # fallback decision, timing semantics, atomic artefact write
python tests/run_subs_unit.py        # subtitle parsing, track selection, sidecar fallback
python tests/run_batch_unit.py       # batch planning, skip criteria, end-to-end integration
python tests/run_ocr_unit.py         # text cleanup, subtitle band detection, cue merging
python tests/run_merge_unit.py       # alignment, similarity grading, time offset, report shape
python tests/run_adapters_unit.py    # AES vectors, MediaInfo contract, m3u8, adapter dispatch
python tests/run_stream_unit.py      # windowed fetching, routing, missing segments, HLS decoding parameters
python tests/run_frames_unit.py      # frame planning, dedup, index, reuse
python tests/run_digest_unit.py      # subtitle parsing, coverage assessment, summary, QC window semantics
python tests/run_online_unit.py      # online on-demand transcription: window planning, task status, timeline aggregation
python tests/run_status_unit.py      # task_status vocabulary and the per-script judge_task matrix
python tests/run_subtitle_unit.py    # JSON→SRT/VTT: millisecond rounding, bad-cue skipping, no overwrite, source untouched
python tests/run_batch_status_unit.py  # batch inherits per-file task_status (scenarios A–H, asserts summary.json)
python tests/run_skillmeta_unit.py   # SKILL.md frontmatter: unquoted values must not contain ": ", description ≤ 1024, must parse as YAML
python tests/run_v16_unit.py         # v1.6: t2s/punctuation, CPU default beam, glossary, video/link input, extract_subs links, check_env probe, cleanup refusals
python tests/run_media_unit.py       # needs local ffmpeg: real TS/fMP4 playlists with discontinuity, missing segments, SRT/VTT parsing
```

Actual run result (2026-11-30, Windows / Python 3.13.3 / ffmpeg N-125829):

```text
43 cases x (text + --json), 1183 assertions, 0 failures.
43 assertions, 0 failures.
79 assertions, 0 failures.
145 assertions, 0 failures.
155 assertions, 0 failures.
106 assertions, 0 failures.
74 assertions, 0 failures.
126 assertions, 0 failures.
174 assertions, 0 failures.
63 assertions, 0 failures.
130 assertions, 0 failures.
53 assertions, 0 failures.
46 assertions, 0 failures.
69 assertions, 0 failures.
21 assertions, 0 failures.   (run_skillmeta_unit.py)
114 assertions, 0 failures.  (run_v16_unit.py; extra real decode/probe cases when ffmpeg exists)
220 assertions, 0 failures.   (run_media_unit.py, real ffmpeg media)
(2581 offline assertions across sixteen suites; 2801 with the media suite; 0 failures)
```

`run_skillmeta_unit.py` is the v1.6 regression: SKILL.md's `description` once contained `video links: resolving` inside an unquoted value, so YAML read it as a nested mapping and the whole frontmatter failed with `mapping values are not allowed in this context` — the Skill loaded silently nowhere (PR #1 added the quotes). Run against the old SKILL.md at `8e3a5a1` the suite reproduces exactly that error. `run_v16_unit.py` uses no network and no model; platform links are checked with a mocked `media_stream.probe` for the "stream URL + safe headers" assembly, and real platforms are only run manually before a release.

None of the sixteen offline suites needs network, a model, a GPU or ffmpeg. The batch end-to-end case drives `main()` with a fake `transcribe.py`, covering success, failure, skip, retry after a fix, and half-written artefacts; `run_batch_status_unit.py` uses the same fake driver for scenarios A–H and asserts on the final `_batch/summary.json` (all clean / one file `needs_review` / partial failure / reasons preserved / all failed / interrupted mid-way / legacy JSON / incomplete artefacts); the subtitle unit test points `ffprobe` at a non-existent program to verify that a sidecar subtitle still produces a transcript without a probe; the OCR, cross-check and five online suites only test pure functions or mock HTTP/ffmpeg, so they run whether or not the OCR runtime or yt-dlp is installed; `run_subtitle_unit.py` even checks the sha256 of the source JSON, confirming that export does not modify the original file.

`run_media_unit.py` is a different layer: it generates TS playlists with `EXT-X-DISCONTINUITY` (AAC 48 kHz mono → 44.1 kHz stereo, PTS reset) and fMP4 playlists (`EXT-X-MAP` change) with ffmpeg on the fly, serves them over loopback HTTP, decodes them with the real `media_stream.fetch_audio`, and checks timeline placement against audio blocks that change frequency every two seconds; missing and corrupt segments are carried through `online_transcribe` aggregation and `qc_check`. The ASR step in it is a fake model (MOCK) — **it is not an online-platform verification**; without ffmpeg it prints `SKIPPED` and exits 0.

### The "false green" trap on Windows

The test harness injects `PYTHONUTF8=1` and `PYTHONIOENCODING=utf-8` into child processes; otherwise a Chinese Windows console decodes as GBK, and the tests fail on encoding instead of logic. The price: **green on this machine does not mean green in a clean environment**.

For any change that touches the console or subprocesses, clear both variables and run again before committing:

```powershell
Remove-Item Env:PYTHONUTF8, Env:PYTHONIOENCODING -ErrorAction SilentlyContinue
python tests/run_smoke.py
```

That injection only covers the **child** process. The parent (the harness itself) still decodes the child's output using the host locale. A Chinese Windows box is cp936, and GitHub Actions' `windows-latest` is **cp1252**; both raise `UnicodeDecodeError` on UTF-8 Chinese. When `subprocess.run(..., text=True)` has no `encoding`, the decode fails inside the reader thread, the exception is swallowed, `stdout` becomes `None`, and the error you finally see is an unrelated `TypeError: argument of type 'NoneType' is not iterable`.

So the rule is: **every `capture_output` + `text=True` call must pass `encoding="utf-8", errors="replace"` explicitly** and never rely on the host locale; use `r.stdout or ""` when consuming it. v1.6's `run_v16_unit.py` missed this, was green locally thanks to `PYTHONUTF8=1`, and went red on CI under cp1252 (run `46396520202`).

### Red lines

1. **Never break existing `--json` keys**: `error` / `red` / `warn` / `duration` / `has_timestamps` / `note` and all metric keys stay. New fields are additive only.
2. **No hard dependencies, no network, no uploading material**: tests must stay zero-dependency and repeatable offline. yt-dlp is an **optional external tool**, not a hard dependency; `adapters/` and the online tests never touch the network.
3. **No audio, model weights, transcripts, credentials, or absolute local paths in the repository.**
4. **Keep `SKILL.md` lean** (now 179 lines): new details go down to `references/`, architecture notes go to `README.md`, and version planning goes to `ROADMAP.md`.
5. **ERROR ≠ a wrong transcript**: ERROR is an input-data problem; RED needs human review. Neither may be described as "the transcript was wrong".

Details in [`ROADMAP.md`](ROADMAP.md) section 3 and [`references/08-methodology.md`](references/08-methodology.md).


## FAQ

**Q: `check_env.py` says the DLL files exist, but running immediately fails with `cublas64_12.dll not found`?**
A: Existing files do not mean loadable. cuBLAS / cuDNN usually live under the **user-level** `site-packages`, not the interpreter directory. First confirm the path with `python -c "import site; print(site.getusersitepackages())"`, then check whether the directory reported by `check_env.py` is on `PATH`. If it still does not work, run one real inference to verify instead of trusting the file listing.

**Q: `pip install av` installed 19.x and `decode_audio` now errors?**
A: Pin to `av<19`. faster-whisper 1.2.1 does not ship PyAV 19 support in that release (upstream main has the fix, but it was not shipped with this release). For the same reason, Python 3.14 is out of scope.

**Q: Why is there no `--word-timestamps`?**
A: `transcribe.py` outputs segment-level `s` / `e` / `t` only and never writes `words`. Keeping a flag that only affects decoding and does not change the output would make people believe they have word timestamps, so it was removed. Word timestamps and speaker diarisation remain item C3 in `ROADMAP.md`, unscheduled; since v1.4, SRT / VTT can be exported from the segment-level JSON with `scripts/to_subtitle.py` (export does not turn segment-level timestamps into word-level ones).

**Q: `--json` redirected to a file cannot be read by other tools?**
A: Since v0.4.3, non-TTY output is forced to UTF-8. Older versions emitted GBK bytes on Chinese Windows, which is not valid JSON. Upgrade to v0.4.3 or newer; TTY output still uses the local code page, so on-screen display is unaffected.

**Q: I pressed Ctrl+C halfway through a batch; will a re-run transcribe everything again?**
A: No. The criterion is the artefacts themselves: `<key>.json` parses, has no `error`, contains `segments` and `duration`, and `<key>.md` exists and is non-empty. If both finished files are there, skip; a file with only JSON and no MD is retried.

**Q: One file clearly failed, yet re-runs keep skipping it?**
A: Fixed in v0.5.1. `--force` now renames both the JSON and the MD to `.prev`, so after a failure there is no old artefact on the live path and the next round retries. If you are still on v0.5 or older, delete that stale `.json` and `.md` first.

**Q: Can you give an accuracy figure?**
A: No. Accuracy needs a human, character-by-character reference as the denominator. Without one, only "where the two sides differ" plus manual spot-listening is reported. On-screen subtitle OCR is supporting evidence only and cannot serve as word-level ground truth.

**Q: Does it support mp3 / m4a?**
A: Two cases. A single run of `transcribe.py` only accepts 16 kHz mono WAV, so convert first with `ffmpeg -i in.m4a -vn -ac 1 -ar 16000 -c:a pcm_s16le out.wav`. Since v1.3 `batch_transcribe.py` decodes `.m4a/.mp3/.mp4/.mov/.mkv/.flac` to WAV by itself (under `_batch/audio/`, reused on re-runs), so `--pattern "*.m4a"` does work for batch. The only failure mode left is a batch matching non-WAV files on a machine without ffmpeg: it stops before starting with exit code 2.

**Q: The parse failed — does that mean the video is gone?**

A: No. Check status first: needs_cookie means the platform wants a logged-in session, unsupported means there is no usable resolution path (Kuaishou, WeChat Channels — screen-record or use a local file), error means the parser itself reported an error (site redesign, anti-bot, expiry), and partial means a stream was obtained but the metadata is incomplete. The four mean different things; do not write "no playback address was obtained" as "the video does not exist".

**Q: Will processing one online video download the whole thing?**

A: Not by default. probe_media only parses; online_transcribe.py fetches only the audio in --start/--end (a 41-minute programme is about 350 MB whole, while a two-minute window is 1–3 MB); frame_grab.py downloads one segment per frame. media_stream.py caps a single window at 1800 seconds and reports an error beyond that so you split the window — it never quietly downloads a large file.


## Known limitations

### Verified platforms

| Environment | Status | Notes |
|---|---|---|
| Windows 11 + Python 3.13 + NVIDIA GPU (CUDA 12.x / cuDNN 9, ≥ 8 GB VRAM) | **Measured** | All scripts, the main pipeline and the QC regression all ran on this configuration |
| Same machine, CPU only (`--device cpu --compute int8`) | **Measured for single and batch** | About 2.6–2.9× real time (turbo; default beam is 1 since v1.6); the QC regression set is mostly GPU batches |
| ARM phone under proot, CPU only (small model) | **One community field report** (PR #2, `docs/实测报告_20261130_新闻周刊.md`) | 180 s of audio in 354 s; v1.6 added punctuation/t2s, the CPU default profile and the real check_env probe because of it. **Not the maintainer's verified environment** |
| Windows 10 / other NVIDIA GPUs / < 6 GB VRAM | Not verified | Re-check against `references/06-environment.md`; when VRAM is short, switch to turbo or CPU |
| Linux / macOS / AMD / Intel GPU | Not verified, not recommended to copy | DLL directories, PowerShell examples and user-level `site-packages` paths are all Windows-specific; since v1.6 `check_env.py` disk roots and the CPU-only branch no longer assume Windows |
| Python 3.14 / PyAV 19 / torch-based large models | Out of scope | Version pins in `references/03-parameters.md` |

### Online platform support

Online resolution results are graded by **actual measurement**, never padded with "theoretically supported" (full evidence, re-test commands and caveats in [references/11-platforms.md](references/11-platforms.md)):

| Grade | Platforms | Current state |
|---|---|---|
| Verified | CCTV Video, Bilibili, Weibo, CCTV.com, YouTube | Real links ran metadata / streams / subtitles / audio / frames; **Bilibili (5–25 s) and CCTV Video (60–75 s) really ran an online windowed transcription**, and frame extraction really ran on both; the other platforms have not been run one by one; CCTV Video and CCTV.com are two independent adapters |
| Partially supported | Tencent Video | Gets a 720p direct link, but the title is a placeholder and the duration is missing; use it only as "there is a stream" |
| Needs a login cookie | Douyin, Xigua, Youku, Vimeo | The adapter reports `needs_cookie` explicitly; `--cookies` can be passed as needed; success is never faked |
| Currently failing | Xiaohongshu, iQIYI | Anti-bot / site redesign; reports a resolution error and waits for upstream or a dedicated solution |
| Manual import | Kuaishou, WeChat Channels | No usable resolution path; the user gets a screen-record/local-import hint, and transcription capability is unaffected |

Platforms such as Kuaishou and WeChat Channels are **not "unable to transcribe video"** — only the playback address cannot be obtained: after downloading locally or screen-recording, process it through the local-file workflow and the result is the same.


### Capability boundaries

- **Segment-level timestamps only.** No word-level `words`, no speaker diarisation. SRT / VTT can be exported from the segment-level JSON with `scripts/to_subtitle.py` (since v1.4), but export only changes the container and does not give word-level timing; the `.srt` produced by subtitle-track extraction comes from the source file, not from transcription.
- **"Seeing" has two grades, both with boundaries.** With a text subtitle track or a sidecar `.srt/.ass/.ssa/.vtt`, `extract_subs.py` extracts directly with zero inference (`engine=subtitle-track`); without one it falls to `ocr_subs.py` frame-by-frame OCR (`engine=ocr`). **Bitmap subtitle tracks (PGS/VobSub/DVB), vertical text, styled captions and occluded text are still unreadable**; OCR reads only the lower half of the picture, so subtitles at the top are not found. Text overlaid on the **same line** as the subtitle cannot be separated either — splitting by vertical position separates different lines, not two pieces of text inside one line; what can be separated is the kind of fixed set-dressing that sits on its own line and changes more slowly than the dialogue (bullet lists, chapter labels, flowcharts), removed by change cadence, 50 runs across 6 clips; but a chart that changes on every frame still leaks through (7 of 25 clips). It is slower than transcription (about 0.38 s per frame) and needs the OCR runtime installed separately — without it that script fails loudly and exits, and the other five scripts are unaffected.
- **Text that is too small is read inaccurately.** On material such as 640×360 a line is only a dozen-odd pixels tall, and the same subtitle reads differently under two paddings (measured agreement 0.815). Its output is still usable, but the error rate is clearly higher than on 720p/1080p vertical video.
- **Hearing has almost no resistance to English proper nouns.** In 25 Chinese interview videos, `RAG` was heard as `RIG` / `REG` **32 times**, and `DeepSeek`, `LangChain`, `Claude` were **never once spelled right**; OCR on the same material got them 6 / 6 / 4 times. English abbreviations must be filled back from "seeing" or a glossary — an ASR-only draft will always be wrong.
- **Fast mixed Chinese/English speech can make a whole passage vanish.** One measured **17.66 s** stretch of speech produced not a single character, with normal loudness (−18.2 dB, the same as the surrounding audio), and still produced nothing when re-run with VAD disabled, while the picture carried subtitles for exactly that stretch. Only the LONG GAP check in `qc_check.py` finds it automatically — long gaps must be re-listened; that is not optional.
- **Long films with long music-only shots repeat whole passages.** The 158-minute *A City of Sadness* (《悲情城市》) has 8 passages, 1066 characters, in which the same word filled an entire 30-second window (the worst passage is 222 characters of "北京"); the first 45 seconds of a 10-minute slice of *Darkest Hour* (《至暗时刻》) is a loop of "不". Re-running that stretch alone with VAD off only swaps "不" for "呃" — **it is not VAD's fault**. `qc_check.py` gained a REPEAT LOOP check that reports the timestamp and character count; those stretches can only be marked unknown, never treated as a transcript. It never appeared in the 25 short interviews, so short material cannot expose this boundary.
- **Hearing and seeing must use the same writing system before they can be cross-checked.** With English audio and Chinese subtitles (*Darkest Hour*: 4% Chinese characters on the heard side, 96% on the seen side), 0 of 98 segments agreed and the median similarity was 0.000. `merge_sources.py` now states plainly that "the two sides are not the same writing system" and suggests using each on its own, instead of misleadingly suggesting "they might not be the same file".
- **Two-line subtitles require a wider crop, and the price is time.** For Chinese-English bilingual subtitles, or one sentence wrapped onto two lines, a tight crop of the subtitle band makes PP-OCR fuse the two lines into one box and read garbage; detecting over the whole lower half separates them, after which `--language` drops the translation (136 lines removed from *Once a Thief* (《纵横四海》), 342 from *Darkest Hour*; the misread "这黑每幅画都过于万" becomes "这里每幅画都过千万"). The same 10-minute clip goes from 27 s to about 4.5 minutes; single-line subtitles do not take this path and keep their speed.
- **On-screen cards in documentaries leak into the OCR transcript.** Over 10 minutes of *Renjian Shi* (《人间世》), OCR produced 46% more characters than hearing (1340 vs 916), and same-language cross-check median similarity was only 0.667 (about 0.90 on short interviews); the ceiling of cross-checking is set by the quality of "seeing".
- **Cross-checking aligns, it does not adjudicate.** `merge_sources.py` reports "which segments the two sides disagree on"; deciding who is right means going back to the audio and the picture. It produces no merged transcript and automatically edits neither side. When an input timeline is invalid (negative start, `end < start`, out of order, non-finite values) it **refuses outright and points to the QC step first**, instead of quietly clamping with `max(e, s)` and sorting as it used to; mild overlap is still allowed, because QC treats that as review, not error.
- **Fixed set-dressing removal targets "that stay", not "that sentence".** The old implementation deleted every occurrence of identical text, so a bullet card that stayed for 15 seconds also erased the same sentence spoken later (reproduced with the before/after code). Now only the `(slot, frame)` occurrences judged to be long stays are removed. **Cost**: bullet fragments scattered into adjacent slots that stay for only 1 frame each (e.g. `亮点6/7` in `new2/14`) leak back, and that clip measured 1031 → 1100 characters. This is a boundary that pure pixel methods cannot separate; the over-wide rule is not coming back to cover it — leaving visible text is better than silently deleting real dialogue.
- **Long-video OCR is sampling, not a complete subtitle transcript.** `--max-frames 900` drops a 158-minute film to 0.095 fps; see [Long videos and the sampling cap](#long-videos-and-the-sampling-cap); below 0.5 fps the artefact, the MD header and the console all flag it clearly.
- **A single-file failure leaves nothing on disk.** Calling `transcribe.py` directly on a failing input produces no artefact; only the exit code tells you. Batch covers it (`_batch/summary.json` records the exit code and the error tail); the single-file case remains C4 in `ROADMAP.md`.
- **No accuracy claims.** No human reference, no number — a hard rule, not modesty.
- **SenseVoice is a second opinion only.** Its output has no usable timestamps, and it is clearly weaker on mixed Chinese/English proper nouns; it cannot produce a formal transcript on its own.
- **You download the models yourself.** The repository contains no weights, no audio, and no credentials of any kind.
- **No directory-level summary report.** `_batch/summary.json` is per file; there are no cross-directory statistics.

- **Official transcripts on web pages are not fetched automatically.** Finding an article on the same topic, or a "transcript" on the page, does not count — it may be a different episode, may cover only one segment, and may have no timeline. Official text must be downloaded or copied into a file by the user and passed with `--official-text`; the artefact marks it `user-file` and `reliable_full_text=false` (not automatically compared with the video).
- **Online subtitles are used as text only.** Their segment-level JSON can equally be exported to SRT / VTT with `to_subtitle.py`; platform subtitle tracks may carry signatures and expiry, so the artefact records only the language, name, format and host, never the full URL.
- **DASH (.mpd) is not parsed in-house.** It is handed to FFmpeg, and probe_media marks it partially supported; only HLS goes through the in-house windowed fetch.
- **Online resolution is affected by site redesigns.** A link that works today may report error tomorrow; that is a parser problem, not a disappearing video. Re-run `probe_media --json` to see the exact error class.
- **Tencent Video metadata is untrustworthy**; Xiaohongshu and iQIYI currently fail to resolve — for these, do not read "could not obtain" as "the video has no content".


### Long videos and the sampling cap

`ocr_subs.py` samples at 1 fps by default and has a **hard cap of 900 frames** (so a long film cannot drag the runtime out of control). Past the cap the rate is lowered automatically:

| Length | Actual sampling | One frame every | Verdict |
|---|---|---|---|
| 10 min | 1 fps | 1 s | normal |
| 30 min | 0.5 fps | 2 s | **low coverage** |
| 60 min | 0.25 fps | 4 s | **low coverage** |
| 158 min | 0.095 fps | 10.5 s | **low coverage** |

Normal dialogue subtitles change every 2–3 seconds, so **anything below 0.5 fps necessarily misses cues**. Therefore "it finished" does not mean "the subtitles were read completely": below the threshold, `params.low_coverage`, the MD header and the console all mark the output clearly, and this transcript can only be treated as a sample, not a complete subtitle transcript.

To extract completely, slice first and run each part separately:

```bash
ffmpeg -v error -ss 0    -t 900 -i "movie.mp4" -c copy p1.mp4
ffmpeg -v error -ss 900  -t 900 -i "movie.mp4" -c copy p2.mp4
python scripts/ocr_subs.py --input p1.mp4 p2.mp4 --out-dir out --language zh
```

Each part's JSON timeline starts at 0, so when joining, add that part's start offset in seconds to the later part's timestamps; `-ss` placed before `-i` seeks by keyframe and can be 1–2 seconds off. Slicing shorter (each part ≤ 15 minutes) keeps 1 fps. The 900-frame cap is a runtime safeguard, not a completeness guarantee — this boundary is written into the artefact, not hidden in the code.

### Limits of the performance numbers

| Setup | Real-time factor | RAM increase | VRAM increase | Can produce a formal transcript alone |
|---|---|---|---|---|
| turbo / GPU | about 19× | about 1.2–1.6 GB | about 1.9–2.1 GB | Yes |
| large-v3 / GPU | about 6× | about 3.0–3.1 GB | about 3.8–3.9 GB | Yes, but expensive; hard-case review only |
| turbo / CPU | about 2.6–2.9× | about 1.4–1.5 GB | 0 | Slow |
| SenseVoice q8 GGUF / CPU | about 27–28× | about 0.36–0.37 GB | 0 | Preview / comparison / missing-segment hints |

Source: measured on one machine on 2026-11-05, **4 clips** of Chinese speech (1.31 / 1.50 / 2.12 / 3.90 minutes), **28 runs across 9 configurations**, with about ±30% variance. The sample is in the single digits, so it can only indicate relative order; **it is not a cross-machine benchmark**, and does not extrapolate to meetings or read-aloud material. Long audio was measured separately on 2026-11-06: a 44.2-minute documentary took 91.9 s (28.9×) and a 158.5-minute film 172.8 s (55.0×), neither failed, and VRAM did not grow with duration; both consist of long music/silence stretches, so the higher ratios do not imply fast speech. Full table and definitions in `references/01-selection.md` §1.7.

## Third-party projects and licenses

This repository trains and publishes no models; it only calls the projects below inside the workflow. **Code licences and model-weight licences are two separate things**; before commercial use, check the current official repository and model card. The full register (with verification dates and caveats) is in [`references/09-attribution.md`](references/09-attribution.md).

### Main pipeline actually used

| Project / model | Maintainer | URL | Licence | Used for |
|---|---|---|---|---|
| OpenAI Whisper (`large-v3`, `large-v3-turbo` weights) | OpenAI | https://github.com/openai/whisper | MIT | Main model weights; turbo is a decoder-pruned large-v3 |
| faster-whisper | SYSTRAN | https://github.com/SYSTRAN/faster-whisper | MIT | Main engine and all transcription parameters |
| CTranslate2 | OpenNMT | https://github.com/OpenNMT/CTranslate2 | MIT | Inference backend for faster-whisper |
| PyAV (`av`) | PyAV-Org | https://github.com/PyAV-Org/PyAV | BSD-3-Clause | Audio decoding; dependency pinned to `av<19` |
| CUDA / cuBLAS / cuDNN | NVIDIA | https://developer.nvidia.com/ | NVIDIA proprietary | GPU inference operator libraries |

### Supplementary and comparison (actually tested)

| Project / model | Maintainer | URL | Licence | Used for |
|---|---|---|---|---|
| SenseVoice / `SenseVoiceSmall` | QwenAudio (formerly FunAudioLLM; repo moved) | https://github.com/QwenAudio/SenseVoice | **Code MIT / weights `license: other` (FunASR Model License)** | CPU-only independent second opinion |
| FunASR | modelscope (Alibaba DAMO speech team) | https://github.com/modelscope/FunASR | MIT | GGUF runtime, VAD, punctuation, hotword pipeline |
| FunASR llama.cpp runtime | published by modelscope/FunASR | https://github.com/modelscope/FunASR/releases | follows FunASR (MIT) | Windows binaries such as `llama-funasr-sensevoice.exe` |
| llama.cpp / GGUF | ggml-org | https://github.com/ggml-org/llama.cpp | MIT | q8 quantised model and runtime base |
| sherpa-onnx | k2-fsa | https://github.com/k2-fsa/sherpa-onnx | Apache-2.0 | int8 ONNX comparison for SenseVoice / Paraformer |
| Paraformer | modelscope/FunASR (Alibaba DAMO) | https://github.com/modelscope/FunASR | Code MIT / weights per model card | "No punctuation" comparison; not recommended alone |
| video-digest | ChenChen913 (the author of this project) | https://github.com/ChenChen913/video-digest | MIT | Architecture reference for v1.3: CCTV Video signing algorithm, official-text priority, three-layer routing; not installed as a dependency, and its destructive cleanup scripts were not migrated |

### Mentioned during selection, not adopted

| Project | Maintainer | URL | Licence |
|---|---|---|---|
| Qwen3-ASR | QwenLM (Alibaba Cloud Qwen team) | https://github.com/QwenLM/Qwen3-ASR | Apache-2.0 |
| WhisperX | `m-bain` (individual project) | https://github.com/m-bain/whisperX | BSD-2-Clause |
| whisper.cpp | ggml-org | https://github.com/ggml-org/whisper.cpp | MIT |
| PyTorch / Transformers / vLLM | their respective open-source organisations | official documentation | per-project licences; this repository explicitly **does not install** them |

### Seeing: subtitles and OCR

| Project / model | Maintainer | URL | Licence | Used for |
|---|---|---|---|---|
| RapidOCR | RapidAI | https://github.com/RapidAI/RapidOCR | Apache-2.0 | Detection + recognition wrapper in `ocr_subs.py`, models included |
| PP-OCRv3 (`ch_PP-OCRv3_det` / `_rec` / `ch_ppocr_mobile_v2.0_cls`) | PaddleOCR team, Baidu | https://github.com/PaddlePaddle/PaddleOCR | Apache-2.0 | The three ONNX files shipped inside the RapidOCR wheel, 13.08 MB in total |

Those three ONNX files are **weights**, used under the Apache-2.0 terms above; RapidOCR's wrapper code is also Apache-2.0. The repository itself redistributes no model files — they are installed by `pip install`.

### General tools and platforms

| Project | Maintainer | URL | Licence | Used for |
|---|---|---|---|---|
| FFmpeg / ffprobe | FFmpeg project | https://www.ffmpeg.org/ | LGPL / GPL depending on build options | Audio extraction, source inspection, frame grabbing, online direct-link and DASH decoding |
| yt-dlp (optional) | yt-dlp community | https://github.com/yt-dlp/yt-dlp | Unlicense | Base for online platform resolution (Bilibili/Weibo/CCTV.com/YouTube etc.); when missing it reports an explicit error and does not affect the local workflow |
| ONNX Runtime | Microsoft | https://github.com/microsoft/onnxruntime | MIT | Inference backend for the ONNX comparison setups |
| NumPy | NumPy community | https://numpy.org/ | BSD-3-Clause | Pulled in as a dependency; the OCR path processes frame images |
| Pillow | Python Pillow team | https://python-pillow.org/ | MIT-CMU | Cropping and resizing after frame grabbing (`ocr_subs.py`) |
| Hugging Face Hub / `hf-mirror.com` | Hugging Face / third-party mirror | https://huggingface.co/ | platform service, not a dependency | Model downloads |

### Licence boundary

- The MIT in `LICENSE` covers **only the original content of this repository**: documentation, scripts, and the Skill structure and organisation.
- Third-party model weights, inference engines and runtimes are **not** covered; their rights remain with their respective maintainers.
- This repository **contains no** weight files (`*.bin` / `*.gguf` / `*.onnx`), audio material, transcripts or credentials.
- The AES-128-CBC in `adapters/crypto.py` is a pure-Python implementation written from FIPS-197 / SP800-38A (it passes the NIST vectors) and contains no third-party code; online platform resolution calls the optional yt-dlp, whose licence is in the table above.
- For reposting or redistribution, keep `LICENSE` and the attribution in `references/09-attribution.md`.

Attribution follows the official repository owner; ownership can move (SenseVoice has moved from `FunAudioLLM` to `QwenAudio`), so re-check before use. Verified 2026-11-05 against each project's GitHub REST API and official model card. **The SenseVoiceSmall weight licence could not be fetched from the HF API in this pass, so an earlier same-day verification result was reused; open the model card before commercial use.**

## Contributing

This repository is maintained by ChenChen913 as a personal project, with no commercial support.

- **Bugs and feature requests**: go to [Issues](https://github.com/ChenChen913/asr-transcription-skill/issues). Include the command, exit code, original error text, and the output of `check_env.py` (with local paths removed).
- **PRs**: welcome, but there is no fixed process and no guarantee of timely handling. Open an issue first to explain what you are solving, so a large change is not rejected.
- **Before submitting**: all sixteen offline test suites green, run once more with `PYTHONUTF8` / `PYTHONIOENCODING` cleared, and on a machine with ffmpeg also run `run_media_unit.py` (see [Development](#development)).
- **Do not commit**: model weights, audio material, transcripts, credentials, absolute local paths.
- **Do not add features just to support more models.** The goal of this repository is transcription quality and a reliable workflow, not model count.

## License

[MIT](LICENSE) © 2026 ChenChen913

`LICENSE` contains only the standard MIT text; the licence boundary and third-party attribution are in [`NOTICE.md`](NOTICE.md). The rights of third-party projects remain with their respective maintainers, and this repository claims no rights over them.

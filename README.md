<h1 align="center">asr-transcription</h1>

<p align="center">
  <b>简体中文</b> | <a href="./README_EN.md">English</a>
  <br><br>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="License: MIT"></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.13.x-3776ab.svg" alt="Python 3.13.x"></a>
  <img src="https://img.shields.io/badge/platform-Windows%2011%20%C2%B7%20verified-lightgrey.svg" alt="Platform: Windows 11, verified">
  <img src="https://img.shields.io/badge/tests-2581%20offline%20%2B%20220%20ffmpeg%20assertions-brightgreen.svg" alt="2581 offline + 220 ffmpeg assertions">
  <a href="https://github.com/ChenChen913/asr-transcription-skill/actions/workflows/tests.yml"><img src="https://github.com/ChenChen913/asr-transcription-skill/actions/workflows/tests.yml/badge.svg" alt="tests"></a>
</p>

给 Agent 加载的中文音视频转写技能包：**听**（语音转写）+ **看**（字幕轨抽取 / 画面 OCR）+ **互相校验**，并且能直接吃在线视频链接——先解析平台、只取需要的片段，不下载整片。附 2581 条离线断言 + 220 条真实 ffmpeg 媒体断言。

> [!NOTE]
> 本仓库由 AI 辅助开发，脚本与数字都经人工实测复核，过程记录在 [`ROADMAP.md`](ROADMAP.md)。未验证的平台不写成「已支持」，见[已知限制](#已知限制)。

```mermaid
flowchart LR
    A["素材 mp4 / mkv"] -->|"听：FFmpeg"| B["16 kHz 单声道 WAV"]
    A -->|"看：有没有字幕轨"| S["extract_subs.py<br/>外挂 srt / 内嵌文本轨"]
    A -->|"看：只有画面"| O["ocr_subs.py<br/>PP-OCR 逐帧读"]
    B --> C["transcribe.py<br/>faster-whisper turbo · GPU"]
    C -->|"错误确属 CUDA"| C2["回退 CPU int8"]
    C --> W["听：JSON + MD"]
    C2 --> W
    S --> W2["看：JSON + MD"]
    O --> W3["看：JSON + MD"]
    W --> M["merge_sources.py<br/>听看互校"]
    W2 --> M
    W3 --> M
    M --> R["只列不一致的段落"]
    R --> E["qc_check.py + 人工三查"]
    B -.->|可选| H["SenseVoice q8 GGUF<br/>异源第二意见"]
```

装好依赖后，一条音频三步走：

```powershell
python -m pip install "faster-whisper==1.2.1" "ctranslate2==4.8.1" "av<19"
python scripts/transcribe.py --wav "01.wav" --model "<模型目录>" --out "out/01.json" --tag "01"
python scripts/qc_check.py "out/01.json"
```

完整前置条件与自检步骤见[快速开始](#快速开始)。

## 目录

- [为什么做这个项目](#为什么做这个项目)
- [两种能力：听，和看](#两种能力听和看)
- [在线视频：先解析，再按需取](#在线视频先解析再按需取)
- [快速开始](#快速开始)
- [用法](#用法)
- [配置](#配置)
- [项目结构](#项目结构)
- [开发](#开发)
- [常见问题](#常见问题)
- [已知限制](#已知限制)
- [第三方项目与许可证](#第三方项目与许可证)
- [如何贡献](#如何贡献)
- [许可证](#许可证)

## 为什么做这个项目

起点是真实的转写任务，不是先有框架再找场景。要把一批中文口播视频转成逐字稿，换过几套方案之后，失败很少来自模型本身：

- 开头把提示语原文念进正文
- 结尾凭空生成「谢谢观看」这类片尾话术
- 中间整段消失，只看输出看不出来
- GPU 的 cuBLAS / cuDNN DLL 找不到，而文件其实就在磁盘上
- `--json` 重定向到文件，编码变成 GBK，不再是合法 JSON

这些问题换模型解决不了。它们属于流程：环境怎么锁、参数怎么填、结果怎么验、数字能不能外推。所以这个仓库的重心是流程，不是模型。

脚本负责能自动化的四件事：环境自检、单条转写、批量转写、结果质检。判断留给人和 Agent：开头结尾要回听，长间隙要对照，没有标准答案就不报准确率。

三条铁律写在 `SKILL.md` 里，也写在这里：

1. **转完必做三查**：开头 30 秒、结尾 30 秒、任意相邻两段间隔 > 8 秒。四个数字指标全过也不能免。
2. **没有可信标准答案就不报准确率**：人工稿或官方字幕才算字错率；画面字幕 OCR 只能当旁证；差异度不是准确率。
3. **同源两版不等于两双眼睛**：turbo 是 large-v3 的解码器剪枝版，共享编码器，错误高度相关。要独立第二意见，得换架构。

它不是什么：不训练模型、不发布权重、不做云端服务、不含任何音频素材。仓库里只有流程、脚本和归属登记。

## 两种能力：听，和看

两条取字通路，错的地方不一样：

| | 听（`transcribe.py`） | 看（`extract_subs.py` / `ocr_subs.py`） |
|---|---|---|
| 输入 | 音轨 | 字幕轨、或画面像素 |
| 强项 | 覆盖全片、有断句、标点自然 | 专名、术语、数字通常更准；标点是作者写的 |
| 典型错误 | 同音字：`RAG`→`RAW`、`Rerank 精排`→`RUNK 金牌` | 形近字、漏字：`懵逼`→`憎逼`；把标题、水印当成字幕 |

同一个视频里的真实对照（`懂王AI面试合集` 第 66 条，183 秒）：

- 听：`TOPK出牌, RUNK金牌, 大模型` ／ 看：`Top K粗排, Rerank精排, 大模型` —— 这一句看对了
- 听：`蒙逼了` ／ 看：`憎逼了` —— 这一句听对了

25 条真实面试视频上的全量实测（2026-11-06，48.7 分钟，全部无字幕轨）：

- **听 25 条全出稿，0 失败**；看 24 条出稿，另 1 条画面确实没字、拒答正确。
- **英文专名是听的重灾区**：`RAG` 被听成 `RIG` / `REG` 共 **32 次**，看 0 次；`DeepSeek`、`LangChain`、`Claude` 听写**一次都没写对**，看分别对 6 / 6 / 4 次。
- **中文形近字是看的重灾区**：`Agent` 被 OCR 读成 `a整` / `急诊` **15 次**，听只错 2 次。
- 互校相似度中位数从 **0.90**（口播配同步字幕）掉到 **0.64**（画面是反复刷新的花字）。看得越脏，假分歧越多。

由此得到的默认口径：**听出底稿，看只用来纠专名和数字**；看覆盖不到的地方，英文术语只能靠术语表兜。

结论是不该二选一，也不该把两份揉成一份。正确用法是三步：

1. **听为主**：先出带时间戳的逐字稿。它覆盖全片、有断句，是最接近"稿子"的东西。
2. **看为辅**：有字幕轨就抽，没有就 OCR。它是独立的一份证据，不是听写的补丁。
3. **互校为终**：`merge_sources.py` 逐段对齐，只列出两边说法不一致、以及只有一边有内容的地方。人只看这几段，不用通读两份稿子。

互校还会顺手回答两个问题：字幕整体比语音晚了几秒（剪辑过的短视频很常见），以及哪些数字、术语两边写法不同。

## 在线视频：先解析，再按需取

v1.3 起，输入可以是本地文件，也可以是一条视频链接。原则只有一句：**先看清楚是什么、有什么，再决定花多少成本**——不下载整片，不做"先转完再说"。

```mermaid
flowchart LR
    U["视频链接"] --> P["probe_media.py<br/>平台解析 · 不下载"]
    P --> D{"有官方字幕轨<br/>或用户官方稿？"}
    D -->|"有且覆盖足够"| T["直接用文字<br/>（记录来源与覆盖率）"]
    D -->|"没有 / 覆盖不足"| A["online_transcribe.py<br/>只取需要的时间窗"]
    P --> F["frame_grab.py<br/>一帧只下一个分片"]
    A --> S["同一套 transcribe<br/>模型 / 参数 / GPU 回退"]
    S --> G["video_digest.py<br/>JSON + MD + 抽取式摘要"]
    T --> G
    F --> G
    G --> Q["qc_check.py + 人工三查"]
```

**平台支持按实测分级**（2026-11-30，yt-dlp `2026.07.23.234303`；完整证据与复测命令见 [references/11-platforms.md](references/11-platforms.md)）：

| 平台 | 状态 | 实测证据 |
|---|---|---|
| 央视频 | ✅ 已验证 | 专用适配器（纯 Python，不走 yt-dlp）。`yspapp.cn/6Ifc`《新闻周刊》2511.12 s / 1080p HLS 243 分片；窗口音频、抽帧与在线窗口 ASR（60–75 s，QC OK）均真跑 |
| B 站 | ✅ 已验证 | `BV1Xf1xzoEiG`，109.9 s，15 格式，无字幕轨（画面有硬字幕），免 Cookie；在线窗口取音频 + ASR（5–25 s，QC OK）与抽帧（10 s，960×540）均真跑 |
| 微博 | ✅ 已验证 | 918 s，4 格式，免 Cookie |
| 央视网 | ✅ 已验证 | 节目 5572.8 s，仅 460p HLS——**和央视频是两个平台** |
| YouTube | ✅ 已验证 | 213 s，49 格式，多语言字幕（本机经系统代理） |
| 腾讯视频 | ⚠️ 部分 | 能拿 720p 直链，但标题占位、时长 null |
| 抖音 / 西瓜 / 优酷 / Vimeo | ⚠️ 需 Cookie | 平台明确要求登录态，按 needs_cookie 报，不伪造成功 |
| 小红书 / 爱奇艺 | ❌ 当前失败 | No video formats found! / Can't find any video |
| 快手 / 微信视频号 | ❌ 手动导入 | 无 extractor / 无公开播放地址；给录屏或本地导入提示 |

**这条路径明确不做什么**：

- **不绕过 DRM**（Widevine / PlayReady / FairPlay）。付费、加密、登录受限的内容只报"拿不到"，不猜不试。
- **不下载整片**。41 分钟节目整片约 350 MB；两分钟 ASR 窗口 1–3 MB，一帧约 1 MB。做不到窗口取用时，先说明成本再决定。
- **不把解析失败当"视频不存在"**。needs_cookie、unsupported、error 分开报，快手/视频号给手动导入路径。
- **不假装理解画面**。没有视觉模型时，摘要只做文字抽取，summary.visual.available=false 并写原因。
- **Cookie 不落盘、不进日志**。--cookies 只传文件路径，错误摘要输出前打码。


## 快速开始

### 前置要求

| 项 | 要求 |
|---|---|
| 系统 | Windows 11（唯一实测平台，其他平台见[已知限制](#已验证的平台)） |
| Python | 3.13.x（2026-11-06 实测 3.13.14） |
| FFmpeg | `ffmpeg` 与 `ffprobe` 都在 `PATH`。抽音频 / 字幕轨 / 抽帧 / 在线链路需要；纯 WAV 的单条转写与纯 WAV 批量不需要 |
| yt-dlp（可选） | 只有在线平台解析需要；不装时本地转写照常，在线适配器会明确报错 |
| GPU（可选） | NVIDIA，CUDA 12.x / cuDNN 9，显存 ≥ 8 GB；没有就加 `--device cpu` |
| 模型 | 一个 CTranslate2 目录，含 5 个文件：`config.json` / `model.bin` / `preprocessor_config.json` / `tokenizer.json` / `vocabulary.json` |
| 磁盘 | turbo 约 1.51 GiB、large-v3 约 2.88 GiB |

模型权重**不在本仓库**，需要自己下载（Hugging Face 或镜像）。没有模型时，`check_env.py` 与十六套离线测试仍可运行。

### 安装

```powershell
git clone https://github.com/ChenChen913/asr-transcription-skill.git "$env:USERPROFILE\.workbuddy\skills\asr-transcription"
cd "$env:USERPROFILE\.workbuddy\skills\asr-transcription"
python -m pip install -r requirements.txt          # 听：faster-whisper / CTranslate2 / av
python -m pip install -r requirements-ocr.txt      # 看：仅 ocr_subs.py 需要，可跳过
python -m pip install yt-dlp                        # 在线平台解析（可选；B 站/微博/央视网/YouTube 等）
```

版本都锁在文件里（`faster-whisper==1.2.1`、`ctranslate2==4.8.1`、`av<19`；OCR 侧 `rapidocr-onnxruntime==1.2.3`、`onnxruntime==1.24.2`，因为 rapidocr 2.x 改了返回结构）。

### 下载模型

两个模型都只放本地目录，`--model` 指向该目录即可。

```powershell
python -m pip install huggingface_hub
# 国内网络先设镜像：$env:HF_ENDPOINT = "https://hf-mirror.com"

hf download mobiuslabsgmbh/faster-whisper-large-v3-turbo `
  --local-dir D:\hf-models\faster-whisper-large-v3-turbo     # 1.51 GiB，主力
hf download Systran/faster-whisper-large-v3 `
  --local-dir D:\hf-models\faster-whisper-large-v3           # 2.88 GiB，疑难复核，可不下
```

> `hf` 是 huggingface_hub 1.x 的命令；0.x 里叫 `huggingface-cli download`，参数相同。turbo 的 CTranslate2 转换版由 `mobiuslabsgmbh/faster-whisper-large-v3-turbo` 提供，这是 faster-whisper 官方登记的仓库名；社区版 `deepdml/faster-whisper-large-v3-turbo-ct2` 也可用，但不是同一个来源。

装完先自检。`check_env.py` 只读，不写文件；**发现缺依赖、缺 ffmpeg 或模型不全时退出码为 1**，可以直接当门禁用。`run_smoke.py` 不需要模型、GPU 或网络：

```powershell
python scripts/check_env.py --models "D:\hf-models\faster-whisper-large-v3-turbo"
python tests/run_smoke.py
```

### 跑通第一条

```powershell
# 1. 统一抽成 16 kHz 单声道 PCM WAV
ffmpeg -y -i "<素材>.mp4" -vn -ac 1 -ar 16000 -c:a pcm_s16le "01.wav"

# 2. 转写；GPU 失败且确属 CUDA 错误时自动回退 CPU
python scripts/transcribe.py --wav "01.wav" --model "<模型目录>" --out "out/01.json" --tag "01"

# 3. 质检
python scripts/qc_check.py "out/01.json"
```

跑完看三处：`out/01.json`（结构化）、`out/01.md`（带时间戳的可读稿）、JSON 里的 `device` 字段（`cuda` 还是 `cpu`）。**不要只看命令行的 `--device` 入参**，回退过的任务实际设备在输出里。

手头是一条视频链接时，先解析再决定花多少成本：

```powershell
# 1. 只解析，不下载：平台、标题、时长、流、字幕、状态
python scripts/probe_media.py "https://www.bilibili.com/video/BV1Xf1xzoEiG"

# 2. 只转写其中 20–50 秒，音频窗口只有几百 KB
python scripts/online_transcribe.py "https://www.bilibili.com/video/BV1Xf1xzoEiG" --model "<模型目录>" --out "out/bili.json" --start 20 --end 50 --qc

# 3. 要成品（文稿 + 抽帧 + 摘要 + 质检）就一条命令
python scripts/video_digest.py "https://www.yspapp.cn/6Ifc" --out-dir "digest" --start 60 --end 140 --frames 4
```

### 不想用 Skill 机制

脚本都是普通 Python 3 程序，把仓库放在任意目录，直接 `python scripts/transcribe.py ...` 就能用，不需要 Agent 运行时。依赖分三处：`transcribe.py` / `online_transcribe.py` 要 faster-whisper / CTranslate2 + 模型，`ocr_subs.py` 要 `rapidocr_onnxruntime` 与 `onnxruntime`，在线解析要 yt-dlp（可选）；`adapters/` 与其余脚本以标准库为主，`ffmpeg` 只在抽音频/抽帧时需要。没装时会明确告诉你装什么，不会静默降级。

想在其他 Agent 工具里按 Skill 加载，按各自文档规定的目录与元数据放置。**本仓库只实测过 WorkBuddy 用户级 Skill，不声称对其他工具已兼容。**

## 用法

### 自动化到哪一步

| 环节 | 归属 | 载体 |
|---|---|---|
| 环境自检 | 已自动化 | `scripts/check_env.py` |
| 字幕轨抽取（看） | 已自动化 | `scripts/extract_subs.py` |
| 画面硬字幕 OCR（看） | 已自动化，需 OCR 运行时 | `scripts/ocr_subs.py` |
| 单条转写（听） | 已自动化 | `scripts/transcribe.py` |
| 批量转写 | 已自动化 | `scripts/batch_transcribe.py` |
| 结果质检 | 已自动化 | `scripts/qc_check.py` |
| 听看互校 | 已自动化 | `scripts/merge_sources.py` |
| 平台解析（在线） | 已自动化，需 yt-dlp（央视频除外） | `scripts/probe_media.py`、`adapters/` |
| 按窗口取流（在线） | 已自动化 | `scripts/media_stream.py` |
| 抽帧 | 已自动化，需 FFmpeg | `scripts/frame_grab.py` |
| 在线按需转写 | 已自动化 | `scripts/online_transcribe.py` |
| 视频文稿/摘要编排 | 已自动化 | `scripts/video_digest.py` |
| 回归测试 | 已自动化 | `tests/` 下十六套离线 + 一套真实 ffmpeg 媒体 |
| 抽音频、异源对照、差异对齐、精编、留痕 | Agent 工作流 | Skill 指导 Agent 调命令、判读结果；没有对应脚本 |
| 首末段回听、建术语表、提供标准答案、商用许可核对 | 手动 | 需要人工判断 |

> 「文档写了完整流程」不等于「工具已经实现」。SenseVoice q8 GGUF 只有命令、没有封装脚本，是可选的独立对照方案。

### 字幕轨抽取

素材自带字幕时先走这一步：不推理、不加载模型，几秒钟出稿。

```powershell
python scripts/extract_subs.py --input "01.mp4" --out-dir "out" --list   # 只列轨，不抽
python scripts/extract_subs.py --input "01.mp4" --out-dir "out"          # 外挂 srt 优先，其次内嵌文本轨
python scripts/extract_subs.py --input "01.mp4" --out-dir "out" --lang zh
python scripts/extract_subs.py --input "https://www.bilibili.com/video/BV…" --out-dir "out" --list   # v1.6：平台链接直接给
```

产物与转写**同 schema**（`out/01.json` + `out/01.md`），另存一份 `out/01.srt`，JSON 里 `"engine": "subtitle-track"`。只认**文本**轨：PGS / VobSub 这类图形轨会明确拒绝并提示需要 OCR，烧进画面的硬字幕不在此列。它会连容器时长一起 probe，所以外挂字幕只覆盖部分时长时不会把视频时长报短。退出码 `3` 表示一份都没抽出来，此时照常转写。

平台链接（v1.6）走 `adapters/` 解析，把媒体流 URL 和**安全请求头**（UA / Referer，不含 Cookie）交给 ffprobe / ffmpeg，不再出现 `Invalid data found when processing input`；需要登录态的平台用 `--cookies` / `--cookies-from-browser`。只有整段下载一条路的链接（没有可 seek 的流）会被明确拒绝并提示先下载。JSON 的 `input` 块记录 `kind: url` 与原链接。注意：平台自带的字幕轨在多数平台的流里**并不存在**（它们是单独的字幕文件），所以这条路径更常见的结局是退出码 3 → 照常转写。

> 字幕是字幕，不是逐字稿：作者会省语气词、合并长句、自带断句。产物 MD 头部写明这一点，`qc_check.py` 也会跳过字/段密度两条警告——但重叠、长间隙、片尾话术照旧检查。

### 画面硬字幕（OCR）

字幕已经烧进像素、又没有文本字幕轨时走这一步。要先装 OCR 运行时（约 13 MB 模型随 wheel 一起装，不用另外下载）：

```text
python -m pip install -r requirements-ocr.txt
```

```text
# 先探一下有没有硬字幕（16 帧，几秒钟）
python scripts/ocr_subs.py --input "01.mp4" --list

# 有就逐帧读，产出同 schema 的 JSON + MD
python scripts/ocr_subs.py --input "01.mp4" --out-dir "out" --fps 1.0
```

字幕带的位置不是猜的，是**从 OCR 自己的框反推**出来的，三步：

1. 先按字号裁一次：只留高度在本片 60 分位以上的框。屏幕录制里几十行界面小字在这一步就没了，而且用的是本片自己的分位数，不用为不同分辨率调阈值。
2. 再为每个框的中心 ±5% 开一个窗打分：`支持度 × min(不同文本数, 8) × 字号权重`。文字从不变化的窗（台标、水印、固定标题）得分趋近 0，自然出局。
3. 最后收紧到字幕尺寸的框（`h ≥ 0.6 × 中位行高`），上下各留 5% 画面高度的空白再裁剪。

第 3 步那点空白不是余量，是**必要条件**：PP-OCR 的检测器需要行上下有上下文，裁剪线压在字形描边上时它会把一整行读成碎片——实测同一帧 `Topk要用最小的值获得` 在 1.2% 留白下读成 `doL`，5% 留白下读对。

所以黄色字幕不需要任何特殊处理——它只是字，不是颜色问题。

**但字幕带里往往不止一行。** 找对位置只解决了「哪一片区域有字」，没解决「哪一行在说话」。真实素材里另外两行很常见，而且都会把稿子写坏：

- **双语字幕**：译文印在口播下面，两行同步变化，图里没有任何线索能说哪行是说的。按 `--language` 取（默认 `zh`）——保留中文、丢掉译文。不丢的代价很具体：实测字数 692 → 2816，而且 `merge_sources.py` 的相似度被英文拖到几乎每一对都判「不一致」。
- **固定文案**：要点条、章节点、流程图常压在字幕下方。它们和字幕的字号一样、位置也一样，唯一的区别是**换得慢**——口播每秒换一行，要点条十几秒才换。所以按「一次停留连续多少帧几乎不变」剔除，实测口播 2 帧、要点条 9–17 帧。删的是长停留，不是整个位置：同一位置上章节点停 17 秒、中间闪过一句台词，台词会留下（实测 `发票要寄到上海办公室` 就是这样保住的）。两个保险：只有别的行换得快 2.5 倍以上才动手，且不低于 5 秒的绝对下限；整片都在慢换的（比如歌词）一行不动。**每帧都在变的图表仍然分不开**——它的节奏和对话一样快，25 条素材里只剩 7 条这样的残留。

剔除和取舍都会写进产物的头部与 `params`，不会悄悄少字。

默认只读画面下半幅（`--region 0.50,0.995`）、1 fps 采样。代价是慢：约 0.38 秒一帧，3 分钟视频约 1 分钟，比转写慢。所以它是**按需的第二意见**，不是默认路径。退出码 `3` 表示没有一个文件找到可读的字幕带。

> 旧的纯 Pillow 方案（亮度 + 低饱和 + 行投影）已放弃：同一批素材上，白衬衫所在的行得分 117.8，比真实字幕带还高；而且"饱和度 ≤ 70"会把黄字直接排除。取舍记录见 `ROADMAP.md` 的 v0.7。


### 单条转写

```powershell
python scripts/transcribe.py `
    --wav "01.wav" --model "<模型目录>" --out "out/01.json" --tag "01" `
    --device cuda --compute float16
```

`--wav` 从 v1.6 起**不只吃 WAV**：本地视频 / 音频容器会用 ffmpeg 解成 16 kHz WAV 到临时目录（跑完即删，`--keep-audio` 保留；缺 ffmpeg 退出 2），`http(s)` 链接走 `adapters/` 解析后整段取流（超过 1800 s 单窗口上限退出 2 并提示改用 `online_transcribe.py`）。输入种类记在 JSON 的 `input` 块（`wav` / `decoded` / `url`），链接输入的取流时间轴并入 `task_status`：不可靠 → `needs_review`，有缺失 → `partial`。

纯 CPU（手机 proot / 无显卡机器）从 v1.6 起有默认参数档：不写 `--beam-size` 时 CPU 用 `beam_size=1`（GPU 仍是 5），JSON 里 `params.beam_size` 是实际值、`params.beam_size_source` 写明来源（`explicit` / `cpu-default` / `gpu-default`），GPU 失败回退到 CPU 时同样换成 CPU 默认档。

文本后处理（`scripts/text_norm.py`，v1.6）：中文输出默认**繁→简逐字归一**（`--no-simplified` 关闭）；原文每百字标点 < 1 个时自动走**规则补全**（只在句末加 `。` / `？`、常见连词前加 `，`，`--punct auto|rule|off`），报告写在 `text_norm`。它不是模型判断，是为了让抽取式摘要不至于把整篇当成一句。

专有名词：`--vocab 术语.txt`（每行一个，`#` 注释）会以「专有名词：…。」追加进 `initial_prompt`，`params.vocab` 记录条数。**只是提示，不保证写对**；赣州 → 干州这类错，先靠它，再靠人工抽听。

回退有前提：只有错误信息命中 `cuda / cublas / cudnn / cudart / nvml / gpu / out of memory / no kernel image` 才换 CPU。模型文件损坏、音频解不出、参数不合法不回退——换 CPU 一样失败，回退只会把真正的错误埋掉。禁用回退用 `--no-fallback`。

| 退出码 | 含义 |
|---|---|
| `0` | 成功 |
| `2` | 输入或模型目录不可用 |
| `3` | 当前设备失败，且未回退 |
| `4` | GPU 与 CPU 都失败 |

### 批量转写

一个文件夹，或者多个。**视频不用先手工转 WAV**：匹配到的 `.mp4/.mov/.mkv/.m4a/.mp3/.flac` 等会先用 ffmpeg 解成 16 kHz 单声道 WAV，缓存在 `_batch/audio/`，重跑复用、`--force` 才重抽；纯 WAV 输入则完全不碰 ffmpeg，所以没有 ffmpeg 的机器照样能批处理 WAV。

```powershell
# 先看计划：不加载模型，不写文件
python scripts/batch_transcribe.py --input "<目录A>" "<目录B>" --out-dir "out" --dry-run

# 再开跑
python scripts/batch_transcribe.py --input "<目录A>" "<目录B>" --out-dir "out" --model "<模型目录>"
```

它只做四件事：

1. **串行**：一次一个模型实例。GPU 与 CPU 方案不并发，避免资源读数互相污染。
2. **跳过已完成**：判据是一组成套产物（JSON + MD），不是单个文件。
3. **失败隔离**：单文件非零退出或超时只记一笔，不影响其余。
4. **每文件独立产物**：与单跑同 schema，可直接喂给 `qc_check.py`。

产物布局：

```text
out/
├── <key>.json          每个输入一份，结构化
├── <key>.md            同名可读稿
├── <key>.json.prev     只有重跑中或重跑失败时才存在，不算完成
├── <key>.md.prev
├── _batch/summary.json 进程计数 + 每文件结果 + 批次 task_status / task_counts，每处理完一个就落盘
└── _batch/audio/       非 WAV 输入的 16 kHz 单声道解码副本，重跑复用
```

两个容易踩的点：

- **`json` 与 `md` 是一组**。跳过判据要求两份都完整，`--force` 也把两份一起改名成 `.prev`。写入端先改名 MD、后改名 JSON，所以「有 JSON ⇒ 有 MD」，被 kill 在半路的任务下一轮会补跑，不会被永久跳过。
- **非 WAV 会自动解码**。匹配到的 `.mp4/.mov/.mkv/.m4a/.mp3/.flac` 等先用 ffmpeg 转成 16 kHz 单声道 WAV，放在 `_batch/audio/`，重跑复用（`--force` 重抽）。纯 WAV 批次完全不调用 ffmpeg；匹配到非 WAV 但 PATH 里没有 ffmpeg 时，开跑前就以退出码 2 停下，不会逐个文件失败。

退出码：`0` 全部成功｜`1` 有失败或超时｜`2` 用法错误、无匹配，或匹配到非 WAV 但缺 ffmpeg。

### 质检

```powershell
python scripts/qc_check.py "out/*.json"
python scripts/qc_check.py "out/*.json" --json      # 严格 JSON，可进 CI
```

下面是一次实跑输出（合成样例，用于展示分级）：

```text
--- demo.json [REVIEW]
    (62.40s, 34 chars, 3 segs)
    punct/100=11.76  chars/min=32.7  segs/min=2.9  maxgap=10.50s  tail=38.40s  overrun=-38.40s
    [RED/REVIEW] LONG GAP 10.50s at 9.6-20.1s
    [warn] tail gap 38.40s > 10.0s (possible truncation)
    [warn] char density 32.7/min outside (200.0, 450.0)
```

| 标记 | 含义 | 动作 |
|---|---|---|
| `[ERROR]` / `"errors"` | 确定的输入数据问题：字段缺失、非数字、`NaN` / `Infinity`、负数、乱序、`duration` 无效 | 修输入或产出脚本，**不要当成「稿子转错了」** |
| ↳ 时间轴失效 | 负起点 / `end < start` / 乱序：数值能读，但时间轴不成立 | 三个时间指标置 `null`、`has_timestamps=false`、`note` 写 `INVALID TIMELINE`；`chars` 等文本指标照常 |
| ↳ 音频窗口不完整 / 时间轴不可靠 | 在线 HLS 窗口有分片缺失（已用静音占位）或解码时长对不上：`AUDIO WINDOW INCOMPLETE` / `TIMELINE UNRELIABLE` | 这些区间的文字与时间戳不可信：回听或重取窗口，不要当成完整稿；JSON 里看 `timeline.reliable` / `timeline.incomplete` |
| `[RED/REVIEW]` / `"red"` | 风险信号：重叠、空文本、越界、长间隙、提示语回音、无时间戳 | 人工复核对应区间，**不等于判错** |
| `[warn]` | 粗筛指标越界：字符密度、段数、尾部空 | 参考，不单独触发退出码 |

阈值严格大于：`gap > 8.00 s`（8.00 不报，8.01 报）、`overrun > 0.50 s`。用 `--gap` / `--tail` 调整。有 ERROR 或 RED 时，文本与 `--json` 模式都返回退出码 1。

### 听看互校

两份稿子都出来之后，不要人工从头比对：

```text
python scripts/merge_sources.py --heard "out/01.json" --seen "out/01-ocr.json" --out "out/01.merge.md"
```

它按时间对齐、逐段算相似度，把结果分成五类：一致 / 接近 / 不一致 / 只有语音 / 只有字幕。MD 只列**需要人看的**那几段，按可疑程度排序，每段给出两边的原文，以及只在一边出现的术语和数字。同名 `.json` 里有全量结果。

四个刻意的设计：

- **不产出"合并稿"**。两份都不可靠，混起来只会更不可靠，而且无法再验证。
- **数字不一致直接判"不一致"**，哪怕整句相似度 0.95——`K=50` 与 `K=60` 的差别，同音字和字形都看不出来。
- **先测时间偏移**。短视频的字幕常比语音晚一两秒，不校正的话每一段都会被误判成"不一致"。偏移会写进报告，但**两边原始时间一律不改**。
- **断句不同不算矛盾**。一条字幕常盖住两段语音，按整句相似度算会打折，看起来像"说错了"。脚本改为看短的那边有多少字能在长的那边找到，命中 ≥ 80% 就降级成"接近"并注明原因；但如果少的是数字，仍然判"不一致"。


### 在线视频解析

拿到链接先别转写，先看清楚是什么、有什么：

```powershell
python scripts/probe_media.py --list-platforms                                   # 平台目录与工具可用性，不联网
python scripts/probe_media.py "https://www.bilibili.com/video/BV1Xf1xzoEiG"      # 人类可读摘要
python scripts/probe_media.py "https://www.yspapp.cn/6Ifc" --json                # 完整 MediaInfo
python scripts/probe_media.py "https://weibo.com/..." --out-dir probe            # 每个目标写一份 JSON
```

返回统一 26 键 `MediaInfo`，关键几项：`platform` / `title` / `duration` / `formats` / `video_streams` / `audio_streams` / `subtitles` / `login_required` / `playlist` / `status` / `error` / `warnings`。`status` 只有五种，**失败原因分开报**，不混成一句「视频不可用」：

| status | 含义 | 下一步 |
|---|---|---|
| `ok` | 解析成功，能拿到媒体 | 直接进转写/抽帧/摘要 |
| `partial` | 拿到直链但元数据不全（如腾讯标题占位、时长 null） | 可用，但别信标题与时长 |
| `needs_cookie` | 平台要登录态 | 用 `--cookies` 或 `--cookies-from-browser`，或按手动导入处理 |
| `unsupported` | 没有可用解析路径（快手、视频号） | 走手动下载/录屏，再按本地文件处理 |
| `error` | 解析器报错（站方改版、反爬、失效） | 报告原文错误；**不等于视频不存在** |

退出码 `0` 全部可用、`1` 有不可用、`2` 探测过程异常。

### 按窗口取流与抽帧

`media_stream.py` 只取需要的那一段，不落整片：

```powershell
python scripts/media_stream.py "https://www.yspapp.cn/6Ifc" --list
python scripts/media_stream.py "https://www.yspapp.cn/6Ifc" --audio "win.wav" --start 60 --end 75
```

`--audio` 拿到的是**精确裁剪**到窗口的 16 kHz 单声道 WAV（HLS 分片是原子的，覆盖范围可能更宽，但 WAV 一定裁到请求的起止）。实测：41 分钟节目整片约 350 MB，两分钟音频窗口 1–3 MB。HLS 的 master/media 清单、多清晰度、相对与绝对分片 URL、`EXT-X-MAP` 初始化段、`EXT-X-BYTERANGE`、`EXT-X-DISCONTINUITY`、AES-128 都处理；**DRM（Widevine / PlayReady / FairPlay）明确不支持，也不尝试绕过**。

抽帧同样只取覆盖目标时间的那一个分片：

```powershell
python scripts/frame_grab.py "https://www.yspapp.cn/6Ifc" --out-dir frames --at 65,120
python scripts/frame_grab.py "https://www.bilibili.com/video/BV1Xf1xzoEiG" --out-dir frames --count 4 --start 5 --end 60
python scripts/frame_grab.py "loc.mp4" --out-dir frames --scene --start 0 --end 90
```

产物是 `frames/f_MMSS.jpg` 加一份 `frames/index.json`（每帧的时间、来源方法、字节数、指纹、所在分片）。重复帧用 8×8 RGB 指纹判近似（默认阈值 8.0），跳过的不写文件但记在 `duplicates` 里；`--reuse` 会复用 index 里已有的时间点，不重复下载。**一帧约 1 MB，抽 120 张也就一个分片量级。**

### 在线按需转写

```powershell
python scripts/online_transcribe.py "https://www.bilibili.com/video/BV1Xf1xzoEiG" `
    --model "D:\hf-models\faster-whisper-large-v3-turbo" --out "out/bili.json" `
    --start 20 --end 50 --qc
```

它复用 `transcribe.py` 的模型加载、参数、GPU/CPU 回退与产物写入，**模型只加载一次**：长节目按 `--chunk` 切成多个窗口，逐窗口取音频、转写、时间戳加上窗口起点再合并。输出 JSON 与本地转写同 schema，额外多出：

- `duration` 是**原始时间轴末尾**（不是窗口长度），`window{start,end,seconds}` 记窗口本身——这样 `qc_check.py` 的尾部/长间隙检查仍按真实时间轴算，密度检查按窗口内容时长算，短窗口（< 60 s）跳过密度告警。
- `windows[]` 每个窗口的取音频方式、`covered_start/covered_end`、分片数、缺失分片、字节数、耗时；`failed_windows` 单窗口失败只记错误并继续。
- `source` 块保留平台、标题、原始 URL、字幕轨等来源信息。

退出码：`0` 成功、`2` 输入/模型不可用、`3` 设备失败、`4` GPU 与 CPU 都失败，全部窗口失败时返回非 0——**不产出半份假稿**。

### 视频文稿与摘要

```powershell
python scripts/video_digest.py "https://www.yspapp.cn/6Ifc" --out-dir digest --start 60 --end 140 --frames 4
python scripts/video_digest.py "https://www.youtube.com/watch?v=..." --mode auto --allow-auto-captions
python scripts/video_digest.py "loc.mp4" --mode official --official-text "官方稿.srt" --no-frames
```

一条命令把「找文字 → 按需 ASR → 抽帧 → 摘要 → 质检」串起来，产物：

| 文件 | 内容 |
|---|---|
| `digest.json` | 统一 JSON：来源、范围、`text_source`、`transcript`、`frames`、`summary`、`qc`、`warnings` |
| `digest.md` | 可读文稿：头部来源与覆盖率、带时间戳正文、抽帧清单、摘要、质检摘要 |
| `transcript.json/.md` | 走 ASR 时的原始转写产物（与 `transcribe.py` 同 schema） |
| `frames/` | 抽到的帧与 `index.json` |

文字来源按可信度排序：用户官方稿 > 平台官方字幕轨 > 本地字幕轨 > 平台自动字幕（需 `--allow-auto-captions`）> ASR。`assess_text` 会算覆盖率与密度，**只有时间轴可靠且覆盖 ≥ 80% 才认定「可靠全文」**，此时才跳过 ASR；用户提供的官方稿一律标 `reliable_full_text=false` 并提示「未与视频自动比对」。摘要只用抽取式方法：句子先去重、有时间轴时按时间桶分散到全片而不再总选开头、每句带原时间戳并标来源（`asr` / `official`），综合摘要与语音摘要同源时不重复渲染；**没有视觉模型就不假装理解画面**：`summary.visual.available=false`，原因写在里面，画面只提供抽帧供人工看。


### 任务状态与字幕导出

从 v1.4 起，所有产物 JSON 的顶层都带一对字段：`task_status`（`completed` / `partial` / `needs_review` / `failed`）与 `task_reasons`（中文原因列表）。它们回答的是「这次任务到底算不算完成」，和已有的 `status` / `qc.status` / `windows` 不是一回事：

| 取值 | 含义 |
|---|---|
| `completed` | 请求的产物已经存在，且没有已知缺失 |
| `partial` | 有产物，但已知覆盖比请求少：在线窗口缺音频、字幕只覆盖一部分、批量里有失败文件 |
| `needs_review` | 有产物，但已知信号说明它可能不可信：时间轴不可靠、QC 判 REVIEW、互校有分歧待裁决 |
| `failed` | 没有可用产物：没有文字/段、QC 判 ERROR、全部窗口失败 |

`transcribe.py` / `extract_subs.py` / `ocr_subs.py` / `online_transcribe.py` / `merge_sources.py` / `video_digest.py` 都会写这对键；`batch_transcribe.py` 写在 `_batch/summary.json` 顶层。**写 MD、退出码 0 都不等于 `completed`**——例如在线转写漏窗口时退出码仍是 0，但 `task_status=partial`，原因写在 `task_reasons`。

段级时间轴已经够做字幕：`to_subtitle.py` 直接从已有 JSON 导出 SRT / VTT，不重跑 ASR、不改原 JSON：

```powershell
python scripts/to_subtitle.py "out/01.json"                  # 同目录写 01.srt + 01.vtt
python scripts/to_subtitle.py "out/*.json" --format srt --out-dir subs
python scripts/to_subtitle.py "out/01.json" --force          # 覆盖已存在的同名 .srt/.vtt
```

时间戳按 `int(round(秒 × 1000))` 取整毫秒，跨小时不截断；cue 内换行压成空格（空行会提前截断 cue），VTT 额外转义 `&` / `<` / `>` / `-->`。无法表示的段（负数、`NaN`、`e <= s`、乱序、空文本）跳过并计数，**不静默改写时间戳**；已有同名 `.srt` 默认不覆盖（源视频可能自带 sidecar 字幕）。退出码：0 干净、1 写出了文件但有跳过段或某个输入失败、2 一个文件都没写出来（含同名 `.srt` / `.vtt` 已存在且没加 `--force` 的情况）。导出**只读已有 JSON 的段级时间轴**，不会重新执行 ASR；JSON 是 `needs_review` / `partial` 时字幕照常导出，但 `to_subtitle.py` 会在报告里写出源文件的状态与原因，字幕的可信度以源 JSON 为准。

#### 批次状态与单文件状态的关系（v1.5）

`batch_transcribe.py` 的 `_batch/summary.json` 里有两层事实，不要混看：

- `counts`（`ok` / `skipped` / `failed` / `timeout`）与 `results[].status` 是**进程层**结果：子进程是否退出 0、产物对是否完整。退出 0 + JSON/MD 齐全只证明「写出了东西」。
- `task_counts`（`completed` / `partial` / `needs_review` / `failed`）与 `results[].task_status` / `task_reasons` / `task_status_origin` 是**任务层**结果：从每个文件的 JSON 里原样继承的生产者判定（`origin=declared`），进程级失败则为 `failed`（`origin=process`）。

顶层 `task_status` 按下面的优先级汇总（`judge_task`，稳定可解释；原因逐文件保留，写明是哪个 key、为什么）：

| 文件情况 | 批次 `task_status` |
|---|---|
| 全部 `completed`，且批次正常跑完 | `completed` |
| 有文件 `needs_review`，没有全部失败 | `needs_review`（优先于 `partial`） |
| 有文件 `failed` / `timeout` 但其余有可用结果，或有文件 `partial` | `partial` |
| 全部 `failed` / `timeout`，或没有匹配到任何输入 | `failed` |
| 批次中途中断（`finished=false`） | 不低于 `partial`；已有 `needs_review` 则保持 |

所以「`done: 3 ok` 退出码 0」和「批次 `completed`」不是一回事：一个文件转写出空文本（`needs_review`）时，进程层仍是 `ok`、退出码仍是 0，但批次是 `needs_review`，控制台会打印 `task status:` 行和 `task=needs_review` 标记。退出码语义保持 v1.4 口径（1 = 有文件失败或超时），**CI 判断以 `summary.json` 的 `task_status` 为准**。

历史 JSON 兼容：v1.4 之前的产物没有 `task_status`。批处理不会把「文件存在」当成 `completed`，而是按已有字段推断（`task_status_origin=inferred`）：有 `error` 或 `qc.status=ERROR` → `failed`；空分段、`timestamps=false`、QC REVIEW、`timeline.reliable=false` → `needs_review`；`timeline.incomplete` / 有 `missing_intervals` → `partial`；分段非空且没有任何负面信号 → `completed`（仍标 `inferred`，表示不是生产者声明的）。声明 `task_status=failed` 的产物不再被视为「已完成」而永久跳过，下一轮会重跑。

#### HLS 缺失分片 / discontinuity 对结果的影响

在线取流按播放列表取分片，**缺一个分片不会把后面的音频前移**：缺失区间在原位补静音，`timeline.incomplete=true`、`missing_intervals` 给出原片上的绝对区间；`qc_check.py` 对应报 `AUDIO WINDOW INCOMPLETE`，任务状态降为 `partial`（音频有缺口但时间轴仍可信）。如果某个连续游程解出来的时长与请求区间不符（通常是分片损坏 / 无法解码），`timeline.reliable=false`、QC 报 `TIMELINE UNRELIABLE`，任务状态降为 `needs_review`——这是刻意保守：此时不保证每个样本都落在原位，宁可让人复核。`EXT-X-DISCONTINUITY` 与 `EXT-X-MAP` 变化处会切分游程、按播放列表位置分别解码，窗口跨越断点只产生 warning，不改变状态；v1.5 用 ffmpeg 生成的真实 TS / fMP4 清单（PTS 重置、采样率与声道数变化、缺失与损坏分片）验证过时间轴位置误差 ≤ 20 ms（`tests/run_media_unit.py`）。**真实在线平台上的 discontinuity 清单尚未专门取样验证**，这里只声明本地真实媒体测试通过。


### 输出格式

`transcribe.py` 的 JSON 只有段级时间戳，没有词级 `words`：

| 字段 | 含义 |
|---|---|
| `tag` / `engine` / `model` | 任务标识、引擎、模型目录名 |
| `device` / `compute` | 实际使用的设备与精度；回退后这里写 `cpu` |
| `duration` | 音频时长（秒） |
| `segments[]` | 每段 `s` / `e` / `t`，即起止秒与文本 |
| `stats` | `chars_per_min` / `segs_per_min` / `punct_per_100` / `max_gap_s` / `tail_gap_s` |
| `load_s` / `asr_s` / `rtf_x` | 加载耗时 / 纯推理耗时 / 实时倍率，**越大越快**（`duration / asr_s`；同一 20 s 音频 GPU 约 11×、CPU 约 3.4×）。`asr_s` 不含加载 |
| `input` | v1.6：输入是什么——`{"kind":"wav"}` / `{"kind":"decoded","source":…}` / `{"kind":"url","url":…,"platform":…,"method":…,"source_duration":…,"timeline":…}` |
| `params.beam_size` / `params.beam_size_source` | v1.6：实际束宽与来源（`explicit` / `cpu-default` / `gpu-default`） |
| `params.vocab` / `params.simplified` / `params.punct` | v1.6：术语表条数、是否繁→简、标点策略 |
| `text_norm` | v1.6：`simplified_chars` / `punct` / `commas_added` / `raw_punct_per_100` / `applied` / `rule_punctuated`——文本后处理做了什么，没做就写 `punct: none` |
| `fallback` / `fallback_load_s` | 非空表示回退过，含原始异常；后者是失败那次已完成的加载耗时 |
| `error` | 失败原因，成功时为 `null` |
| `task_status` / `task_reasons` | 任务是否真的完成（`completed` / `partial` / `needs_review` / `failed`）与原因；见[任务状态与字幕导出](#任务状态与字幕导出) |

在线/摘要产物的附加字段（原有键一个没动，新键都是附加）：

| 字段 | 出现在 | 含义 |
|---|---|---|
| `source` | online_transcribe / digest | 平台、标题、原始 URL、适配器、字幕轨、状态 |
| `window` | online_transcribe | `start` / `end` / `seconds` / `requested_start` / `requested_end`：处理范围 |
| `windows[]` / `failed_windows[]` | online_transcribe | 每个窗口的取流方式、覆盖范围、字节数、耗时；失败窗口只记错不中断 |
| `schema_version` | digest | 固定 `digest-1` |
| `range` | digest | 处理范围与时间轴口径（始终 `original`） |
| `text_source` | digest | 文字来自 `asr` / `platform-subtitle` / `local-subtitle` / `user-file` / `none`，含置信度、覆盖率、`reliable_full_text` |
| `summary` | digest | `speech` / `official` / `visual`（不可用即 false + 原因）/ `combined` 四块 |
| `frames` | digest | 抽帧数量、目录、每帧时间与文件 |
| `qc` | digest / online_transcribe --qc | ASR 与文字各自的质检结果 |
| `task_status` / `task_reasons` | 全部产物 | 任务完成度与原因（同上表） |
| `timeline` | online_transcribe / media_stream | `reliable` / `incomplete` / `requested` / `audio_intervals` / `missing_intervals` / `audio_seconds` / `coverage_ratio` / `missing_segments` / `discontinuity_crossed`：这一段音频实际拿到了哪些区间 |


### 转完必做三查

| 查什么 | 怎么判 |
|---|---|
| 开头 30 秒 | 有没有把提示语原文念进正文；片头话术有没有混进来；真实开场是不是被整段吃掉 |
| 结尾 30 秒 | 有没有凭空冒出「谢谢大家 / 感谢观看」；最后一段的结束时间有没有超过音频总时长 |
| 中间长间隙 | 相邻两段间隔 > 8 秒就回听，或拿异源方案对照该区间 |

「尾部空」算出负数不是合格，是多出来的幻觉段。这三项是硬检查，不是参考值。

## 配置

本仓库**没有配置文件，也没有 API key 或账号**。所有参数走命令行。脚本唯一读取的环境变量是 `PATH`（`transcribe.py` 用它找 CUDA DLL 目录）。

### extract_subs.py

| 参数 | 默认 | 说明 |
|---|---|---|
| `--input` | 必填 | 一个或多个媒体文件 / 目录 / `http(s)` 视频链接（v1.6） |
| `--out-dir` | 必填 | 产物目录（`<key>.json` / `.md` / `.srt`） |
| `--stream` | 自动 | 取第 N 条字幕流（从 0 数，按人眼顺序） |
| `--lang` | 自动 | 只接受该语言的文本轨；找不到就拒绝，**不静默换轨** |
| `--no-sidecar` | 关 | 忽略同目录同名 `.srt/.ass/.ssa/.vtt` |
| `--recursive` | 关 | 递归子目录 |
| `--list` | 关 | 只列字幕轨，不抽 |
| `--force` | 关 | 已有产物也重抽 |
| `--timeout` | `120` | 单次 ffmpeg / ffprobe 超时，秒 |
| `--ffmpeg` / `--ffprobe` | PATH | 指定可执行文件 |
| `--cookies` / `--cookies-from-browser` | 无 | v1.6：链接输入需要登录态时用；只传路径，不打印 |

### ocr_subs.py

| 参数 | 默认 | 说明 |
|---|---|---|
| `--input` | 必填 | 一个或多个视频文件 / 目录 |
| `--out-dir` | `--list` 时免 | 产物目录（`<key>.json` / `.md`） |
| `--fps` | `1.0` | 每秒采样帧数；耗时与之严格成正比 |
| `--region` | `0.50,0.995` | 纵向搜索窗口，按画面高度的比例 |
| `--min-score` | `0.5` | 低于此置信度的行直接丢弃 |
| `--language` | `zh` | 双语字幕保留哪一行：`zh` 留中文丢译文，`en` 反过来。一处都不匹配时全部保留，不会产出空稿 |
| `--no-band` | 关 | 跳过字幕带定位，读整个 `--region`（只用于调试，会读进标题和水印） |
| `--calib-frames` | `16` | 用于定位字幕带的抽样帧数 |
| `--max-frames` | `900` | 采样帧上限；超出会自动降 fps 并在输出里说明 |
| `--list` | 关 | 只探测有没有硬字幕，不写产物 |
| `--recursive` / `--force` / `--timeout` / `--ffmpeg` / `--ffprobe` | 同 `extract_subs.py` | 目录递归、重跑、超时、可执行文件 |

### merge_sources.py

| 参数 | 默认 | 说明 |
|---|---|---|
| `--heard` | 必填 | 听的那份 JSON（`transcribe.py` 产物） |
| `--seen` | 必填 | 看的那份 JSON（`extract_subs.py` 或 `ocr_subs.py` 产物） |
| `--out` | 必填 | 报告 `.md` 路径；同名 `.json` 写在旁边 |
| `--agree` | `0.85` | 相似度 ≥ 此值算一致 |
| `--near` | `0.55` | 相似度 ≥ 此值算接近，低于则不一致 |
| `--limit` | `40` | MD 最多列多少段（JSON 里是全量） |
| `--title` | 取 heard 的 tag | 报告标题 |

### transcribe.py

| 参数 | 默认 | 说明 |
|---|---|---|
| `--wav` | 必填 | 16 kHz 单声道 PCM WAV；v1.6 起也接受本地视频/音频文件（ffmpeg 解码）与 `http(s)` 链接（整段取流，≤ 1800 s） |
| `--model` | 必填 | CTranslate2 目录（5 个文件） |
| `--out` | 必填 | 输出 `.json` 路径；`.md` 写在旁边 |
| `--tag` | 空 | 任务标识，缺省取输出文件名 |
| `--device` | `cuda` | `cuda` 或 `cpu` |
| `--compute` | 自动 | `cuda` 下 `float16`，`cpu` 下 `int8` |
| `--language` | `auto` | 识别语言；`auto` 走模型检测且不注入中文 prompt。填错语言比不填更糟（英文素材传 `zh` 会读出幻觉且仍报 completed） |
| `--beam-size` | 自动 | v1.6：不写则 `cuda` 用 5、`cpu` 用 1（纯 CPU 默认档）；写了以写的为准 |
| `--vocab` | 无 | v1.6：术语表文本文件，每行一个（`#` 为注释），注入 `initial_prompt`；最多 200 条 |
| `--punct` | `auto` | v1.6：`auto` 原文无标点时规则补全 / `rule` 强制 / `off` 关闭 |
| `--no-simplified` | 关 | v1.6：不做繁→简归一 |
| `--ffmpeg` | PATH | v1.6：非 WAV / 链接输入的解码器路径 |
| `--keep-audio` | 关 | v1.6：保留下来的 16 kHz 临时 WAV |
| `--cookies` / `--cookies-from-browser` | 无 | v1.6：链接输入需要登录态时用 |
| `--min-silence` | `300` | VAD（语音活动检测）最小静音，毫秒 |
| `--no-vad` | 关 | 关闭 VAD |
| `--no-prompt` | 关 | 关闭 `initial_prompt`。**只用于消融，不要用于生产**：关掉后标点密度几乎归零 |
| `--hallucination-silence-threshold` | 未设 | 幻觉静音阈值，透传给 faster-whisper |
| `--cpu-threads` | `8` | CPU 线程数 |
| `--no-fallback` | 关 | 禁止回退，原样报 CUDA 错误 |

### batch_transcribe.py

| 参数 | 默认 | 说明 |
|---|---|---|
| `--input` | 必填 | 一个或多个目录，也可显式给文件 |
| `--out-dir` | 必填 | 产物目录，`_batch/summary.json` 也在这里 |
| `--model` | 空 | `--dry-run` 时可省 |
| `--pattern` | WAV + 常见视频/音频容器 | 文件名模式，大小写不敏感；非 WAV 命中项自动用 ffmpeg 解码，缺 ffmpeg 时开跑前退出并提示 |
| `--recursive` | 关 | 递归子目录 |
| `--force` | 关 | 忽略已有产物重跑 |
| `--dry-run` | 关 | 只打印计划 |
| `--timeout` | `1800` | 单文件超时，秒 |
| `--device` / `--compute` / `--language` | 同单条 | 透传给 `transcribe.py` |

### qc_check.py 与 check_env.py

| 参数 | 默认 | 说明 |
|---|---|---|
| `qc_check.py files...` | 必填 | JSON 文件或 glob |
| `qc_check.py --gap` | `8.0` | 长间隙阈值，严格大于 |
| `qc_check.py --tail` | `10.0` | 尾部空告警阈值 |
| `qc_check.py --json` | 关 | 机器可读输出 |
| `check_env.py --models` | 无 | 要核验的模型目录，可多个 |
| `check_env.py --json` | 关 | 机器可读输出 |
| `check_env.py --infer-model` | 无 | v1.6：加载该模型并真跑一次 1 s 音频推理（CUDA 下自动套用 DLL 目录修复） |

`check_env.py` 自 v1.6 起**真跑探针**：用 ffmpeg 渲染 0.3 s 正弦波、再用 ffprobe 读回来，失败即 `[FAIL]`——`ffmpeg -version` 有输出不等于能解码（ARM 手机 proot 环境里假 ffprobe 就能通过版本检查）。没有 NVIDIA CUDA 的机器上 GPU 段静默，只提示 CPU-only 可用，不再打三条警告。`ffmpeg_probe` / `infer_probe`（可选）都写进 `--json`。

### cleanup.py（v1.6）

| 参数 | 默认 | 说明 |
|---|---|---|
| `--yes` | 关 | 真删；**默认只列不删**（dry-run） |
| `--dirs` | 无 | 扫这些目录**一层**内的 `*.part` / `*.tmp` / `*.lock` |
| `--wav` | 关 | 连 `--dirs` 下的 `*.wav` 一起列 |
| `--pycache` | 关 | 连仓库内 `__pycache__` 一起列 |
| `--model-dir` | 无 | 显式指定才删模型目录；必须含 `model.bin` + `config.json`，盘符根 / 家目录 / 仓库 / 临时根一律拒绝 |
| `--json` | 关 | 机器可读输出 |

永远只碰四类：本工具的临时目录（`%TEMP%/asr_window_*` 等）、`--dirs` 下的 scratch 文件、`--pycache`、显式给的模型目录。**不碰 pip 包、pip/HF 缓存、任何不在清单里的路径**；有拒绝项时退出码 2。

### 在线脚本（probe_media / media_stream / frame_grab / online_transcribe / video_digest）

五个脚本共用一组「来源参数」：`--cookies PATH` / `--cookies-from-browser SPEC` / `--timeout` / `--retries` / `--prefer-height` / `--max-height` / `--defn` / `--proxy URL` / `--no-proxy` / `--ffmpeg`。Cookie 只传路径，**不打印、不写进产物**；`--proxy` 不写时自动取 `HTTPS_PROXY` / `HTTP_PROXY` / `ALL_PROXY`（ffmpeg 自己不读这些变量，所以要显式透传）。

**probe_media.py**

| 参数 | 默认 | 说明 |
|---|---|---|
| `target...` | 必填 | 视频 URL 或本地文件，可多个 |
| `--json` | 关 | 输出完整 MediaInfo（26 键） |
| `--all` | 关 | 跑一遍全部适配器，看每个平台各自怎么答 |
| `--list-platforms` | 关 | 列出平台目录与工具可用性，不联网 |
| `--out-dir` | 空 | 每个目标写一份 `.json`，便于复测对比 |
| `--no-network` | 关 | 只做本地识别（离线测试用） |

**media_stream.py**

| 参数 | 默认 | 说明 |
|---|---|---|
| `--list` | 关 | 只列清单：清晰度、分片数、加密、时长 |
| `--audio OUT.wav` | 空 | 取一段音频，转 16 kHz 单声道 WAV |
| `--start` / `--end` | 0 / 片尾 | 窗口起止（秒）；单窗口上限 1800 s |
| `--workers` | 4 | 分片并发数（上限 8） |
| `--probe-json` | 空 | 复用 `probe_media --json` 的解析结果，避免重复解析 |
| `--keep-temp` | 关 | 保留临时分片，排障用 |

**frame_grab.py**

| 参数 | 默认 | 说明 |
|---|---|---|
| `--at 65,120` / `--at 1:30` | 空 | 指定时间点抽帧 |
| `--interval SEC` | 空 | 按间隔铺满 `--start/--end` |
| `--count N` | 8 | 在范围内等距取 N 张 |
| `--scene` | 关 | 按场景切换抽帧（本地用 FFmpeg 场景检测；在线按步长采样 + 去重） |
| `--reuse` | 关 | 复用 `index.json` 里已有的时间点，不重抽 |
| `--max-frames` | 120 | 数量上限（硬上限 500） |
| `--no-dedup` / `--dedup-threshold` | 关 / 8.0 | 关闭去重 / 调整近似判定阈值 |

**online_transcribe.py**

| 参数 | 默认 | 说明 |
|---|---|---|
| `target` / `--out` / `--model` | 必填 | 来源、输出 JSON、CTranslate2 模型目录 |
| `--start` / `--end` / `--chunk` | 0 / 片尾 / 600 | 处理范围与单窗口秒数（上限 1800） |
| `--device` / `--compute` / `--no-fallback` | 同 `transcribe.py` | 模型只加载一次，窗口逐个转 |
| `--audio-dir` / `--keep-audio` | 临时目录 / 关 | 窗口音频落地位置；默认转完即删 |
| `--qc` | 关 | 转完顺手跑 `qc_check` 并把结果写进 `qc` 块 |

**video_digest.py**

| 参数 | 默认 | 说明 |
|---|---|---|
| `--mode auto` | auto | `auto` 按可靠文字决定是否 ASR；`transcript` 强制文字；`frames` 只要画面；`official` 只认官方稿 |
| `--text-source` | auto | `asr` / `subtitle` / `file` |
| `--official-text PATH` | 空 | 用户提供的官方稿（纯文本或字幕文件） |
| `--allow-auto-captions` | 关 | 允许用平台机器识别字幕顶替 ASR（默认拒绝） |
| `--frames N` / `--no-frames` | 8 / 关 | 抽帧数量；`--mode frames` 时默认必抽 |
| `--summary-chars` / `--summary-sentences` | 600 / 6 | 抽屉式摘要字数与句数上限 |

**to_subtitle.py**

| 参数 | 默认 | 说明 |
|---|---|---|
| `inputs...` | 必需 | 一个或多个产物 JSON（transcribe / online_transcribe / extract_subs / ocr_subs / digest 均可） |
| `--out-dir` | 空 | 字幕写到这个目录；默认与源 JSON 同目录 |
| `--format` | `both` | `srt` / `vtt` / `both` |
| `--force` | 关 | 覆盖已存在的同名 `.srt` / `.vtt`；默认不覆盖（可能是源视频自带字幕） |
| `--json` | 关 | 输出机器可读报告 |


## 项目结构

```text
asr-transcription/
├── SKILL.md                  # 主文件（179 行）：触发条件 + 本地/在线双流程 + 路由表 + 三条铁律
├── README.md / README_EN.md  # 本文件与英文版
├── ROADMAP.md                # 版本记录、条件触发项、红线、维护自检
├── NOTICE.md                 # 授权范围与第三方归属声明
├── LICENSE                   # MIT
├── facts.md                  # README 的唯一事实来源：每个数字都附产生它的命令
├── requirements.txt          # 听的版本锁（faster-whisper / CTranslate2 / av）
├── requirements-ocr.txt      # 看的版本锁（rapidocr-onnxruntime / onnxruntime）
├── references/               # 13 个文件，按问题路由，一次只读一个
│   ├── 01-selection.md       # 选型、五问决策、参考量级
│   ├── 02-workflow.md        # 标准流程、素材来源、批处理工程
│   ├── 03-parameters.md      # 参数、GPU DLL、回退、版本锁
│   ├── 04-quality.md         # 质检、三查、参照物、幻觉形态
│   ├── 05-vocabulary.md      # 专有名词
│   ├── 06-environment.md     # 环境、资源护栏、安装下载
│   ├── 07-pitfalls.md        # 踩坑清单
│   ├── 08-methodology.md     # 方法论底线、未决事项
│   ├── 09-attribution.md     # 第三方归属（本文表格的完整版）
│   ├── 10-commands.md        # 命令速查（bash + PowerShell）
│   ├── 11-platforms.md       # 平台支持矩阵：实测分级、证据、复测命令
│   ├── 12-online-video.md    # 在线链路：解析、HLS 特性、按窗口取用、成本
│   └── 13-official-text.md   # 文字来源优先级、覆盖率校验、摘要口径
├── adapters/                 # 在线平台适配层（主要标准库，共 12 个模块）
│   ├── base.py               # MediaInfo 26 键契约、状态常量、脱敏、归一化
│   ├── net.py                # HTTP GET/HEAD、超时重试、大小上限、JSONP
│   ├── crypto.py             # 纯 Python AES-128-CBC（HLS 解密与央视频签名）
│   ├── hls.py                # m3u8 解析：master/media、MAP、BYTERANGE、AES-128、窗口
│   ├── registry.py           # 目标分派、平台目录、手动导入提示、失败隔离
│   ├── ytdlp_adapter.py      # 通用底座：yt-dlp 模块优先、CLI 回落、错误分类
│   ├── yangshipin_adapter.py # 央视频专用（短链 → playvinfo → cKey 签名）
│   ├── cctv_adapter.py       # 央视网专用（页面 guid → vdn 接口，备用 yt-dlp）
│   ├── direct_adapter.py     # m3u8 / mpd / 直链视频与音频
│   ├── local_adapter.py      # 本地文件：ffprobe 元数据 + 同目录字幕
│   ├── tools.py              # 可执行文件探测、子进程封装
│   └── __init__.py           # 包导出：resolve / resolve_all / list_platforms
├── scripts/
│   ├── extract_subs.py       # 看：抽文本字幕轨，产出同 schema 的 JSON + MD
│   ├── ocr_subs.py           # 看：画面硬字幕 OCR（PP-OCR，逐帧读下半幅）
│   ├── merge_sources.py      # 听看互校，只列不一致的段落
│   ├── transcribe.py         # 听：转写，产出 JSON + MD（v1.6：视频/链接输入、CPU 默认档、术语表）
│   ├── text_norm.py          # v1.6：繁→简逐字表（手写 616 条）+ 规则标点，只对中文、只补句末与连词
│   ├── batch_transcribe.py   # 串行批处理
│   ├── qc_check.py           # 输入校验 + 四项粗筛 + 三查（含窗口口径）
│   ├── check_env.py          # 只读环境自检（v1.6：真跑 ffmpeg 探针、可选真推理、CPU-only 静默）
│   ├── cleanup.py            # v1.6：清理本工具的临时目录/scratch/显式模型目录，默认 dry-run
│   ├── probe_media.py        # 在线：只解析，下载量为零
│   ├── media_stream.py       # 在线：按窗口取音频 / 单帧，不落整片
│   ├── frame_grab.py         # 抽帧：时间点/间隔/数量/场景 + 去重 + 索引
│   ├── online_transcribe.py  # 在线按需转写：复用 transcribe 的模型与回退
│   ├── video_digest.py       # 编排：文字优先 → ASR → 抽帧 → 摘要 → 质检
│   ├── task_status.py        # 共享四态任务状态（completed/partial/needs_review/failed）
│   └── to_subtitle.py        # 从已有 JSON 导出 SRT / VTT，不重跑 ASR、不改原 JSON
├── tests/                    # 十六套零依赖离线测试（2581 条）+ 一套需 ffmpeg 的真实媒体测试（220 条）
└── docs/
    ├── 实测报告_20261130_新闻周刊.md  # v1.6：ARM 手机 proot 纯 CPU 实测与问题清单（PR #2，v1.6 据此修复）
    ├── 转写经验_通用版.md      # 未拆分的完整原文；与 references 冲突时以 references 为准
    ├── 字幕识别与OCR_调研与设计.md  # 三条通路与实测数据；字幕轨 → v0.6，硬字幕 → v0.7
    ├── 参考项目评估_native-subtitle-quote-image.md  # 上游项目可移植技术评估（字幕带定位、帧差异度）
    └── 融合架构.md            # v1.3：八层抽象、video-digest 迁移/未迁移、关键决策
```

三级加载：`name` + `description` 常驻 → 触发后读 `SKILL.md` → 只按需读一个 `references/` 文件。脚本可以直接执行，不必读进上下文。

## 开发

### 测试

```powershell
python -m compileall -q scripts tests adapters
python tests/run_smoke.py            # 质检契约：43 类输入 × 文本/JSON
python tests/run_transcribe_unit.py  # 回退决策、耗时口径、产物原子写入
python tests/run_subs_unit.py        # 字幕解析、选轨、外挂回落
python tests/run_batch_unit.py       # 批处理规划、跳过判据、端到端集成
python tests/run_batch_status_unit.py  # 批次继承单文件 task_status（场景 A–H，断言 summary.json）
python tests/run_ocr_unit.py         # 文本清洗、字幕带定位、cue 合并
python tests/run_merge_unit.py       # 对齐、相似度分级、时间偏移、报告结构
python tests/run_adapters_unit.py    # AES 向量、MediaInfo 契约、m3u8、适配器分派
python tests/run_stream_unit.py      # 窗口取流、路由、分片缺失、HLS 解码参数
python tests/run_frames_unit.py      # 抽帧规划、去重、索引、复用
python tests/run_digest_unit.py      # 字幕解析、覆盖率评估、摘要、QC 窗口口径
python tests/run_online_unit.py      # 在线按需转写：窗口规划、任务状态、时间轴汇总
python tests/run_status_unit.py      # task_status 词表与各脚本 judge_task 矩阵
python tests/run_subtitle_unit.py    # JSON→SRT/VTT：毫秒取整、坏段跳过、不覆盖、不改源
python tests/run_skillmeta_unit.py   # SKILL.md frontmatter：无引号值不得含 ": "、description ≤ 1024、可被 YAML 解析
python tests/run_v16_unit.py         # v1.6：繁简/标点、CPU 默认 beam、术语表、视频/链接输入、extract_subs 链接、check_env 探针、cleanup 拒绝规则
python tests/run_media_unit.py       # 需要本机 ffmpeg：真实 TS/fMP4 清单的 discontinuity、缺失分片、SRT/VTT 解析
```

实跑结果（2026-11-30，Windows / Python 3.13.3 / ffmpeg N-125829）：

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
21 assertions, 0 failures.   （run_skillmeta_unit.py）
114 assertions, 0 failures.  （run_v16_unit.py；有 ffmpeg 时多跑真实解码/探针用例）
220 assertions, 0 failures.   （run_media_unit.py，真实 ffmpeg 媒体）
（离线十六套合计 2581 条；加媒体套件 2801 条；0 failures）
```

`run_skillmeta_unit.py` 是 v1.6 加的回归：SKILL.md 的 `description` 曾因为无引号值里带 `video links: resolving` 被当成嵌套映射，整份 frontmatter 报 `mapping values are not allowed in this context`，Skill 静默不加载（PR #1 加引号修复）。套件对 `8e3a5a1` 的旧版 SKILL.md 会精确复现这个错误。`run_v16_unit.py` 不联网、不装模型；平台链接用 mock 的 `media_stream.probe` 验证「流 URL + 安全请求头」的装配，真平台只在本地预发布时手动跑。

离线十六套都不需要网络、模型、GPU 或 ffmpeg。批处理的端到端用例用一个假 `transcribe.py` 驱动 `main()`，覆盖成功、失败、跳过、修复后重试、半成品产物；`run_batch_status_unit.py` 用同一个假驱动跑完场景 A–H 后直接断言 `_batch/summary.json`（全部正常 / 单文件 needs_review / 部分失败 / 原因保留 / 全部失败 / 中途中断 / 历史 JSON / 产物不完整）；字幕单测把 `ffprobe` 指向不存在的程序，验证外挂字幕在无探针时仍能成稿；OCR、互校、五个在线套件只测纯函数或 mock 掉 HTTP/ffmpeg，所以装不装 OCR 运行时、有没有 yt-dlp 都能跑；`run_subtitle_unit.py` 连源 JSON 的 sha256 都检查，确认导出不会改原件。

`run_media_unit.py` 是另一层：用 ffmpeg 现场生成带 `EXT-X-DISCONTINUITY` 的 TS（AAC 48 kHz 单声道 → 44.1 kHz 立体声，PTS 重置）与 fMP4（`EXT-X-MAP` 变更）清单，经本机回环 HTTP 由 `media_stream.fetch_audio` 真实解码，按每段不同频率的音频核对时间轴位置；缺失 / 损坏分片走到 `online_transcribe` 汇总与 `qc_check`。其中 ASR 一步是假模型（MOCK），**不是在线平台验证**；没有 ffmpeg 时打印 `SKIPPED` 并退出 0。

### Windows 上的「假绿」陷阱

测试 harness 会给子进程注入 `PYTHONUTF8=1` 与 `PYTHONIOENCODING=utf-8`，否则中文 Windows 控制台按 GBK 解码，测试会红在编码上而不是逻辑上。代价是：**在本机跑绿，不代表干净环境跑绿**。

涉及控制台或子进程的改动，提交前清空这两个变量再跑一遍：

```powershell
Remove-Item Env:PYTHONUTF8, Env:PYTHONIOENCODING -ErrorAction SilentlyContinue
python tests/run_smoke.py
```

注入只解决了**子进程**的编码，父进程（测试 harness 自己）解码子进程输出时仍按宿主 locale。Windows 中文机是 cp936，GitHub Actions 的 `windows-latest` 是 **cp1252**，两者都会在读到 UTF-8 中文时报 `UnicodeDecodeError`。`subprocess.run(..., text=True)` 不写 `encoding` 时，解码在读取线程里失败，异常被吞、`stdout` 变成 `None`，最后的报错是一句毫不相干的 `TypeError: argument of type 'NoneType' is not iterable`。

所以规则是：**凡是 `capture_output` + `text=True`，必须显式 `encoding="utf-8", errors="replace"`**，不要依赖宿主 locale；取结果时用 `r.stdout or ""` 兜底。v1.6 的 `run_v16_unit.py` 漏了这一条，本地因 `PYTHONUTF8=1` 跑绿，CI 在 cp1252 下直接红（run `46396520202`）。

### 改动红线

1. **不破坏 `--json` 现有键**：`error` / `red` / `warn` / `duration` / `has_timestamps` / `note` 与全部指标键保留，新字段只能是附加。
2. **不引入硬依赖、不联网、不上传素材**：测试必须零依赖、可离线重复。yt-dlp 是**可选外部工具**，不是硬依赖；`adapters/` 与在线测试都不联网。
3. **不放音频、模型权重、逐字稿、凭据或本机绝对路径进仓库**。
4. **`SKILL.md` 保持精简**（现已 179 行）：新增细节下放 `references/`，架构说明放 `README.md`，版本规划放 `ROADMAP.md`。
5. **ERROR ≠ 判错**：ERROR 是输入数据问题，RED 是需人工复核。两者都不能写成「稿子转错了」。

细节见 [`ROADMAP.md`](ROADMAP.md) 第三节与 [`references/08-methodology.md`](references/08-methodology.md)。

## 常见问题

**Q：`check_env.py` 说 DLL 文件存在，但一跑就报 `cublas64_12.dll not found`？**
A：文件存在不等于能加载。cuBLAS / cuDNN 通常在**用户级** `site-packages` 下，不在解释器目录。先 `python -c "import site; print(site.getusersitepackages())"` 确认路径，再看 `check_env.py` 报的目录是否进了 `PATH`。看完仍不行，就真跑一句推理验证，别只看文件列表。

**Q：`pip install av` 装了 19.x，`decode_audio` 就报错？**
A：锁到 `av<19`。faster-whisper 1.2.1 这个发布版没带 PyAV 19 的适配（上游主分支已修，但没随这个 release 发布）。同理，Python 3.14 不在支持范围。

**Q：为什么没有 `--word-timestamps`？**
A：`transcribe.py` 输出只有段级 `s` / `e` / `t`，从来不写 `words`。留一个只影响解码、不改变输出的开关会让人以为拿到了词级时间戳，所以移除。词级与说话人分离仍在 `ROADMAP.md` 的 C3，未排期；SRT / VTT 自 v1.4 起可以用 `scripts/to_subtitle.py` 从段级 JSON 导出（导出不会把段级时间戳变成词级）。

**Q：`--json` 重定向到文件，用别的工具读不了？**
A：v0.4.3 起，非 TTY 输出强制 UTF-8。旧版本在中文 Windows 上是 GBK 字节，不是合法 JSON。升级到 v0.4.3 或更新即可；TTY 下仍用本机代码页，屏幕显示不受影响。

**Q：批量跑到一半被我 Ctrl+C 了，重跑会不会重新转一遍？**
A：不会。判据是产物本身：`<key>.json` 可解析、无 `error`、含 `segments` 与 `duration`，且 `<key>.md` 存在非空。已完成的两份都在，直接跳过；只写了 JSON 没写 MD 的会补跑。

**Q：某个文件明明失败了，重跑却一直跳过？**
A：v0.5.1 已修。现在 `--force` 会把 JSON 和 MD 一起改名成 `.prev`，失败后活路径上没有旧产物，下一轮会重试。如果你还在 v0.5 或更早，先删掉那份旧 `.json` 和 `.md`。

**Q：能不能给一个准确率？**
A：不能。准确率要有真人逐字校对的标准答案做分母。没有就只报「两边哪里不一样」加人工抽听。画面字幕 OCR 只能当旁证，不能当逐字真值。

**Q：支持 mp3 / m4a 吗？**
A：看走哪条路径。v1.6 起单条 `transcribe.py --wav` 直接接受 `.m4a/.mp3/.mp4/.mov/.mkv` 等本地容器（ffmpeg 解到临时目录，跑完即删）与 `http(s)` 链接；`batch_transcribe.py` 从 v1.3 起会把匹配到的非 WAV 自动解成 16 kHz WAV（缓存在 `_batch/audio/`，重跑复用），所以 `--pattern "*.m4a"` 在批量里可用。只有匹配到非 WAV 却没装 ffmpeg 时，才会在开跑前以退出码 2 停下。

**Q：解析失败了，是不是视频没了？**

A：不是。先看 status：needs_cookie 是平台要登录态，unsupported 是没有可用解析路径（快手、视频号——给录屏或本地文件），error 才是解析器报错（站方改版、反爬、失效），partial 是拿到了流但元数据不全。四种含义不同，别把"没拿到播放地址"写成"视频不存在"。

**Q：处理一条在线视频会把整片下下来吗？**

A：默认不会。probe_media 只解析；online_transcribe.py 只取 --start/--end 那一段音频（41 分钟节目整片约 350 MB，两分钟窗口 1–3 MB）；frame_grab.py 一帧只下一个分片。media_stream.py 单窗口上限 1800 秒，超过就报错让你切窗口，不会悄悄下大文件。


## 已知限制

### 已验证的平台

| 环境 | 状态 | 说明 |
|---|---|---|
| Windows 11 + Python 3.13 + NVIDIA GPU（CUDA 12.x / cuDNN 9，≥ 8 GB 显存） | **已实测** | 全部脚本、主力链路、质检回归均在此配置跑通 |
| 同机纯 CPU（`--device cpu --compute int8`） | **已实测单条与批量** | 速度约 2.6–2.9×（turbo，默认 beam 自 v1.6 为 1）；质检回归集以 GPU 批次为主 |
| ARM 手机 proot 纯 CPU（small 模型） | **社区实测一次**（PR #2，`docs/实测报告_20261130_新闻周刊.md`） | 180 s 音频 354 s；v1.6 据此补了标点/繁简、CPU 默认档、check_env 真探针。**不是本仓库维护者的验证环境** |
| Windows 10 / 其他 NVIDIA 显卡 / 显存 < 6 GB | 未验证 | 按 `references/06-environment.md` 自行复核；显存不足改用 turbo 或 CPU |
| Linux / macOS / AMD / Intel GPU | 未验证，不建议照抄 | DLL 目录、PowerShell 示例、用户级 `site-packages` 路径都是 Windows 特定；v1.6 起 `check_env.py` 的磁盘根目录与 CPU-only 分支已不再假设 Windows |
| Python 3.14 / PyAV 19 / torch 系大模型 | 不在支持范围 | 版本锁见 `references/03-parameters.md` |

### 在线平台支持

在线解析结果按**实测**分级，不用"理论上支持"充数（完整证据、复测命令与注意事项见 [references/11-platforms.md](references/11-platforms.md)）：

| 分级 | 平台 | 现状 |
|---|---|---|
| 已验证 | 央视频、B 站、微博、央视网、YouTube | 真实链接跑通元数据 / 流 / 字幕 / 音频 / 帧；**B 站（5–25 s）与央视频（60–75 s）已真跑在线窗口转写**，两站抽帧也真跑，其余平台未逐个真跑；央视频与央视网是两套独立适配器 |
| 部分支持 | 腾讯视频 | 能拿 720p 直链，但标题是占位、时长缺失，只当"有流"用 |
| 需登录 Cookie | 抖音、西瓜、优酷、Vimeo | 适配器明确报 `needs_cookie`，可按需传 `--cookies`，不伪造成功 |
| 当前失败 | 小红书、爱奇艺 | 站方反爬/改版，报解析错误，等上游或专用方案 |
| 手动导入 | 快手、微信视频号 | 没有可用解析路径，给录屏/本地导入提示，转写能力不受影响 |

快手、视频号这类平台**不是"不支持视频转写"**，只是拿不到播放地址：本地下载或录屏后按本地文件流程处理，效果一样。


### 能力边界

- **只有段级时间戳**。没有词级 `words`，没有说话人分离。SRT / VTT 可以用 `scripts/to_subtitle.py` 从段级 JSON 导出（v1.4 起），但导出只是换一种封装，不会得到词级时间；字幕轨抽取产出的 `.srt` 是源文件自带的，不是转写生成的。
- **"看"的能力分两级，都有边界**。有文本字幕轨或外挂 `.srt/.ass/.ssa/.vtt` 时 `extract_subs.py` 零推理直接抽（`engine=subtitle-track`）；没有就走 `ocr_subs.py` 逐帧 OCR（`engine=ocr`）。**图形字幕轨（PGS/VobSub/DVB）、竖排、花字、被遮挡的字仍然读不了**；OCR 只读画面下半幅，字幕在顶部就找不到。压在字幕**同一行**上的叠字也分不开——按纵向位置切只能分开不同行，分不开同一行里的两段文字；能被分开的是"另起一行、换得比口播慢"的那类固定文案（要点条、章节点、流程图），按变化节奏剔除，6 条素材共剔除 50 段；但逐帧都在变的图表仍会残留（25 条里 7 条）。它比转写慢（约 0.38 秒一帧），且需要额外装 OCR 运行时——没装时该脚本明确报错退出，另外五个脚本不受影响。
- **字号太小就读不准**。640×360 这类素材上一行字只有十几像素，同一条字幕在两种留白下会读出不同结果（实测一致率 0.815）；它的产物仍然可用，但错字率明显高于竖屏 720p/1080p。
- **听对英文专名几乎没有抵抗力**。25 条中文面试视频里 `RAG` 被听成 `RIG` / `REG` **32 次**，`DeepSeek`、`LangChain`、`Claude` **一次都没写对**；同一批素材的 OCR 分别对 6 / 6 / 4 次。英文缩写必须靠"看"或术语表回填，只交 ASR 稿一定会错。
- **快语速中英混读会整段消失**。实测一条 **17.66 秒**的口播一个字没转出，音量正常（−18.2 dB，与前后一致）、关掉 VAD 重跑仍读不出，而画面上这段有字幕。只有 `qc_check.py` 的 LONG GAP 能自动发现它——长间隙必须回听，不是可选项。
- **长片遇上配乐长镜头会整段复读**。158 分钟的《悲情城市》有 8 段、1066 字是同一个词刷满一个 30 秒窗口（最坏一段 222 字全是"北京"）；《至暗时刻》10 分钟片段开头 45 秒是"不"字循环。关 VAD 单独重跑只会把"不"换成"呃"，**不是 VAD 的锅**。`qc_check.py` 新增 REPEAT LOOP 检查，会报出时间戳和字数；那段时间只能标为未知，不要当成文稿。25 条短访谈里一次都没出现过，所以短素材测不出这个边界。
- **听和看必须是同一种文字才能互校**。英文原声配中文字幕时（《至暗时刻》听的一方 4% 汉字、看的一方 96%），98 段里 0 段一致、中位相似度 0.000。`merge_sources.py` 现在直接说明"两路不是同一种文字"，并提示各自单独使用，而不是误导成"可能不是同一个文件"。
- **双行字幕必须放宽裁剪，代价是时间**。中英双语、或一句话折成两行时，若按字幕带窄裁剪，PP-OCR 会把两行并成一个框读出乱码；改为按整块下半幅检测后才能分开，再由 `--language` 剔除译文（《纵横四海》剔 136 行、《至暗时刻》剔 342 行，错字"这黑每幅画都过于万"变回"这里每幅画都过千万"）。同一条 10 分钟片段由 27 秒变成约 4.5 分钟；单行字幕不走这条路，速度不变。
- **纪录片画面里的字卡会混进 OCR 稿**。《人间世》10 分钟里 OCR 比听写多出 46% 的字（1340 vs 916），同语言互校中位相似度只有 0.667（短访谈约 0.90）；互校上限由"看"的质量决定。
- **互校只对齐，不裁决**。`merge_sources.py` 给出"哪几段两边不一致"，谁对谁错要回到音频和画面判断。它不产出合并稿，也不自动改任何一边。输入时间轴无效（负起点、`end < start`、乱序、非有限数值）时**直接拒绝并提示先跑质检**，不再像以前那样用 `max(e, s)` 夹一下、排个序就当没事；轻微重叠仍允许，因为质检里那是 review 而非 error。
- **固定文案剔除的是"那一段停留"，不是"那句话"**。旧实现把所有相同文字的出现全部删掉，一张停 15 秒的要点条会让后面人物说出的同一句话一起消失（已用改动前后两版代码复现）。现在只删被判定为长停留的 `(槽位, 帧)`。**代价**：散落在相邻槽位、每次只停 1 帧的要点条（如 `new2/14` 的 `亮点6/7`）会重新残留，实测该条由 1031 字变成 1100 字。这是纯像素法分不开的边界，不为了盖住它把过宽的规则加回来；多留可见文字好过静默删掉真台词。
- **长片 OCR 是抽样，不是完整字幕稿**。`--max-frames 900` 会让 158 分钟降到 0.095 fps，见[长视频与采样上限](#长视频与采样上限)；低于 0.5 fps 时产物、MD 头部和控制台都会明确标记。
- **单文件失败不落盘**。直接调 `transcribe.py` 失败时没有产物，只能靠退出码判断。批量场景已覆盖（`_batch/summary.json` 记退出码与错误尾部），单文件场景仍是 `ROADMAP.md` 的 C4。
- **不报准确率**。没有人工标准答案就不报，这是硬规则，不是谦虚。
- **SenseVoice 只当第二意见**。它输出没有可用时间戳，中英混读的专名明显弱于主力，不能单独出正式稿。
- **模型要自己下**。仓库不含权重、不含音频、不含任何凭据。
- **没有目录级汇总报表**。`_batch/summary.json` 是逐文件结果，不做跨目录统计。

- **网页上的官方文字稿不会自动抓取**。搜索到同主题文章、或页面里有"文字实录"都不算数——可能不是同一期、可能只覆盖一个板块、可能没有时间轴。官方稿要用户下载或复制成文件，用 `--official-text` 传入，产物里会标 `user-file` 且 `reliable_full_text=false`（未与视频自动比对）。
- **在线字幕只拿来当文字**。它的段级 JSON 同样可以用 `to_subtitle.py` 导出 SRT / VTT；平台字幕轨可能带签名与时效，产物里只记语言、名称、格式与主机，不存完整 URL。
- **DASH（.mpd）不自研解析**。交给 FFmpeg 处理，probe_media 会标成部分支持；HLS 才走自研的窗口取用。
- **在线解析受站方改版影响**。今天能通的链接明天可能报 error，这是解析器问题、不是视频消失；重跑 probe_media --json 看具体错误分类。
- **腾讯视频元数据不可信**；小红书、爱奇艺当前解析失败，这两类别把"没拿到"当成"视频没有内容"。


### 长视频与采样上限

`ocr_subs.py` 默认 1 fps，且有 **900 帧硬上限**（防止长片把运行时间拖到不可控）。超过上限会自动降频：

| 片长 | 实际采样 | 一帧间隔 | 判定 |
|---|---|---|---|
| 10 分钟 | 1 fps | 1 s | 正常 |
| 30 分钟 | 0.5 fps | 2 s | **低覆盖率** |
| 60 分钟 | 0.25 fps | 4 s | **低覆盖率** |
| 158 分钟 | 0.095 fps | 10.5 s | **低覆盖率** |

正常对白字幕 2–3 秒就换一句，**0.5 fps 以下必然漏句**。所以"跑完了"不等于"字幕读全了"：低于阈值时，产物 `params.low_coverage`、MD 头部和控制台都会明确标出，这份稿子只能当抽样，不能当完整字幕稿。

要完整提取，先切片再分别跑：

```bash
ffmpeg -v error -ss 0    -t 900 -i "电影.mp4" -c copy p1.mp4
ffmpeg -v error -ss 900  -t 900 -i "电影.mp4" -c copy p2.mp4
python scripts/ocr_subs.py --input p1.mp4 p2.mp4 --out-dir out --language zh
```

每段的 JSON 时间轴都从 0 开始，拼接时要把后一段的时间戳加上该段起点秒数；`-ss` 放在 `-i` 前靠关键帧定位，可能有 1–2 秒偏差。切得短一点（每段 ≤ 15 分钟）就能保持 1 fps。900 帧上限是运行时间保护，不是完整性保证，这条边界写进产物而不是藏在代码里。

### 性能数字的边界

| 方案 | 实时倍率 | 运行内存增量 | 显存增量 | 能单独出正式稿 |
|---|---|---|---|---|
| turbo / GPU | 约 19× | 约 1.2–1.6 GB | 约 1.9–2.1 GB | 是 |
| large-v3 / GPU | 约 6× | 约 3.0–3.1 GB | 约 3.8–3.9 GB | 能，但代价大，只做疑难复核 |
| turbo / CPU | 约 2.6–2.9× | 约 1.4–1.5 GB | 0 | 慢 |
| SenseVoice q8 GGUF / CPU | 约 27–28× | 约 0.36–0.37 GB | 0 | 预览 / 对照 / 漏段线索 |

出处：2026-11-05 单机实测，**4 段**中文短口播（1.31 / 1.50 / 2.12 / 3.90 分钟），**9 种配置共 28 次运行**，波动约 ±30%。样本量是个位数，只能判断相对关系，**不是跨机型基准**，会议、朗读都不能外推。2026-11-06 补测长音频：44.2 分钟纪录片 91.9 秒（28.9×）、158.5 分钟电影 172.8 秒（55.0×），均未失败、显存未随片长增长；两片都是大段配乐/静场，倍率偏高不代表语速快。完整表与口径见 `references/01-selection.md` §1.7。

## 第三方项目与许可证

本仓库不训练、不发布任何模型，只在流程里调用下列项目。**代码许可与模型权重许可是两件事**，商用前以当次官方仓库和模型卡为准。完整登记（含核实日期与局限）见 [`references/09-attribution.md`](references/09-attribution.md)。

### 实际采用的主链路

| 项目 / 模型 | 维护方 | 地址 | 许可证 | 用在哪 |
|---|---|---|---|---|
| OpenAI Whisper（`large-v3`、`large-v3-turbo` 权重） | OpenAI | https://github.com/openai/whisper | MIT | 主力模型权重；turbo 是 large-v3 的解码器剪枝版 |
| faster-whisper | SYSTRAN | https://github.com/SYSTRAN/faster-whisper | MIT | 主引擎与全部转写参数 |
| CTranslate2 | OpenNMT | https://github.com/OpenNMT/CTranslate2 | MIT | faster-whisper 的推理后端 |
| PyAV（`av`） | PyAV-Org | https://github.com/PyAV-Org/PyAV | BSD-3-Clause | 音频解码；依赖锁 `av<19` |
| CUDA / cuBLAS / cuDNN | NVIDIA | https://developer.nvidia.com/ | NVIDIA 专有 | GPU 推理算子库 |

### 补充与对照（实际参测）

| 项目 / 模型 | 维护方 | 地址 | 许可证 | 用在哪 |
|---|---|---|---|---|
| SenseVoice / `SenseVoiceSmall` | QwenAudio（原 FunAudioLLM，仓库已迁移） | https://github.com/QwenAudio/SenseVoice | **代码 MIT / 权重 `license: other`（FunASR Model License）** | 纯 CPU 的异源补充方案 |
| FunASR | modelscope（阿里达摩院语音团队） | https://github.com/modelscope/FunASR | MIT | GGUF 运行时、VAD、标点、热词流水线 |
| FunASR llama.cpp runtime | modelscope/FunASR 发布 | https://github.com/modelscope/FunASR/releases | 随 FunASR（MIT） | `llama-funasr-sensevoice.exe` 等 Windows 二进制 |
| llama.cpp / GGUF | ggml-org | https://github.com/ggml-org/llama.cpp | MIT | q8 量化模型与运行时基础 |
| sherpa-onnx | k2-fsa | https://github.com/k2-fsa/sherpa-onnx | Apache-2.0 | SenseVoice / Paraformer 的 int8 ONNX 对照 |
| Paraformer | modelscope/FunASR（阿里达摩院） | https://github.com/modelscope/FunASR | 代码 MIT / 权重按模型卡 | 「无标点」对照，不推荐单独使用 |
| video-digest | ChenChen913（本项目作者） | https://github.com/ChenChen913/video-digest | MIT | v1.3 的架构参考：央视频签名算法、官方稿优先、三层路由；未作为依赖安装，破坏性清理脚本未迁移 |

### 仅在选型中提及、未采用

| 项目 | 维护方 | 地址 | 许可证 |
|---|---|---|---|
| Qwen3-ASR | QwenLM（阿里云通义千问团队） | https://github.com/QwenLM/Qwen3-ASR | Apache-2.0 |
| WhisperX | `m-bain`（个人项目） | https://github.com/m-bain/whisperX | BSD-2-Clause |
| whisper.cpp | ggml-org | https://github.com/ggml-org/whisper.cpp | MIT |
| PyTorch / Transformers / vLLM | 各自开源组织 | 官方文档 | 各项目许可；本仓库明确**不安装** |

### 看：字幕与 OCR

| 项目 / 模型 | 维护方 | 地址 | 许可证 | 用在哪 |
|---|---|---|---|---|
| RapidOCR | RapidAI | https://github.com/RapidAI/RapidOCR | Apache-2.0 | `ocr_subs.py` 的检测 + 识别封装，含模型 |
| PP-OCRv3（`ch_PP-OCRv3_det` / `_rec` / `ch_ppocr_mobile_v2.0_cls`） | 百度 PaddleOCR 团队 | https://github.com/PaddlePaddle/PaddleOCR | Apache-2.0 | 随 RapidOCR wheel 分发的三个 ONNX，合计 13.08 MB |

这三个 ONNX 是**权重**，按上面的 Apache-2.0 使用；RapidOCR 的封装代码同为 Apache-2.0。仓库自身不重分发任何模型文件，`pip install` 时装上。

### 通用工具与平台

| 项目 | 维护方 | 地址 | 许可证 | 用途 |
|---|---|---|---|---|
| FFmpeg / ffprobe | FFmpeg 项目 | https://www.ffmpeg.org/ | LGPL / GPL，依构建选项 | 抽音频、素材体检、抽帧、在线直链与 DASH 解码 |
| yt-dlp（可选） | yt-dlp 社区 | https://github.com/yt-dlp/yt-dlp | Unlicense | 在线平台解析底座（B 站/微博/央视网/YouTube 等）；缺失时明确报错，不影响本地流程 |
| ONNX Runtime | Microsoft | https://github.com/microsoft/onnxruntime | MIT | ONNX 对照方案的推理后端 |
| NumPy | NumPy 社区 | https://numpy.org/ | BSD-3-Clause | 随依赖带入；OCR 路径逐帧处理图像 |
| Pillow | Python Pillow 团队 | https://python-pillow.org/ | MIT-CMU | 抽帧后的裁剪与缩放（`ocr_subs.py`） |
| Hugging Face Hub / `hf-mirror.com` | Hugging Face / 第三方镜像 | https://huggingface.co/ | 平台服务，非依赖 | 模型下载 |

### 许可边界

- `LICENSE` 的 MIT **只覆盖本仓库原创内容**：文档、脚本、Skill 结构与组织方式。
- 第三方模型权重、推理引擎与运行时**不在授权范围内**，权利归各自维护方。
- 本仓库**不包含**任何权重文件（`*.bin` / `*.gguf` / `*.onnx`）、音频素材、转写产物或凭据。
- `adapters/crypto.py` 的 AES-128-CBC 是按 FIPS-197 / SP800-38A 自行实现的纯 Python 版本（过了 NIST 向量），不含第三方代码；在线平台解析调用可选的 yt-dlp，其许可见上表。
- 转载或再分发请保留 `LICENSE` 与 `references/09-attribution.md` 的署名。

署名口径以官方仓库 owner 为准；归属会迁移（SenseVoice 已从 `FunAudioLLM` 迁到 `QwenAudio`），用前请复核。核实日期 2026-11-05，来源为各项目 GitHub REST API 与官方模型卡。**SenseVoiceSmall 权重许可本次 HF API 抓取失败，沿用了同日早前的核实结果，商用前必须再打开模型卡确认。**

## 如何贡献

本仓库由 ChenChen913 个人维护，没有商业支持。

- **报问题、提需求**：到 [Issues](https://github.com/ChenChen913/asr-transcription-skill/issues)。请附命令、退出码、错误原文，以及 `check_env.py` 的输出（去掉本机路径）。
- **PR**：欢迎，但没有固定流程，也不保证及时处理。改动前先开 Issue 说清要解决什么，避免大改被拒。
- **提交前**：十六套离线测试全绿，并在清空 `PYTHONUTF8` / `PYTHONIOENCODING` 的环境复跑一遍；有 ffmpeg 的机器再跑一遍 `run_media_unit.py`（见[开发](#开发)）。
- **不要提交**：模型权重、音频素材、逐字稿、凭据、本机绝对路径。
- **不要为了接更多模型而加功能**。这个仓库的目标是转写质量与可靠工作流，不是模型数量。

## 许可证

[MIT](LICENSE) © 2026 ChenChen913

`LICENSE` 只含标准 MIT 正文，授权边界与第三方归属写在 [`NOTICE.md`](NOTICE.md)。第三方项目的权利归各自维护方，本仓库不对它们主张任何权利。

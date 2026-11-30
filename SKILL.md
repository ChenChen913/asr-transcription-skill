---
name: asr-transcription
description: "This skill should be used when converting audio or video into readable Chinese transcripts on a local or offline machine — extracting an embedded text subtitle track, reading burned-in subtitles with OCR, cross-checking what was heard against what was shown, choosing an ASR engine (faster-whisper / SenseVoice), setting transcription parameters, building a batch pipeline, checking transcripts for hallucinations and missing segments, diagnosing GPU/DLL/encoding failures, or verifying model licenses and attribution. Also use it for online video links: resolving a platform URL (央视频 / 央视网 / B站 / 微博 / YouTube / 抖音 and others), fetching only the audio or frames you need instead of downloading the whole file, preferring an official subtitle track or provided official text over re-running ASR, grabbing frames, and producing a sourced digest. Trigger phrases include 转写、语音转文字、逐字稿、ASR、Whisper、SenseVoice、质检、幻觉、漏段、标点、字幕轨、内嵌字幕、硬字幕、OCR 字幕、互校、视频链接、在线视频、B站、抖音、快手、微博、视频号、央视网、央视频、YouTube、解析视频、这期讲了什么、抽帧、视频摘要、视频解读、官方稿、m3u8."
agent_created: true
---

# 音视频转写成可读文稿

## 目的

把多轮实测沉淀成可复用的执行流程：选方案 → 准备环境 → 统一抽音频 → 转写 → 交叉核对 → 质检 → 精编 → 留痕。核心结论是**两条通路、互相校验**：

- **听**（ASR）：覆盖全片、有断句，但同音字会错（`RAG`→`RAW`）。
- **看**（字幕轨 / 画面 OCR）：专名和数字常常更准，但会认错形近字（`懵逼`→`憎逼`），也可能根本没有字幕。
- 两者都不完美，所以既不能二选一，也不能揉成一份；正确做法是**逐段对照、只看分歧**。

主力方案仍是 faster-whisper turbo / GPU，另加一个纯 CPU 的异源方案做快速预览和第二意见；全部靠质检流程兜底。

**输入分两类，入口不同但下游同一条流水线**：本地音频/视频文件走「抽音频 → 听/看 → 互校」；在线视频链接先**解析平台、只取需要的片段**（不下载整片），再汇入同一套 ASR / 字幕 / OCR / QC，最后可选产出带来源标注的摘要。

## 何时使用

- 把一批视频或音频转成中文逐字稿
- 视频自带字幕轨，或字幕烧在画面里，想先试试不靠听写能拿到多少
- 已有语音稿和字幕稿，想知道哪几段两边说法不一致
- 在 Whisper 系与中文轻量模型之间选型，或评估是否值得补第二套引擎
- 配置 GPU 推理、下载模型、编写批处理脚本
- 排查异常结果：开头复读提示语、结尾冒出片尾话术、中间整段丢失、全文无标点
- 判断某份结果能不能宣称「准确率提升」
- 核对第三方模型或项目的归属与许可证
- 拿到一条视频链接，想知道**能不能解析、是什么平台、时长多少、有没有字幕**，再做决定
- 只想转写视频里的某几分钟、或只想抽几张画面，不想等整片下载
- 有平台字幕轨或手头有官方文字稿，想先看能不能免掉重复听写
- 要一份「这段视频讲了什么」的文稿/摘要，并明确哪些内容来自语音、哪些来自官方文字

## 渐进式加载（三级）

1. 本文件的 `name` + `description` 常驻上下文，决定是否触发。
2. 触发后只读本文件（< 5k 词）：拿流程骨架与路由表。
3. **按需**再读 `references/` 下的单个文件；不要一次全读。长文件用 grep 定位，脚本可直接执行而不必读进上下文。

## 能力归属（别高估自动化）

| 类别 | 含义 | 对应环节 |
|---|---|---|
| **已自动化** | 脚本直接产出结果 | `check_env.py` 自检（v1.6 含真跑 ffmpeg 探针）、`extract_subs.py` 抽字幕轨（v1.6 可直接给平台链接）、`ocr_subs.py` 画面 OCR、`transcribe.py` 转写（v1.6：视频/链接输入、CPU 默认档、`--vocab`、繁简/标点归一）、`batch_transcribe.py` 批量转写、`merge_sources.py` 听看互校、`qc_check.py` 质检、`probe_media.py` 平台解析、`media_stream.py` 按窗口取流、`frame_grab.py` 抽帧、`online_transcribe.py` 在线按需转写、`video_digest.py` 文字稿+抽帧+摘要、`to_subtitle.py` 字幕导出（SRT/VTT）、`task_status.py` 任务状态判定、`cleanup.py` 清理本工具残留（默认只列不删）、各 `tests/` 套件 |
| **Agent 工作流** | Skill 指导 Agent 调命令、判读结果、组织复核 | 抽音频、异源方案对照、精编留痕；判断该走「先查稿」还是「直接听写」、向用户要 Cookie/官方稿、核对平台状态 |
| **手动** | 必须人工判断 | 首末段回听、**判定互校分歧里谁对**、建术语表、提供标准答案、商用许可核对；DRM/付费内容的合法性判断、平台登录授权、外部官方稿与视频是否真的对应 |

> 「文档写了完整流程」≠「工具已自动实现」。**SenseVoice q8 GGUF 只有文档命令、没有对应脚本**，是可选的独立对照方案。批处理已有脚本（`batch_transcribe.py`），但它只做串行四件事，不排队、不并发。平台支持按实测分级（`references/11-platforms.md`），**没真测过的平台不要写成已验证**。

## 工作流骨架

### A. 本地文件（原有主力路径）

| 步 | 动作 | 谁来做 | 需要时读取 |
|---|---|---|---|
| 0 | 回答开测四问：本轮要回答什么、判分依据在不在、口径红线是否定好、产物会不会覆盖旧结果 | 人工 / Agent | `references/02-workflow.md` |
| 1 | 环境自检（显卡、模型目录、CUDA DLL 文件、ffmpeg、版本锁；v1.6 起真跑 ffmpeg→ffprobe 音频探针），并**跑一句真实推理**确认 DLL 能加载（`--infer-model <模型目录>`） | 脚本 + 人工确认 | `references/06-environment.md`、`scripts/check_env.py` |
| 2a | **先探字幕轨**：有文本字幕轨（或同目录有 srt）就直接抽，省掉 2b–5；只认文本轨，PGS/硬字幕不在此列 | 脚本 | `references/02-workflow.md` §2.0、`scripts/extract_subs.py` |
| 2b | 用 FFmpeg 统一抽 16 kHz 单声道 WAV，所有方案共用同一份输入 | Agent 命令 | `references/02-workflow.md` |
| 2c | **没有字幕轨就 OCR**：`ocr_subs.py` 先探有没有会变的字幕带，有才逐帧读；带内的固定文案按变化节奏剔除、双语按 `--language` 取主语言；字幕在顶部、竖排、花字读不到 | 脚本 | `references/02-workflow.md` §2.1、`scripts/ocr_subs.py` |
| 3 | 主力转写：直接跑 `scripts/transcribe.py`（faster-whisper + turbo / GPU；`--wav` 也接受视频文件与 `http(s)` 链接，纯 CPU 默认 `beam_size=1`，专名用 `--vocab`），GPU 失败自动回退 CPU，中文输出默认繁→简 + 无标点时规则补全，产出 qc_check 可读的 JSON + MD | 脚本 | `references/01-selection.md`、`references/03-parameters.md` |
| 4 | 可选：异源轻量方案跑一遍，作为快速预览 / 第二意见 / 漏段线索（**无脚本**） | Agent 命令 | `references/01-selection.md`、`references/03-parameters.md` |
| 5 | 对齐全片：有"看"的产物就跑 `scripts/merge_sources.py`，只把分歧段交给人工 | 脚本 + 人工 | `references/02-workflow.md` §2.2 |
| 6 | 执行「转完必做三查」与质检（`scripts/qc_check.py`） | 脚本 + 人工 | `references/04-quality.md` |
| 7 | 精编：术语表、标点、数字规整；留痕并复核许可证 | 人工 | `references/05-vocabulary.md`、`references/09-attribution.md` |
| 8 | 要字幕文件就用 `scripts/to_subtitle.py` 从已有 JSON 导出 SRT / VTT（不重跑 ASR、不改原 JSON） | 脚本 | `scripts/to_subtitle.py`、`README.md`「任务状态与字幕导出」 |

### B. 在线视频链接（先解析，再决定花多少成本）

| 步 | 动作 | 谁来做 | 需要时读取 |
|---|---|---|---|
| 0' | **解析**：`probe_media.py <URL>` 看平台、标题、时长、清晰度、音频流、字幕轨、`status`。**解析失败 ≠ 视频不存在** | 脚本 | `references/11-platforms.md`、`scripts/probe_media.py` |
| 1' | **先查稿**：有平台官方字幕轨 → 下载解析；用户有官方文字稿 → `--official-text`。校验覆盖率/时间轴/对应关系，够了就**跳过 ASR** | 脚本 + 人工核对 | `references/13-official-text.md`、`scripts/video_digest.py` |
| 2' | 需要听写时**只取需要的窗口**：`online_transcribe.py --start/--end`，模型只加载一次，时间戳按窗口偏移合并为绝对时间；整片要转就分批窗口 | 脚本 | `references/12-online-video.md`、`scripts/online_transcribe.py` |
| 3' | 需要画面就 `frame_grab.py`：`--at` / `--interval` / `--count` / `--scene`，HLS 一帧只下一个分片，自动去重并写 `index.json` | 脚本 | `references/12-online-video.md` |
| 4' | 要成品（文稿 + 摘要）用 `video_digest.py` 编排：解析 → 文字来源 → 抽帧 → 按需 ASR → 抽取式摘要 → QC → `digest.json` + `digest.md` | 脚本 | `scripts/video_digest.py` |
| 5' | 质检同本地：`qc_check.py`；**窗口转写**按 `window` 口径判密度，短窗口跳过密度告警，tail/gap 仍按绝对时间轴 | 脚本 + 人工 | `references/04-quality.md` |
| 6' | 输出与留痕：JSON 里的平台、URL、状态、文字来源、帧索引、QC 结果都要能追溯；不保存带签名的媒体 URL | 脚本 | `references/13-official-text.md` |

> 在线路径的硬前提：**不下载整片**。一小时的节目约 350 MB；两分钟 ASR 窗口 1–3 MB，一帧约 1 MB。做不到窗口取用时（例如平台只给整段下载），先明说成本再决定，不要静默开下。

## 方案分层与决策入口

| 层 | 方案 | 什么时候用 |
|---|---|---|
| **零成本前置** | 内嵌文本字幕轨 / 同目录 srt（`scripts/extract_subs.py`） | 素材自带字幕——不推理、不花钱、不会听错人名，先试这个 |
| **在线零推理前置** | 平台官方字幕轨 / 用户官方文字稿（`video_digest.py` 的 `--text-source` / `--official-text`） | 链接类素材先看有没有现成全文；校验覆盖率后可跳过 ASR |
| **看：画面 OCR** | PP-OCR 逐帧读下半幅（`scripts/ocr_subs.py`） | 没有字幕轨、字幕烧在画面里；约 0.38 s/帧，比转写慢，按需跑 |
| **默认推荐** | faster-whisper + turbo / GPU（`scripts/transcribe.py`、`scripts/online_transcribe.py`） | 符合已验证环境、要速度与稳定 |
| **按需取用** | `media_stream.py` / `frame_grab.py` | 只转某几分钟、只抽几张图；本地文件与在线链接都支持 |
| **备用 / 可选** | turbo / CPU、large-v3 / GPU、SenseVoice q8 GGUF / CPU | 显卡被占、疑难片段复核、需要异源第二意见 |
| **实验性** | Qwen3-ASR、FunASR Python 版、WhisperX、说话人分离 | 资源充足且明确要扩展；**本机未验证** |

> 五个判断问题（有无 GPU / 资源够不够 / 要快还是要准 / 要不要异源交叉 / 主方案失败怎么办）见 `references/01-selection.md`。**turbo 与 large-v3 同源，不算独立异源验证。**

## 决策路由

| 遇到什么 | 读取 |
|---|---|
| 选哪套方案、速度与资源大概什么量级、五问决策 | `references/01-selection.md` |
| 流程怎么排、断点续跑、产物命名 | `references/02-workflow.md` |
| 参数怎么填、GPU DLL 报错、CPU 回退、版本锁 | `references/03-parameters.md` |
| 质检、四个指标、标准答案、抽帧边界、幻觉形态 | `references/04-quality.md` |
| 英文缩写 / 产品名 / 人名听错（含 `--vocab` 术语表用法） | `references/05-vocabulary.md`、`scripts/transcribe.py --vocab` |
| 纯 CPU / 手机 proot / 非 Windows 环境、check_env 探针、清理残留 | `references/06-environment.md`、`scripts/check_env.py`、`scripts/cleanup.py`、`docs/实测报告_20261130_新闻周刊.md` |
| 环境核查、内存显存红线、安装下载、许可证口径 | `references/06-environment.md` |
| 任何「跑不起来 / 结果不对」的排查 | `references/07-pitfalls.md` |
| 结论能不能写、哪些不能外推 | `references/08-methodology.md` |
| 某个模型是谁做的、什么许可证 | `references/09-attribution.md` |
| 这条链接能不能解析、属于哪个平台、要不要 Cookie | `references/11-platforms.md`、`scripts/probe_media.py` |
| 在线链路怎么取流、HLS 分片/加密/断流怎么处理、成本多少 | `references/12-online-video.md`、`scripts/media_stream.py` |
| 有字幕/官方稿，能不能不跑 ASR、怎么判断可信 | `references/13-official-text.md`、`scripts/video_digest.py` |
| 要真正跑一条转写、或查看输出 JSON 结构 | `scripts/transcribe.py` |
| 素材可能自带字幕、想省掉转写 | `scripts/extract_subs.py`、`references/02-workflow.md` §2.0 |
| 字幕烧在画面里，想先探一下有没有 | `scripts/ocr_subs.py --list` |
| 已经有语音稿和字幕稿，想知道哪里不一致 | `scripts/merge_sources.py`、`references/02-workflow.md` §2.2 |
| 一次跑一整个文件夹（或多目录） | `scripts/batch_transcribe.py`（先 `--dry-run` 看计划） |
| 只想转某几分钟 / 抽几张画面 | `scripts/online_transcribe.py`、`scripts/frame_grab.py` |
| 质检报了 ERROR / RED，想知道区别和阈值 | `references/04-quality.md`、`scripts/qc_check.py` |
| 我的环境算不算已验证、依赖版本要求 | `README.md`「已知限制」、`references/06-environment.md` |
| 直接抄命令 | `references/10-commands.md` |
| 想要 SRT / VTT 字幕，或想确认这次任务到底算不算完成 | `scripts/to_subtitle.py`、`scripts/task_status.py`、`README.md`「任务状态与字幕导出」 |
| 在线转写漏了窗口 / 时间轴可疑，怎么判断能不能用 | `references/12-online-video.md`、`scripts/online_transcribe.py`（`task_status`、`timeline`） |
| 想理解本地与在线能力怎么拼成一套 | `docs/融合架构.md` |
| 阅读未拆分的完整原文 | `docs/转写经验_通用版.md` |

## 三条铁律

1. **转完必做三查**：开头 30 秒（提示语回音 / 真实开场被吃掉）、结尾 30 秒（片尾话术 / 末段结束时间越过音频时长）、中间任意 > 8 秒的长间隙。三项都是硬检查；四个数字指标全过也不能免。注意「尾部空」算出负数时不是合格，而是多出来的幻觉段。
2. **没有可信标准答案就不报准确率**：有人工稿、官方字幕或**内嵌文本字幕轨**（`extract_subs.py` 抽出来的才算）才能算字错率；**画面 OCR 稿是另一份证据，不是标准答案**，两路一致也不等于准确率；差异度不是准确率。**平台字幕轨也只是证据**，未经人工校对不能当标准答案。
3. **同源两版不等于两双眼睛**：turbo 与 large-v3 共享编码器，一致只降低风险；要独立第二意见必须换不同架构的引擎。**听与看才是真正的两双眼睛**——它们读的是两种完全不同的信号。

**在线补充口径**：①**解析失败 ≠ 视频不存在**，`needs_cookie` / `unsupported` / `error` 要分开说；②**不绕过 DRM / 付费权限**，拿不到就明说；③**不下载整片**，能窗口取用就窗口取用，做不到先报成本；④摘要只做**抽取式**，没有视觉模型就不假装理解画面（`visual.available=false` 并给原因）。

**默认口径（2026-11-06，25 条中文面试视频 / 48.7 分钟实测）**：听 25/25 出稿、看 24/25；`RAG` 被听成 `RIG` / `REG` 32 次、看 0 次，`DeepSeek` / `LangChain` / `Claude` 听写一次未对；反过来 `Agent` 被 OCR 读成 `a整` / `急诊` 15 次。**听出底稿，看只用来纠专名和数字**；看覆盖不到的地方，英文术语靠术语表。另有一条 17.66 秒整段漏读（快语速中英混读，关 VAD 仍读不出），只能靠 LONG GAP 抓到。

**平台实测口径（2026-11-30）**：央视频 / B 站 / 微博（`t.cn` 短链自动展开后可直接读）/ 央视网 / YouTube（需代理）已真跑通；抖音 / 西瓜 / 优酷 / Vimeo 需 Cookie；腾讯部分支持（标题/时长缺失）；小红书 / 爱奇艺当前解析失败；快手 / 微信视频号无公开可解析地址——视频号流只在微信内部经 `WeixinJSBridge` 下发，只能手动保存或用 `wx_channels_download` 这类代理注入工具导出。逐平台证据与复测命令见 `references/11-platforms.md`。

## 硬约束

- 离线优先；上传素材只发生在用户明确要求的在线解析，且不引入 torch 系重依赖（本机可用运行内存常低于 6 GB）。
- 一次只加载一个模型，串行执行；GPU 与纯 CPU 方案不要并发，否则资源读数互相污染。在线转写也遵守：**一次任务只建一次模型**。
- 峰值资源必须连续采样（前后各采一次只能看到残留）。
- 不改原始输出；重跑写新目录；每个数字标出处，推测标推测。
- 现成环境先自检再决定是否安装，别重复下载模型。
- **删模型、卸载依赖、清全局缓存这类破坏性操作默认不做**；临时文件只在任务目录内清理，失败也要清残留。v1.6 的 `scripts/cleanup.py` 遵守这条：默认 dry-run 只列不删，`--yes` 才删，模型目录必须显式 `--model-dir`，永不 pip uninstall / 清共享缓存。
- **纯 CPU 也是一等路径**（手机 proot / 无显卡）：不写 `--beam-size` 时 CPU 默认 1；`rtf_x` 是 `duration / asr_s`，**越大越快**，CPU 3.4× 与 GPU 11× 是同一口径。
- **Cookie / Token 不进日志、不进产物 JSON**；错误摘要输出前打码；不保存带签名的完整媒体 URL。
- **不绕过 DRM**（Widevine / PlayReady / FairPlay）；不处理付费/权限绕过；只处理公开直链与标准 HLS AES-128。
- **yt-dlp 是可选依赖**：没装时本地转写照常，在线适配器明确报「需要安装 yt-dlp 或用本地文件」，不静默降级成假成功。
- 关闭 `initial_prompt` 会让标点密度几乎归零，不要关；输出只有**段级**起止时间（`s/e/t`），没有词级 `words`，`transcribe.py` 因此不开放 `--word-timestamps`。
- `qc_check.py` 分两级：**ERROR** = 确定的数据/格式错误（含 `NaN`/`Infinity` 等非有限数值，必须修输入），**RED/REVIEW** = 需人工复核的风险信号（不等于判错）。时间戳**能解析不等于时间轴有效**：负起点 / `end < start` / 乱序会让三个时间指标置 `null`、`has_timestamps=false`，文本指标保留。两者在文本与 `--json` 模式都返回退出码 1；阈值严格大于（`gap > 8.00 s`、`overrun > 0.50 s`），等于阈值不触发。
- 在线转写 JSON 的 `duration` 是**绝对时间轴末尾**，另有 `window` 块；`qc_check.py` 据此按窗口算密度、< 60 s 跳过密度告警。旧 JSON 无 `window` 时行为不变。
- **任务状态统一为 `task_status` 四态**（`completed` / `partial` / `needs_review` / `failed`，另有 `task_reasons`）：写 MD、退出码 0 都不等于 `completed`；`partial` = 已知覆盖不足（缺窗口 / 字幕只覆盖部分 / 批量部分失败），`needs_review` = 有信号提示可能出错（时间轴不可靠、QC REVIEW、来源待裁决），`failed` = 没有可用产物。原 `status` / `qc.status` 键与词表不动。
- 四个数字指标全过也不能替代三查；RED 只说明「去看一眼」。

## 可执行脚本

- `scripts/extract_subs.py`：**抽内嵌文本字幕轨**（或同目录 `.srt/.ass/.ssa/.vtt`；v1.6 `--input` 也可直接给 `http(s)` 视频链接，经 `adapters/` 解析后把流 URL + 安全请求头交给 ffprobe/ffmpeg，需要登录态用 `--cookies`；只有整段下载一条路的链接会被拒绝并提示先下载），产出与转写同 schema 的 JSON + MD，外加 `<key>.srt` 留档。零推理、秒级，`"engine": "subtitle-track"`。只认文本轨：PGS/VobSub 会拒绝并提示需要 OCR，硬字幕不在此列；时间轴原样保留，重叠只在 `stats.overlaps` 报数。退出码 0/2/3（3 = 一份都没抽出来，转写照常；平台流里通常没有字幕轨，所以链接输入常见结局就是 3）。
- `scripts/ocr_subs.py`：**画面硬字幕 OCR**，`"engine": "ocr"`，产出同上 schema。先抽样定位字幕带（按字号分位数保留大字，再按中心开窗评分，**不做单链聚类**——屏幕录制里界面文字会把整个下半屏连成一条；**纯字幕画面只有一个字号层级时，分位数这一刀会把大半字幕框砍掉导致"探不到字幕带"，此时原样重试**，见 `references/02-workflow.md`），探不到字幕带就明确说没有，不硬读。定位之后**按物理行读**：双语字幕按 `--language` 只留主语言（否则字数翻倍、互校相似度被译文拖垮），再按「一次停留连续多少帧几乎不变」剔除固定文案——实测口播 2 帧、要点条 9–17 帧；删的是**那几段停留的 `(槽位, 帧)`**，不是"所有长得一样的文字"（否则后面人物说出同一句话会被一起删掉，已复现）。代价是散落在相邻槽位、只停 1 帧的要点条碎片会残留；宁可多留可见文字，不静默删真台词。逐帧都在变的图表仍分不开。**若字幕带里有上下两行**，窄裁剪会把两行并成一个框读成乱码，改用整块下半幅检测、接受范围覆盖两行（约 10 倍耗时，单行素材不触发）。剔除与取舍都写进产物头部。需要 `rapidocr_onnxruntime` + `onnxruntime`（13 MB 模型随 wheel），未装时明确报错退出，不影响其他脚本。约 0.38 s/帧。
- `scripts/merge_sources.py`：**听看互校**。逐段对齐两份 JSON，算相似度，分成 一致 / 接近 / 不一致 / 只有语音 / 只有字幕 五类，MD 只列需要人看的段落。会先测两路时间偏移（字幕比语音晚几秒很常见）并按此对齐，但**不改任何一边的原始时间**；数字或术语只在一边出现时会升级为"不一致"。**不产出合并稿，也不裁决谁对。两路文字不同（英文原声 + 中文字幕）时直接说明不可对照，不按分歧去改稿；输入时间轴无效（负起点、`end < start`、乱序、非有限数值）时直接拒绝并提示先跑 `qc_check.py`，不再夹值或排序。**
- `scripts/transcribe.py`：**真正执行转写**，输出统一 JSON + 带时间戳 MD（两份各写 `.tmp` 后原子改名，先 MD 后 JSON，所以「有 JSON ⇒ 有 MD」）；仅当错误确属 GPU/CUDA 时才回退 CPU（模型坏、音频坏直接报错，`--no-fallback` 可禁用回退）；产物可直接喂给 qc_check。读输出里的 `device` 字段判断实际用的设备，别只看命令行入参。v1.6：`--wav` 接受 WAV / 本地视频音频容器（ffmpeg 解到临时目录，跑完即删）/ `http(s)` 链接（整段取流，> 1800 s 退出 2 提示改用 online_transcribe），输入种类与取流时间轴写进 `input` 块并并入 `task_status`；`--beam-size` 不写则 cuda 5 / cpu 1（`params.beam_size_source` 记来源）；`--vocab` 术语表注入提示词（只是提示，不保证写对）；`text_norm.py` 默认繁→简逐字归一（`--no-simplified` 关）+ 原文无标点时规则补全（`--punct auto|rule|off`），报告在 `text_norm`，MD 头部写明「非模型判断」。
- `scripts/text_norm.py`：**文本后处理模块**（不是 CLI）。手写 616 条繁=简字表（非 OpenCC，罕见字保留，乾/著只按整词处理）+ 规则标点（只加句末 `。/？` 与常见连词前 `，`，避开「最后/结果/还是」这类歧义词）；import 时断言没有反向 token。只对 `zh` 生效，非中文原样不动。
- `scripts/check_env.py`：只读环境自检，输出版本、显卡、CUDA DLL 文件、磁盘、模型目录状态。v1.6 起真跑探针：ffmpeg 渲染 0.3 s 音频、ffprobe 读回，失败即 `[FAIL]`（假 ffprobe 过得了版本检查、过不了这个）；`--infer-model` 真加载模型推理一次（CUDA 下套用 DLL 目录修复）；无 NVIDIA 时 GPU 段静默，只提示 CPU-only 可用。
- `scripts/cleanup.py`：**清理本工具的残留**。默认 dry-run 只列；`--yes` 才删。只碰四类：`%TEMP%/asr_window_*` 等临时目录、`--dirs` 下一层的 `*.part/*.tmp/*.lock`（`--wav` 连 WAV）、`--pycache`、显式 `--model-dir`（必须含 `model.bin`+`config.json`，盘符根/家目录/仓库/临时根一律拒绝）。不 pip uninstall、不碰 pip/HF 缓存；有拒绝项退出 2。
- `scripts/batch_transcribe.py`：多目录/多模式**串行**批处理，跳过已完成、失败隔离，每文件产出与单跑同 schema 的 JSON + MD，汇总写 `_batch/summary.json`；退出码 0/1/2。**不做并发、队列、重试调度**——状态就是那些输出产物本身。「已完成」要求 JSON + MD **两份都完整**且 `task_status` 不是 `failed`；`--force` 也把两份一起挪成 `.prev`。**批次继承单文件状态**（v1.5）：`results[].task_status` / `task_reasons` 原样取自每个 JSON（无字段的历史产物按 error / QC / timeline 推断并标 `task_status_origin=inferred`），顶层 `task_counts` 与 `task_status` 按 全部 completed → `completed`、有 needs_review → `needs_review`、有失败但有可用结果 / partial / 中断 → `partial`、全部失败或无输入 → `failed` 汇总；**退出码 0 / `ok` 计数不等于批次 `completed`**，以 `summary.json` 的 `task_status` 为准。视频可以直接丢进去：非 WAV 先用 ffmpeg 解到 `_batch/audio/`（重跑复用，`--force` 重抽），缺 ffmpeg 时在开跑前退出 2。解码先写 `.part-<pid>.wav`，用 `wave` 校验声道/采样率/位宽/末尾可读后才原子替换；失败或超时清理临时文件，残缺缓存会触发重解码。备份任一产物失败会回滚已移走的那份并让当前任务失败，不静默继续。
- `scripts/qc_check.py`：输入校验（ERROR）+ 四项粗筛 + 三查硬规则（RED/REVIEW）；另查**解码器复读**（同一短语刷满一个 30 秒窗口，长片配乐段会出现，关 VAD 也救不回），报出时间戳与字数；无真实时间戳或时间戳无效时时间类指标为 `null` 并标 N/A，duration 无效时明确报「无法检查」；`--json` 始终是严格 JSON。窗口感知：JSON 有 `window` 时密度按窗口长度、短窗口跳过密度告警；JSON 带 `timeline` 时，`incomplete` 报 `AUDIO WINDOW INCOMPLETE`、`reliable=false` 报 `TIMELINE UNRELIABLE` 两条 RED。
- `scripts/probe_media.py`：**只解析不下载**。打印平台、标题、时长、格式/清晰度、音频流、字幕轨、登录要求、`status`；`--json` 导出、`--all` 看所有候选适配器、`--list-platforms` 看平台目录。适配器按「央视频 > 央视网 > 直链 > yt-dlp > 本地」分派，失败按 needs-cookie / unsupported / error 分类并给中文提示。
- `scripts/media_stream.py`：**按窗口取用媒体**。`--list` 列流与分片；`--audio out.wav --start 60 --end 80` 只取这段音频（16 kHz 单声道）；HLS 按分片取、AES-128 解密、`EXT-X-MAP`/`BYTERANGE`/`DISCONTINUITY` 处理；**缺失分片不再把后面的音频前移**——按连续成功区间分别解码、缺失处补静音，返回 `timeline`（`reliable` / `incomplete` / `missing_intervals` / `audio_intervals` / `audio_seconds`）与 `missing_fragments`；抽帧时目标时刻所在分片缺失直接报错，不拿相邻分片冒充。单窗口上限 1800 s / 600 分片 / 512 MB；DRM 明确拒绝。v1.5 用 ffmpeg 生成的真实 TS / fMP4 清单（PTS 重置、采样率/声道变化、缺失与损坏分片）实测：跨 discontinuity 的音频块位置误差 ≤ 20 ms，缺失 → `partial`，解出时长不符 → `reliable=false` → `needs_review`（`tests/run_media_unit.py`；真实在线平台的 discontinuity 清单尚未专门取样）。
- `scripts/frame_grab.py`：**抽帧**。`--at 65,1:30` / `--interval` / `--count` / `--scene` 四种模式；HLS 一帧只下一个分片、直链走 Range、本地免费；RGB 指纹去重、唯一文件名、数量上限（默认 120，硬上限 500）、`index.json` 索引、`--reuse` 复用已抽帧。
- `scripts/online_transcribe.py`：**在线/本地按需转写**。复用 `transcribe.py` 的模型加载、参数、GPU→CPU 回退与结果结构，**一次任务只建一次模型**；按窗口取音频、段级时间戳加偏移合并为绝对时间轴；单窗口失败记 `failed_windows` 不拖垮整批；输出与 transcribe 同 schema 的 JSON + MD，新增 `source` / `windows` / `window` / `failed_windows` / `timeline`（真实取到的音频区间、缺失区间、覆盖率）/ `task_status` / `task_reasons`；漏窗口、时间轴不可靠、覆盖率不足都会降级为 `partial` / `needs_review`，不再只写 `error: null`；`--qc` 附带 QC 结果。
- `scripts/video_digest.py`：**编排成品**。解析 → 文字来源（`--text-source auto/asr/subtitle/file`、`--official-text`、`--allow-auto-captions`）→ 覆盖率与时间轴校验（`assess_text`）→ 按需 ASR → 抽帧 → 抽取式摘要（语音 / 官方稿 / 综合，综合注明"仅文字"）→ QC → `digest.json` + `digest.md`；`--mode auto/transcript/frames/official`；无视觉模型时 `summary.visual.available=false` 并说明原因。摘要会去重（不再把同一句广告重复选 6 次）、按时间桶覆盖全片而不是总选开头、逐句带原时间戳并标来源（`asr` / `official`）；综合摘要与语音摘要同源时不再重复渲染。输出带 `task_status` / `task_reasons`。退出码 0 / 2 参数或输入问题 / 3 无文字无画面 / 4 转写失败。
- `scripts/to_subtitle.py`：**导出 SRT / VTT**。读一个或多个已有产物 JSON（transcribe / online_transcribe / extract_subs / ocr_subs / digest 都能吃），写 `<stem>.srt` / `<stem>.vtt`（或 `--out-dir`）；**只读已有 JSON，不重跑 ASR**，源是 `needs_review` / `partial` 时照常导出但会报告源状态；毫秒取整、小时不封顶、cue 内换行压成空格、VTT 转义 `& < > -->`；负值 / `NaN` / `end < start` / 乱序 / 空文本等坏段跳过并计数，不静默改写；不改源 JSON，目标已存在时默认不覆盖（`--force` 才覆盖）；退出码 0 干净 / 1 写出了文件但有跳过段或某个输入失败 / 2 一份都没写出来（含目标已存在且没加 `--force`）。
- `scripts/task_status.py`：**共享任务状态模块**（不是 CLI）。`normalize` / `worst` / `combine` 三个函数把各脚本的局部信号汇总成 `task_status` 四态与 `task_reasons`，只升不降；被 transcribe / extract_subs / ocr_subs / online_transcribe / merge_sources / video_digest / batch_transcribe 使用。
- `tests/`：**十六套离线回归（2581 条断言）+ 一套需本机 ffmpeg 的真实媒体回归（220 条）**，离线套件零网络 / 零模型 / 零 GPU。`run_smoke.py` 43 类输入 × 文本/JSON 两种模式 1183 条（含复读循环与正常笑声区分、时间轴不完整/不可靠两条 RED）；`run_transcribe_unit.py` 回退决策、耗时口径、产物原子写入 43 条；`run_subs_unit.py` 字幕轨与外挂字幕解析（BOM/CRLF/GB18030/UTF-16/坐标后缀/纯数字正文）、选轨与语言拒绝、无 ffprobe 时外挂回落 79 条；`run_batch_unit.py` 键名/碰撞/跳过判据/摘要编码 + 假 `transcribe.py` 端到端 145 条；`run_batch_status_unit.py` 批次继承单文件 `task_status` 的场景 A–H（全绿 / 单文件 needs_review / 部分失败 / 原因保留 / 全失败 / 中断 / 历史 JSON / 产物不完整），直接断言最终 `_batch/summary.json` 155 条；`run_ocr_unit.py` 文本清洗、物理行切分、双语取主语言、字幕带、固定文案剔除、cue 合并 106 条；`run_merge_unit.py` 中点对齐、相似度分级、数字/术语升级、时间偏移、跨文字判定 74 条；`run_adapters_unit.py` AES NIST 向量、MediaInfo、HTTP、HLS 解析、平台目录、yt-dlp 分类与脱敏 126 条；`run_stream_unit.py` 路由、窗口取音频/帧、分片缺失后的时间轴映射、discontinuity、解码隔离、上限与校验 174 条；`run_frames_unit.py` 时间解析、四种抽帧计划、去重、索引、复用 63 条；`run_digest_unit.py` 字幕解析、可信度评估、摘要去重与时间覆盖、文字来源选择、QC 窗口回归 130 条；`run_online_unit.py` 窗口规划、任务状态判定、时间轴汇总 53 条；`run_status_unit.py` `task_status` 词表与各脚本 `judge_task` 矩阵 46 条；`run_subtitle_unit.py` JSON→SRT/VTT 毫秒取整、坏段跳过、不覆盖、不改源 69 条；`run_skillmeta_unit.py` 本文件 frontmatter 回归（无引号值不得含 `": "`、description ≤ 1024、可被 YAML 解析；对加引号前的旧版会复现 `mapping values are not allowed`）21 条；`run_v16_unit.py` 繁简/标点、CPU 默认 beam 与回退换档、术语表、视频/链接输入装配、extract_subs 链接头与别名、check_env 真探针与假二进制、cleanup 拒绝规则 114 条（平台链接用 mock `probe`，不是真平台验证）；`run_media_unit.py` ffmpeg 现场生成 TS/fMP4 discontinuity 清单经真实 `fetch_audio` 解码核对时间轴、缺失/损坏分片走到 QC 与任务状态、导出的 SRT/VTT 由 ffprobe/ffmpeg 解析 220 条（ASR 为假模型，不是在线平台验证；无 ffmpeg 时 SKIPPED）。

> 第三方项目、维护方、许可证见 `references/09-attribution.md`（含 yt-dlp / FFmpeg / video-digest 架构参考）；本机实测环境快照见 `references/06-environment.md` §7.1.1，已验证范围见 `README.md`「已知限制」。换机器时先按 `references/06-environment.md` 复核，不要照抄任何数字。版本规划见 `ROADMAP.md`，融合架构见 `docs/融合架构.md`。

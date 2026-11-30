# facts.md

> README 的唯一事实来源。A 部分由脚本扫描与实跑得到，B 部分来自作者既有文档（ROADMAP / docs / references）并经本人确认。
> 生成日期 2026-11-30（v1.4 时间轴契约、统一任务状态与字幕导出后刷新）。数字后面都附了产生它的命令。

## A. 可自动提取的事实

1. **项目类型**：Agent Skill 包（三级渐进加载：`SKILL.md` + `references/`），附 14 个可脱离 Skill 机制独立运行的 Python CLI 脚本，外加 2 个被它们共享的模块 `task_status.py` / `text_norm.py`。分类按 07-插件（宿主兼容范围）+ 10-AI 小项目（外部依赖、能力边界）。
2. **主语言 / 运行时**：Python 3；文档中文。运行时下限 Python 3.13.x。`python -V` → `Python 3.13.3`。
3. **安装命令**（源码目录实测路径 `~/.agents/skills/asr-transcription`，DSH 用户级 Skill 目录；旧版 `~/.workbuddy/skills` 仍可用）：
   `git clone https://github.com/ChenChen913/asr-transcription-skill.git "$env:USERPROFILE\.agents\skills\asr-transcription"`
4. **依赖安装**：`python -m pip install -r requirements.txt`（听），OCR 另加 `-r requirements-ocr.txt`；在线视频另可选装 `yt-dlp`（不装时仅在线适配器不可用，本地转写照常）。
   `python -m pip show faster-whisper ctranslate2 av rapidocr-onnxruntime onnxruntime` → 1.2.1 / 4.8.1 / 18.0.0 / 1.2.3 / 1.24.2；`yt-dlp --version` → 2026.07.23.234303（可选）。
5. **运行命令**：
   - 本地：`python scripts/transcribe.py --wav <wav|mp4|URL> --model <ct2-dir> --out <json> [--tag] [--device cpu] [--vocab terms.txt]`
   - 在线：`python scripts/online_transcribe.py "<URL>" --model <ct2-dir> --out <json> --start 60 --end 140 --qc`
   - 成品：`python scripts/video_digest.py "<URL>" --out-dir digest --start 60 --end 140 --frames 4`
   - 清理（v1.6）：`python scripts/cleanup.py`（dry-run）/ `--yes` 真删 / `--model-dir <ct2-dir>` 显式删模型
6. **测试命令**（十六套离线，全部零网络 / 零模型 / 零 GPU；加一套需本机 ffmpeg 的真实媒体套件）：
   - `python tests/run_smoke.py` → `43 cases x (text + --json), 1183 assertions, 0 failures.`
   - `python tests/run_transcribe_unit.py` → `43 assertions, 0 failures.`
   - `python tests/run_subs_unit.py` → `79 assertions, 0 failures.`
   - `python tests/run_batch_unit.py` → `145 assertions, 0 failures.`
   - `python tests/run_batch_status_unit.py` → `155 assertions, 0 failures.`
   - `python tests/run_ocr_unit.py` → `106 assertions, 0 failures.`
   - `python tests/run_merge_unit.py` → `74 assertions, 0 failures.`
   - `python tests/run_adapters_unit.py` → `126 assertions, 0 failures.`
   - `python tests/run_stream_unit.py` → `174 assertions, 0 failures.`
   - `python tests/run_frames_unit.py` → `63 assertions, 0 failures.`
   - `python tests/run_digest_unit.py` → `130 assertions, 0 failures.`
   - `python tests/run_online_unit.py` → `53 assertions, 0 failures.`
   - `python tests/run_status_unit.py` → `46 assertions, 0 failures.`
   - `python tests/run_subtitle_unit.py` → `69 assertions, 0 failures.`
   - `python tests/run_skillmeta_unit.py` → `21 assertions, 0 failures.`（v1.6；SKILL.md frontmatter 回归）
   - `python tests/run_v16_unit.py` → `114 passed, 0 failed`（v1.6；有 ffmpeg 时含真实解码/探针用例）
   - `python tests/run_media_unit.py` → `220 assertions, 0 failures.`（需本机 ffmpeg/ffprobe；缺失时打印 SKIPPED 退出 0。ffmpeg 现场生成 TS/fMP4 discontinuity 清单经真实 `fetch_audio` 解码；ASR 为假模型）
   - 离线合计 **2581** 条断言（v1.5 为 2446，+21 skillmeta、+114 v16）；加媒体套件 **2801** 条。
7. **构建命令**：无构建步骤。语法检查 `python -m compileall -q scripts tests adapters`。
8. **目录结构**（v1.6 提交后 74 个受版本控制文件：v1.5 为 69，本版新增 `scripts/text_norm.py` / `scripts/cleanup.py` / `tests/run_skillmeta_unit.py` / `tests/run_v16_unit.py` / `docs/实测报告_20261130_新闻周刊.md`）：
   - `SKILL.md`（179 行）— 主文件：触发条件 + 本地/在线两套流程骨架 + 路由表 + 铁律 + 硬约束；`description` 已加双引号（1016 字）
   - `adapters/`（12 个文件）— 平台解析层：`base.py` `net.py` `crypto.py` `hls.py` `registry.py` `tools.py` `local_adapter.py` `direct_adapter.py` `ytdlp_adapter.py` `yangshipin_adapter.py` `cctv_adapter.py` `__init__.py`
   - `references/`（13 个文件）— 按问题路由的细节，逐个 grep 定位；11–13 为平台矩阵 / 在线链路 / 官方文字稿
   - `scripts/`（16 个）— 原有 7 个 + 在线 5 个（`probe_media.py` / `media_stream.py` / `frame_grab.py` / `online_transcribe.py` / `video_digest.py`）+ `task_status.py`（统一任务状态）+ `to_subtitle.py`（JSON→SRT/VTT 导出）+ v1.6 的 `text_norm.py`（繁简/标点模块）与 `cleanup.py`（清理 CLI）
   - `tests/`（17 个）— 上述十六套离线断言 + 一套 ffmpeg 真实媒体断言
   - `docs/`（5 个）— 转写经验原文、OCR 调研、参考项目评估、`融合架构.md`、`实测报告_20261130_新闻周刊.md`（PR #2）
   - `ROADMAP.md` — 版本记录、条件触发项、红线
   - `NOTICE.md` — 授权范围与第三方归属声明
   - `requirements.txt` / `requirements-ocr.txt` — 锁版本（听 / 看）；yt-dlp 不写入硬依赖
9. **主要依赖**（最多 10 个）：
   | 依赖 | 版本 | 用途 |
   |---|---|---|
   | Python | 3.13.x | 运行时 |
   | faster-whisper | 1.2.1 | 主转写引擎 |
   | CTranslate2 | 4.8.1 | 推理后端 |
   | PyAV (`av`) | 18.0.0（`av<19`） | 音频解码 |
   | FFmpeg / ffprobe | N-125829（外部，需在 PATH） | 抽音频 / 抽帧 / 直链解码 |
   | NVIDIA CUDA / cuBLAS / cuDNN | 12.6 / 12.x / 9.x（可选） | GPU 算子库 |
   | RapidOCR (`rapidocr-onnxruntime`) | 1.2.3（可选） | 画面 OCR 引擎 |
   | onnxruntime | 1.24.2（可选） | OCR / ONNX 推理后端 |
   | yt-dlp | 2026.07.23.234303（可选） | 在线平台解析（B 站 / 微博 / 央视网 / YouTube 等） |
   | torch | 不安装 | 刻意排除的重依赖 |
10. **环境变量 / 配置项**：**无业务配置文件、无 API key**。代码会读 `HTTPS_PROXY` / `HTTP_PROXY` / `ALL_PROXY`（可选，仅用于把它透传给 ffmpeg，ffmpeg 自己不读这些变量），以及 `PATH`（找 CUDA DLL / ffmpeg / ffprobe / yt-dlp）与子进程的 `PYTHONUTF8` / `PYTHONIOENCODING`；其余参数全走命令行。
11. **CLI 参数**（14 个 CLI 的 `--help` 逐字核对，2026-11-30；`task_status.py` / `text_norm.py` 是共享模块，无命令行）：
    - `transcribe.py`：`--wav`*（WAV / 本地视频音频 / http(s) 链接）`--model`* `--out`* `--tag`(默认 `""`) `--device {cuda,cpu}`(cuda) `--compute`(cuda=float16 / cpu=int8) `--language`(auto) `--beam-size`(cuda 5 / cpu 1) `--min-silence`(300) `--no-vad` `--no-prompt` `--vocab` `--punct {auto,rule,off}`(auto) `--no-simplified` `--hallucination-silence-threshold` `--cpu-threads`(8) `--no-fallback` `--ffmpeg`(ffmpeg) `--keep-audio` `--cookies` `--cookies-from-browser`
    - `batch_transcribe.py`：`--input`* `--out-dir`* `--model`（`--dry-run` 时可省）`--pattern`(默认 WAV + 常见视频/音频容器，非 WAV 自动 ffmpeg 解码) `--recursive` `--force` `--dry-run` `--timeout`(1800 s/文件) `--device` `--compute` `--language`
    - `qc_check.py`：`files...`* `--gap`(8.0) `--tail`(10.0) `--json`
    - `check_env.py`：`--models` `--json` `--infer-model`（v1.6：真加载模型推理 1 s）
    - `extract_subs.py`：`--input`*（文件 / 目录 / http(s) 链接）`--out-dir`* `--stream` `--lang` `--no-sidecar` `--recursive` `--list` `--force` `--timeout` `--ffmpeg` `--ffprobe` `--cookies` `--cookies-from-browser`
    - `cleanup.py`（v1.6）：`--yes` `--dirs` `--wav` `--pycache` `--model-dir` `--json`
    - `ocr_subs.py`：`--input`* `--out-dir` `--fps`(1.0) `--region`(0.50,0.995) `--min-score`(0.5) `--language`(zh) `--no-band` `--calib-frames` `--max-frames` `--recursive` `--list` `--force` `--timeout` `--ffmpeg` `--ffprobe`
    - `merge_sources.py`：`--heard`* `--seen`* `--out`* `--agree`(0.85) `--near`(0.55) `--limit`(40) `--title`
    - `probe_media.py`：`target...`* `--json` `--all` `--list-platforms` `--out-dir` `--prefer-height` `--max-height` `--defn` `--cookies` `--cookies-from-browser` `--timeout` `--no-network`
    - `media_stream.py`：`target`* `--list` `--json` `--audio OUT` `--start` `--end` `--probe-json` `--prefer-height` `--max-height` `--defn` `--cookies` `--cookies-from-browser` `--timeout` `--workers` `--proxy` `--no-proxy` `--keep-temp`
    - `frame_grab.py`：`target`* `--out-dir`(frames) `--at` `--interval` `--count` `--scene` `--scene-threshold`(0.30) `--scene-step`(10.0) `--start` `--end` `--width`(960) `--max-frames`(120，硬上限 500) `--no-dedup` `--dedup-threshold`(8.0) `--reuse` `--index` `--json` + 通用网络参数
    - `online_transcribe.py`：`target`* `--model`* `--out`* `--tag` `--start`(0) `--end` `--chunk`(600) `--device` `--compute` `--language`(auto) `--beam-size` `--min-silence` `--no-vad` `--no-prompt` `--hallucination-silence-threshold` `--cpu-threads` `--no-fallback` `--audio-dir` `--keep-audio` `--proxy` `--no-proxy` `--qc` `--json` + 通用网络参数
    - `video_digest.py`：`target`* `--out-dir`(digest) `--mode {auto,transcript,frames,official}` `--text-source {auto,asr,subtitle,file}` `--official-text` `--subtitle-lang` `--allow-auto-captions` `--force-asr` `--no-asr` `--start/--end/--chunk` `--model` `--frames`(8) `--no-frames` `--at/--interval/--scene` `--width` `--max-frames` `--summary-chars` `--summary-sentences` `--no-qc` `--tag` `--json` + 通用网络参数
    - `to_subtitle.py`：`inputs...`* `--out-dir`(默认与 JSON 同目录) `--format {srt,vtt,both}`(both) `--force` `--json`
12. **退出码**（逐条读 `sys.exit`）：
    - `transcribe.py`：0 成功｜2 输入/模型目录不可用｜3 当前设备失败且未回退｜4 GPU 与 CPU 都失败
    - `qc_check.py`：0 无 ERROR 且无 RED｜1 有 ERROR 或 RED｜2 用法错误
    - `batch_transcribe.py`：0 全部成功｜1 有失败或超时｜2 用法、匹配错误，或匹配到非 WAV 但 PATH 里没有 ffmpeg
    - `check_env.py`：0 必需项齐全且 ffmpeg→ffprobe 探针通过（`--infer-model` 时另含真推理）｜1 缺依赖 / 缺 ffmpeg / 探针失败 / 推理失败 / 指定模型不完整（可作 CI 门禁）
    - `extract_subs.py`：0 至少抽出一份｜2 用法/输入不可用（含链接解析失败）｜3 一份都没抽出来
    - `cleanup.py`：0 完成（或无事可做）｜2 有拒绝项（保护根 / 符号链接 / 非模型目录）
    - `probe_media.py`：0 全部可用｜1 有不可用｜2 探测异常
    - `online_transcribe.py`：0 成功｜2 模型/参数不可用｜3 全部窗口失败｜4 GPU 与 CPU 都失败
    - `video_digest.py`：0 成功｜2 输入/参数问题｜3 无文字无画面｜4 转写失败
    - `to_subtitle.py`：0 干净（该写的都写了，无跳过/失败）｜1 至少写出一个文件，但有 cue 被跳过（非法 / 负值 / 非有限 / `end<=start` / 乱序 / 空文本）或某个输入失败｜2 什么都没写（全部输入失败，或所有目标 `.srt/.vtt` 已存在且未给 `--force`）
13. **模型目录**：必须是含 5 个文件的 CTranslate2 目录。`ls /d/hf-models/faster-whisper-large-v3-turbo | wc -l` → 5：`config.json` / `model.bin` / `preprocessor_config.json` / `tokenizer.json` / `vocabulary.json`；`model.bin` 1,617,884,929 B（约 1.51 GiB）。
14. **已有文档**：`SKILL.md`、`references/01–13`、`ROADMAP.md`、`NOTICE.md`、`docs/`（5 篇）、`README.md` + `README_EN.md`（中英双语）。
15. **仓库**：`https://github.com/ChenChen913/asr-transcription-skill`，分支 `master`，公开，v1.6 提交后 74 个文件（含 PR #1 #2 合入）。
16. **许可证**：MIT，`Copyright (c) 2026 ChenChen913`（`LICENSE` 第 3 行）。`adapters/` 下央视频签名算法为同作者 `video-digest`（MIT）的纯 Python 重写；`yt-dlp`（Unlicense）与 FFmpeg 为可选外部工具，不打包。
17. **性能数字的出处**：本地 ASR：4 段中文短口播（1.31 / 1.50 / 2.12 / 3.90 分钟）、9 种配置共 28 次运行、2026-11-05 单机、波动约 ±30%（`references/01-selection.md` §1.7）。关键值：turbo/GPU 约 19×、turbo/CPU 约 2.6–2.9×、large-v3/GPU 约 6×、SenseVoice q8 GGUF/CPU 约 27–28×。
    在线取用（2026-11-30 实测）：央视频 60–75 s 音频 573 KB / 0.68 s；B 站 20–35 s 音频 480 KB / 0.76 s；单帧约 31–115 KB；41 分钟节目整片约 350 MB（不下载整片）。
18. **演示素材**：仓库内**没有**截图或 GIF（`find . -iname "*.png" -o -iname "*.gif"` → 0）。README 改用 Mermaid 流程图 + 实际终端输出替代。
19. **任务状态（v1.4；v1.5 补批次继承）**：`scripts/task_status.py` 统一四态 `completed` / `partial` / `needs_review` / `failed`（`SEVERITY` 只升不降，原因去重）。`transcribe.py` / `extract_subs.py` / `ocr_subs.py` / `online_transcribe.py` / `merge_sources.py` / `video_digest.py` 写 `task_status` + `task_reasons`，`batch_transcribe.py` 写到 `_batch/summary.json` 顶部。口径：completed = 有产物且无已知缺失；partial = 已知覆盖缺口（窗口缺失 / 字幕只覆盖部分 / 批量部分失败）；needs_review = 有迹象表明可能不对（时间轴不可靠 / QC REVIEW / 来源需人工裁决）；failed = 没有可用产物（无文字无分段 / QC ERROR / 全部窗口失败）。**写出 MD 或退出码 0 都不等于 completed**；旧 `status` / `qc.status` 键与词表不动。**v1.5**：批处理 `results[]` 新增 `task_status` / `task_reasons` / `task_status_origin`，顶层新增 `task_counts`；批次状态由单文件状态 + 进程失败 / 超时 / 中断 / 产物完整性汇总（全部 completed → completed；有 needs_review → needs_review；有失败但有可用结果 / partial / 中断 → partial；全部失败或无输入 → failed）。无 `task_status` 的历史 JSON 按 error / QC / timeline 推断并标 `origin=inferred`，不默认 completed。退出码语义不变（有 failed/timeout → 1）。

## B. 需人工补充（已由作者既有文档提取并经本人确认）

- **一句话描述（中文）**：给 Agent 加载的中文音视频转写技能包：本地听写、字幕与画面 OCR、两路互校，在线视频链接解析与按需取用，质检脚本与第三方归属，附 2581 条离线断言 + 220 条真实 ffmpeg 媒体断言。
- **一句话描述（英文）**：An agent-loadable Chinese ASR skill: local transcription, subtitles, on-screen OCR, cross-checking, online-video resolution with on-demand window fetching, QC scripts and attribution, with 2581 offline assertions + 220 real-ffmpeg media assertions.
- **为什么做这个项目**：来源 `ROADMAP.md` v0.1 条目 + `SKILL.md`「目的」+ `README.md` 第 1 节。核心：多轮实测沉淀，失败多来自流程而非模型；v1.3 起把"在线视频先查稿、只取需要的片段"并入同一条流水线。
- **目标用户**：要把中文口播视频转成可复核稿件的 Windows 用户（有 Python 基础、能读命令行）；以及接手的 Agent。
- **与同类方案的差异**：不做模型封装或云服务；把「质检分级 + 人工三查 + 归属登记」写进流程；没有可信标准答案就不报准确率；在线视频不下载整片、不绕 DRM、解析失败按原因分类而不是谎报成功。
- **已知限制**：`README.md`「已知限制」的已验证范围矩阵 + `references/11-platforms.md` 平台矩阵 + `ROADMAP.md` 阶段 C（C1 无标准答案、C3 词级/说话人未做——SRT/VTT 已由 v1.4 的 `to_subtitle.py` 从产物 JSON 导出、C4 单文件失败无产物）。
- **演示素材路径**：无截图/GIF；使用 Mermaid + 实跑终端输出。
- **贡献口径（本人确认 2026-11-06）**：接受 Issue；PR 欢迎但无固定流程。
- **定位口径（本人确认 2026-11-06）**：技能包 + 可独立运行的脚本。

## 核对记录

- [x] 所有命令实际执行过（十六套离线测试 + `run_media_unit.py` 真实媒体套件、15 个脚本中 14 份 CLI `--help`（`task_status.py` / `text_norm.py` 无命令行）、`pip show`、`ls` 模型目录、在线链路实测）
- [x] 所有环境变量在代码中能搜到（仅 `PATH` / `PYTHONUTF8` / `PYTHONIOENCODING`，无业务变量）
- [x] 目录结构与实际一致（67 个受版本控制文件）
- [x] 无臆造项；查不到的写「未验证」，不补全
- [x] 平台状态只写实测过的（2026-11-30，yt-dlp 2026.07.23.234303）

## 已知偏差（写作时保留，交付时说明）

1. **一句话描述**：本仓库没有 `package.json`。等价字段是 `SKILL.md` frontmatter 的 `description`，但那是 400+ 字符的触发语句，不适合做 < 120 字符的一句话。README 采用上面这句，语义与 `description` 一致，未逐字照抄。
2. **章节顺序**：在标准模板的「已知限制」与「如何贡献」之间插入「第三方项目与许可证」。插入不改变原有章节的相对顺序；原因是作者要求与 `NOTICE.md` 的授权声明必须有可见入口。

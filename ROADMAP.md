# ROADMAP · 版本记录与后续规划

> 本文件记录这个 Skill 已经改了什么、为什么改、接下来什么条件下才做下一轮。
> 面向维护者与接手的 Agent；不含任何具体素材、路径或本机凭据。
> 许可证：**MIT**（见 `LICENSE`；授权范围与第三方归属见 `NOTICE.md`）。核实日期 2026-11-06。

---

## 一、版本记录

| 版本 | 日期 | 做了什么 |
|---|---|---|
| **v1.6** | **2026-11-30** | **PR 合并 + 社区实测报告整改**：① 合并 PR #1（SKILL.md `description` 加引号：原值含 `video links: resolving`，YAML 当成嵌套映射，整份 frontmatter 报 `mapping values are not allowed in this context`，Skill 静默不加载）并压到 1016 字（≤ 1024）；新增 `tests/run_skillmeta_unit.py`（21 条，对旧版精确复现该错误）。② 合并 PR #2（`docs/实测报告_20261130_新闻周刊.md`，ARM 手机 proot 纯 CPU 实测）并逐项整改：**P0** 新增 `scripts/text_norm.py`（手写 616 条繁=简字表 + 规则标点，import 时断言无反向 token），`transcribe.py` / `online_transcribe.py` / `video_digest.py` 默认繁→简归一 + 原文每百字标点 < 1 时规则补全（`--punct auto|rule|off`、`--no-simplified`，报告在 `text_norm`，MD 写明「非模型判断」），摘要分句不再退化；新增 `scripts/cleanup.py`（默认 dry-run、`--yes` 才删、模型目录须显式 `--model-dir` 且含 `model.bin`+`config.json`、盘符根/家目录/仓库/临时根一律拒绝、不 pip uninstall、不碰共享缓存）。**P1** `extract_subs.py --input` 直接吃 `http(s)` 链接（经 `adapters/` 解析，流 URL + UA/Referer 交给 ffprobe/ffmpeg，`--cookies`；只有整段下载一条路的链接明确拒绝）；`transcribe.py --wav` 接受视频/音频容器（ffmpeg 解到临时目录，跑完即删）与 `http(s)` 链接（整段取流 ≤ 1800 s，取流时间轴并入 `task_status`）；CPU 默认参数档：不写 `--beam-size` 时 cpu 1 / cuda 5，`params.beam_size_source` 记来源，GPU→CPU 回退同样换档（实测同一 20 s：cuda 11.05× / cpu 3.41×）。**P2** `check_env.py` 真跑探针（ffmpeg 渲染 0.3 s → ffprobe 读回，失败即 FAIL，假 ffprobe 过不了）+ `--infer-model` 真推理（CUDA 下套 DLL 修复；首次就抓到 check_env 自身缺 `prepare_cuda_dlls`）+ 无 NVIDIA 静默 + 磁盘根按平台枚举。**P3** `--vocab` 术语表（`#` 整行注释、≤ 200 条，注入 `initial_prompt`，只作提示）。JSON 新键全是附加：`input` / `params.beam_size_source` / `params.vocab` / `params.simplified` / `params.punct` / `text_norm`；旧字段与 CLI 不动；无新依赖。新增 `tests/run_v16_unit.py`（114 条，平台链接用 mock `probe`），十六套离线 **2581** + 媒体 220 = **2801** 断言；CI 加入两套新套件。文档：README 中英、SKILL.md、`references/03/05/06/10`、`facts.md`。**未做（只记录）**：仓库体量与依赖锁死未改；`quick_validate.py` 对 `agent_created` 的提示未采纳（平台自身键）；真实在线平台 discontinuity 仍未取样；真平台链接只在本地手动跑过 B 站一条（无字幕轨 → 退出 3），不写成已验证。 |
| **v1.5** | **2026-11-30** | **质量加固（不重构、不加功能）**：① `batch_transcribe.py` 完整继承单文件 `task_status` / `task_reasons`——`results[]` 新增 `task_status` / `task_reasons` / `task_status_origin`，顶层新增 `task_counts`，批次 `task_status` 由单文件状态 + 进程失败 / 超时 / 中断 / 产物完整性汇总（全部 completed → completed；有 needs_review → needs_review；有失败但有可用结果 / partial / 中断 → partial；全部失败或无输入 → failed），退出码语义不变但 **exit 0 + JSON/MD 齐全不再等于批次 completed**；无 `task_status` 的历史 JSON 按 error / QC / timeline 推断并标 `inferred`，不默认 completed；声明 `failed` 的产物不再被当作已完成跳过。旧字段全部保留、CLI 参数不变。② `online_transcribe.run_windows` 修正：`fetch_audio` 返回的 `missing_intervals` 已是绝对区间，旧代码在窗口起点 > 0 时又加了一次窗口偏移，导致顶层 `timeline.missing_intervals` / QC RED 位置错位。③ 新增 `tests/run_batch_status_unit.py`（155 条，场景 A–H 直接断言最终 `_batch/summary.json`）与 `tests/run_media_unit.py`（220 条，需本机 ffmpeg：现场生成带 `EXT-X-DISCONTINUITY` 的 TS / fMP4 清单经真实 `fetch_audio` 解码核对时间轴，缺失 / 损坏分片走到 QC 与任务状态，SRT/VTT 由 ffprobe / ffmpeg 解析）。十四套离线 **2446** + 媒体 220 = **2666** 断言；`to_subtitle.py` 与 `media_stream.py` 本身未改（实测已满足）。CI 加入新套件（媒体套件无 ffmpeg 时自跳过）。 |
| **v1.4** | **2026-11-30** | **时间轴正确性与任务状态**：在线 HLS 窗口不再把存活分片首尾拼接（会把缺失点之后的音频整体前移，ASR 时间戳随之系统性偏早），改为按 playlist 连续性分组成 runs、每个 run 单独解码后按原位置放回，缺失区间在原位补静音；`fetch_audio` 保持 `covered_start=start` / `covered_end=end`（WAV 与请求区间精确对齐）并返回 `timeline` 块（`placement` / `reliable` / `incomplete` / `missing_intervals` / `audio_intervals` / `audio_seconds` / `discontinuity_crossed` / `issues`）与 `missing_fragments`；`fetch_frame` 在覆盖目标时间点的分片缺失时直接拒绝，不取相邻分片冒充。`EXT-X-DISCONTINUITY` 与 `EXT-X-MAP` 变化都切分 run。新增 `scripts/task_status.py` 统一四态完成度（completed / partial / needs_review / failed，严重度只升不降），6 个生产脚本 + 批量摘要写 `task_status` / `task_reasons`，写出 MD 或退出 0 不再等于成功。新增 `scripts/to_subtitle.py` 从产物 JSON 导出 SRT/VTT（不重跑 ASR、不改源 JSON）。`qc_check.py` 新增 `AUDIO WINDOW INCOMPLETE` / `TIMELINE UNRELIABLE` 两个 RED。`video_digest.py` 摘要按相似度去重、按时间分桶覆盖全片、逐句带原始时间与来源标签、综合摘要标 `duplicate_of`。十三套离线测试 **2291** 断言（v1.3 为 1928，+363）。 |
| v0.1 | 2026-11-05 | 把《转写经验（通用版）》拆成三级加载的 Skill：精简 `SKILL.md` + 10 个 `references/` + 完整原文归档 `docs/`；附 `check_env.py`、`qc_check.py`。建私有仓库。 |
| v0.2 | 2026-11-05 | 依据首轮审核补 `transcribe.py`（真跑转写、GPU→CPU 回退）、重写 `qc_check.py`（无时间戳识别、退出码）、`LICENSE`、`tests/run_smoke.py`；同步过时表述；仓库转公开。 |
| **v0.3** | **2026-11-06** | 依据第二轮审核完成**阶段 A + 阶段 B**（见下）。质检脚本加入输入校验与 ERROR/REVIEW 分级；测试从 5 类扩到 26 类；补齐能力归属、已验证环境矩阵、决策入口与 Quick Start；新增本文件。 |
| **v0.4** | **2026-11-06** | 依据第三轮审核做运行时健壮性：非有限数值校验、DLL 句柄存活、无效时间戳不参与统计、严格 JSON 输出、回退收窄、耗时口径。测试扩到 33 类 / 863 条断言，另加 35 条断言的回退单测。 |
| v0.4.1 | 2026-11-06 | 许可证打包修正：`LICENSE` 去掉正文后的附加段落（GitHub 因此识别为 `NOASSERTION`），恢复为纯 MIT 正文；授权范围、第三方归属与「不含模型权重/音频」声明移入新建的 `NOTICE.md`。无代码改动。 |
| **v0.4.2** | **2026-11-06** | 依据第四轮审核区分「能解析」与「时间轴有效」：负起点 / `end < start` / 乱序一律使三个时间指标置 `null`、`has_timestamps=false`，`note` 新增 `INVALID TIMELINE`。测试 33 类 / 881 断言（+18）。 |
| **v0.5** | **2026-11-06** | C2 落地：新增 `scripts/batch_transcribe.py`（串行、跳过已完成、失败隔离、每文件独立 JSON）+ `tests/run_batch_unit.py`（61 断言）。同时把 B4「不写批处理脚本」的决定显式改口，理由见下。 |
| **v0.5.1** | **2026-11-06** | 依据第七轮审核修产物一致性：JSON 与 MD 视为**一组**交付物（跳过判据要求两份都完整、`--force` 两份一起进 `.prev`、写入端先改名 MD 后改名 JSON 保证「有 JSON ⇒ 有 MD」）；文档撤回 `--pattern "*.m4a"` 的错误示例并明确只支持 PCM WAV，批量开跑前对非 `.wav` 告警；补端到端批处理集成测试（假 `transcribe.py` 驱动 `main()`）。批处理 61 → 102 断言，transcribe 单测 35 → 43。 |
| **v0.5.2** | **2026-11-06** | 文档重写：`README.md` 改为中英双语并新增 `README_EN.md`，按标准 README 结构重排（首屏语言切换、目录、Mermaid 流程图、许可证收尾），第三方归属扩为「主链路 / 补充对照 / 仅提及 / 通用工具」四组并留在正文。环境快照从 README 移入 `references/06-environment.md` §7.1.1；能力归属表改名「自动化到哪一步」保留。无代码改动，三套测试仍 883 / 43 / 102。 |
| **v0.5.3** | **2026-11-06** | 参考项目评估：拉取并实测 `native-subtitle-quote-image`（v2.11.0，MIT），产出 `docs/参考项目评估_native-subtitle-quote-image.md`。结论：其字幕区域检测算子可零依赖移植为**字幕带自动定位**（6/6 命中、14 ms/帧、双行可合并、无字幕拒答），但「取最大簇」规则在灰底整帧上会选中画面顶部亮区，必须先验重写；`changed_ratio` 的整帧口径实测只有 1% 余量，去重必须换字幕带口径（8 倍差异）。无代码改动，三套测试仍 883 / 43 / 102。 |
| **v0.4.3** | **2026-11-06** | 依据第五轮审核修 Windows 可移植性：测试 harness 强制子进程 UTF-8（普通 zh-CN 控制台原本 2 failures）；`--json` 重定向到文件时强制 UTF-8（原本是 GBK，非合法 JSON）；ROADMAP 自检命令改用 `compileall`；移除只影响解码、不产出 `words` 的 `--word-timestamps`；性能表补样本量与时长。测试 33 类 / 883 断言。 |
| **v0.6** | **2026-11-06** | **C5 第一步落地**：新增 `scripts/extract_subs.py`，把内嵌**文本**字幕轨（或同目录 `.srt/.ass/.ssa/.vtt`）抽成与 `transcribe.py` 同 schema 的 JSON + MD，零推理、秒级、`engine=subtitle-track`。图形轨（PGS/VobSub/DVB）显式拒绝并指向 OCR；时间轴原样保留，重叠只在 `stats.overlaps` 报数。`qc_check.py` 增加**来源感知**：字幕稿跳过字/段密度两条警告，重叠/长间隙/片尾话术照旧。新增 `tests/run_subs_unit.py`（79 断言），smoke 883 → 998。 |
| **v0.7** | **2026-11-06** | **C5 第二步 + 听看互校**：新增 `scripts/ocr_subs.py`（PP-OCR 逐帧读下半幅，字幕带由 OCR 框反推）与 `scripts/merge_sources.py`（两路对齐，只列分歧）。**黄字问题换机制解决**：不再判断颜色，OCR 直接读得出黄字。`qc_check.py` 的来源感知扩到 `engine=ocr`。新增 `tests/run_ocr_unit.py`（51 断言）、`tests/run_merge_unit.py`（58 断言），smoke 998 → 1026。八条真实素材实跑：7 条读出、1 条合理拒答。 |
| **v0.8** | **2026-11-06** | **按行读数**：`ocr_subs.py` 从「一帧拼一根字符串」改为先分物理行（`lines_of`），再按 `--language` 只留主语言（`pick_lines`，双语字幕不再中英混排），再按停留时长剔除带内固定文案（`furniture_texts`）。`--language` 从「只记录」变成「决定保留哪一行」。`tests/run_ocr_unit.py` 51 → 73 断言。25 条真实素材（48.8 分钟）：24 读出、1 条合理拒答；合计 31623 字 → 18835 字（-40%）。 |
| **v0.9** | **2026-11-06** | **听的能力回归（无代码改动）**：同一批 25 条素材跑 `transcribe.py`，25/25 出稿、0 失败，合计 19543 字 / 2924 秒（6.68 字/秒），转写耗时 3 分 54 秒（约 20× 实时）。确认两个稳定短板：**英文专名系统性听错**（`RAG`→`RIG`/`REG` 32 次，`DeepSeek`/`LangChain`/`Claude` 0 次写对，而 OCR 分别对 6/6/4 次）与**快语速中英混读整段丢**（1 条 17.66 秒空白，关 VAD 仍读不出）。`qc_check.py` 在 25 条里抓到 3 条 RED：2 条尾部幻觉（超时 29.4 s / 16.0 s）、1 条长间隙。四组互校中位数 0.90 / 0.90 / 0.71 / 0.64。 |
| **v1.0** | **2026-11-06** | **可用性整改（把「能跑」变成「别人也能装上跑」）**：新增 `requirements.txt` / `requirements-ocr.txt` 锁版本（OCR 侧原来完全没锁，rapidocr 2.x 会破坏返回结构）；README 补模型下载命令（`hf download mobiuslabsgmbh/faster-whisper-large-v3-turbo`，官方登记的 CT2 turbo 仓库）；`batch_transcribe.py` 支持视频——非 WAV 先用 ffmpeg 解到 `_batch/audio/` 并缓存，缺 ffmpeg 在开跑前退出 2；`check_env.py` 缺依赖 / 缺 ffmpeg / 模型不全时退出码改 1，可当门禁；`extract_subs.py` 四处「等 v0.7」的过时提示改为直接指向 `ocr_subs.py`；新增 `.github/workflows/tests.yml`（Windows runner，六套离线）；`facts.md` 数字全部刷新并入仓库。batch 测试 102 → 114，合计 1026+43+79+114+73+58 = **1393**。 |
| **v1.1** | **2026-11-06** | **长片实测（把「>30 分钟未验证」变成有数据）**：D 盘 8 条素材共 776 分钟，抽帧确认后选 2 条全长听写（44.2 / 158.5 分钟）+ 4 条 10 分钟片段读字幕。三个真缺陷并修好：① 纯字幕画面被 60 分位字号切分砍掉大半框，导致有双语字幕的电影被判"无字幕带"——加严格路径失败后的原样重试；② 窄裁剪把中英两行并成一个框读成乱码——数 y 层识别双行，改用整块下半幅检测 + 接受范围覆盖两行；③ 长片配乐段解码器整段复读（8 段 / 1066 字），旧质检只泛泛报密度低——新增 REPEAT LOOP。另把"英文原声 + 中文字幕"的互校从"可能不是同一个文件"改成明说语言不同。测试 1104+43+79+114+80+65 = **1485**。 |
| **v1.2** | **2026-11-06** | **按第二轮代码审查整改（5 条意见全部核实成立，1 条只采纳一半）**：① 固定文案过滤从"全局文字集合"改为 `(槽位, 帧)` 删除掩码，不再误删后面出现的同句台词；② `merge_sources.load()` 拒绝无效时间轴，不再 `max(e,s)` 夹值 + 静默排序；③ `--max-frames` 降频到 ≤0.5 fps 时明确标记低覆盖率（参数 / MD / 控制台）并给出分段做法，**不**做成自动分段；④ 音频解码改为临时文件 + `wave` 完整性校验 + 原子替换，残缺缓存触发重解码；⑤ `stage_aside()` 备份失败回滚并让任务失败，不再静默吞异常。六套测试 1104+43+79+145+106+74 = **1551**。 |
| **v1.3** | **2026-11-30** | **融合在线视频（承接 video-digest）**：新增 `adapters/` 12 个文件——统一 `MediaInfo` 26 键契约、纯 Python AES-128、自研 HLS 解析（master/媒体清单、EXT-X-MEDIA 音频轨、EXT-X-MAP、BYTERANGE、DISCONTINUITY、分片缺失容忍）、平台目录与失败分类、本地/直链/yt-dlp/央视频（pure Python 重写 ysp.js 签名）/央视网适配器；新增 5 个 CLI：`probe_media.py`（只解析不下载）、`media_stream.py`（按窗口取音频/帧）、`frame_grab.py`（四种抽帧 + 去重 + 索引）、`online_transcribe.py`（复用 transcribe 的模型与回退，模型只建一次，时间戳绝对化）、`video_digest.py`（文字稿/字幕优先 + 抽帧 + 摘要 + QC 编排）。`qc_check.py` 增加 `window` 口径（短窗口不再误报密度/尾部）。新增 4 套离线测试 377 断言，十套合计 **1928**。平台实测分级：央视频 / B 站 / 微博 / 央视网 / YouTube 已验证；抖音 / 西瓜 / 优酷 / Vimeo 需 Cookie；腾讯部分支持；小红书 / 爱奇艺当前失败；快手 / 视频号手动导入。新增 `references/11-platforms.md`、`12-online-video.md`、`13-official-text.md` 与 `docs/融合架构.md`；SKILL/README（中英）/facts 同步。**未迁移** video-digest 的 `cleanup.sh`（pip uninstall / 清缓存）与硬编码 Android 路径；不保留两套 ASR、不下载整片、不绕 DRM。 |

### v1.6 PR 合并与社区实测整改：frontmatter 坑、繁简/标点、CPU 默认档、真探针、cleanup（2026-11-30）

**起点**：v1.5 推送后出现两件事。一是截图显示 SKILL.md 根本加载不了：`Error in user YAML: mapping values are not allowed in this context at line 2 column 597`——`description:` 是无引号 plain scalar，里面恰好有 `video links: resolving`，`": "` 让 YAML 把后半截当成嵌套映射，整个 Skill 静默消失，而不是报错给用户。二是 PR #2（`docs/实测报告_20261130_新闻周刊.md`）在 ARM 手机 proot 纯 CPU 上跑 small 模型，列了一串真问题：0 标点且混繁体、摘要退化成一段、`extract_subs.py --input <短链>` 报 `Invalid data`、`check_env.py` 对假 ffprobe 假阳性、没有 cleanup、文档默认 Win+CUDA、`rtf_x` 命名易看反。

**frontmatter（PR #1 + 本地）**：加双引号修复，同时把 description 压到 1016 字（上限 1024）。新增 `tests/run_skillmeta_unit.py`（21 条）：无引号值不得含 `": "` / `" #`、引号需闭合、键白名单含 `agent_created`、≤ 1024、装了 PyYAML 则再解析一次并捕获异常为 FAIL；对 `8e3a5a1:SKILL.md` 跑会报 3 个 FAIL 含原文错误。官方 `skill-creator-for-work/scripts/quick_validate.py` 另报 `agent_created` 为不允许的键——那是平台自身写入的 frontmatter，未删，只记录。

**P0 文本后处理（`scripts/text_norm.py`）**：繁→简用**手写逐字表**（616 条 `繁=简`，只收常用字；`乾/著` 只按整词处理），不是 OpenCC/zhconv——不引入依赖。踩坑：第一版用紧凑串写表导致多对顺序写反（`构構/数數/话話`），改为显式 token 并在 import 时断言「简化字不得再作为繁体键」。规则标点只在原文 `punct_per_100 < 1.0` 时自动触发（`--punct auto`），`rule` 强制、`off` 关闭；只加句末 `。/？`（疑问尾词判断）与常见连词前的 `，`，避开 `最后/结果/还是` 这类歧义词与单字；非 `zh` 不处理。`transcribe.py` / `online_transcribe.py` / `video_digest.py` 三处接入，报告写进 `text_norm`（`simplified_chars / punct / commas_added / raw_punct_per_100 / applied / rule_punctuated`），MD 头部用 `tn.note()` 一行说明，且区分「模型输出无标点」与「`--punct rule` 强制但文本未改」。

**P0 cleanup（`scripts/cleanup.py`）**：默认 dry-run 只列，`--yes` 才删。只碰四类：`%TEMP%/asr_window_*|asr_input_*|asr_envprobe_*|asr_infer_*`、`--dirs` 一层内的 `*.part/*.tmp/*.lock`（`--wav` 连 WAV）、`--pycache`、显式 `--model-dir`（须含 `model.bin`+`config.json`）。拒绝：盘符根 / 家目录 / 仓库 / 临时根 / 符号链接 / 非模型目录；有拒绝项退出 2。**不 pip uninstall、不碰 pip/HF 缓存**——遵守硬约束「破坏性操作默认不做」。

**P1 输入与默认档**：`extract_subs.py --input` 拆出 `^https?://`，`resolve_link()` 走 `media_stream.probe` + `registry.merge_opts`，按 `_route` 的视频口径取 HLS master 或 ytdlp `direct_video/direct_audio`（UA + 适配器放行的安全头，不含 Cookie），登记到 `INPUT_HEADERS / INPUT_ALIASES / LINK_INFO`，`probe()` / `extract_track()` 在 `-i` 前插 `-headers`；`process_one` 放行已登记 URL；`key_of` 用原链接 basename；新增 `--cookies/--cookies-from-browser`。只有整段 yt-dlp 下载一条路的链接返回明确错误（`no seekable stream … download it first`），不再把网页喂给 ffmpeg。`transcribe.py --wav` 新增 `prepare_input()`：WAV 直读；其它本地文件 `ms.decode_file` 到 `asr_input_*` 临时目录（finally 删除，`--keep-audio` 保留）；URL 经 `ms.probe` + `fetch_audio` 整段取流（> `MAX_WINDOW_SECONDS` 1800 s 退出 2 提示改用 online_transcribe），`input` 块记录 kind/url/platform/title/method/source_duration/warnings/timeline，`timeline_verdict()` 把 unreliable→needs_review、incomplete→partial 并入 `task_status`。`resolve_beam_size()`：显式值 → `explicit`；否则 cpu 1 / cuda 5；GPU 失败回退 CPU 时同样换到 cpu-default。真实验证：同一 20 s 音频 cuda/float16 beam 5 → 11.05×，cpu/int8 beam 1 → 3.41×；临时目录残留 0；B 站一条免 Cookie 链接经 `extract_subs.py --list` 能打开流（无字幕轨 → 退出 3，`Invalid data` 消失）。

**P2 真探针（`scripts/check_env.py`）**：`ffmpeg_probe()` 用 ffmpeg 渲染 0.3 s 正弦波再让 ffprobe 读回时长，失败即 `[FAIL]`（版本字符串能过、假二进制过不了）；`--infer-model` 加载模型真推理 1 s，CUDA 下先 `prepare_cuda_dlls()`——**第一次跑就抓到 check_env 自己缺这一步**（`cublas64_12.dll is not found`），补上后 cuda 3.4 s / cpu 8.4 s 通过。无 NVIDIA 时跳过 nvidia-smi / DLL / compute_types，`cuda_compute_types=null`，只提示 CPU-only；磁盘根按平台枚举（Windows 全部存在的盘符；Linux `/`、`/home`、`/data`、`/sdcard`、`/storage/emulated`）。`problems()` 新增探针失败与推理失败两条。

**P3 术语表**：`load_vocab()` 按行解析、`#` 开头整行跳过（第一版按空白切分把 `# comment` 里的 `comment` 当成了术语，单测抓到）、≤ 200 条 / 1000 字；`build_prompt()` 以「专有名词：…。」追加进 `DEFAULT_PROMPT`，`--no-prompt` 时只剩术语表；`params.vocab = {file, terms}`。

**测试账本**：十六套离线 **2581**（v1.5 为 2446，+21 skillmeta、+114 v16），加 `run_media_unit.py` 220 共 **2801**；CI 加入 `run_skillmeta_unit.py` 与 `run_v16_unit.py`。`run_v16_unit.py` 的平台链接用 mock `media_stream.probe` 验证「流 URL + 安全请求头 + 别名」装配，真平台链接只在本地预发布手动跑，不写成已验证。

**文档**：README 中英（新 CLI 参数、`input`/`text_norm` 字段、CPU 默认档、繁简/标点、cleanup、`rtf_x` 含义澄清、已验证平台表加「社区实测一次」行）、SKILL.md（能力表、流程步 1/3、硬约束、可执行脚本、决策路由、tests 行）、`references/03-parameters.md`（beam 与 `--vocab` 口径）、`05-vocabulary.md`（`--vocab` 定位）、`06-environment.md` 新增 §7.4 纯 CPU / 非 Windows、`10-commands.md`（探针、链接、cleanup、十六套命令）、`facts.md`。

**CI 红（v1.6.1，同日）**：推送后 run `46396520202` 的 `offline-suites` 失败，`run_v16_unit.py:341` 报 `TypeError: argument of type 'NoneType' is not iterable`。根因不在逻辑：`subprocess.run(..., capture_output=True, text=True)` 没写 `encoding`，harness **父进程**按宿主 locale 解码子进程的 UTF-8 中文；本机因父进程也在 `PYTHONUTF8=1` 下（`locale.getencoding()` 返回 `utf-8`）侥幸通过，GitHub `windows-latest` 是 **cp1252**，`_readerthread` 解码失败、异常被吞、`stdout` 变成 `None`。修复：`run_py()` 与两处 `--help` 调用显式 `encoding="utf-8", errors="replace"`，消费处用 `r.stdout or ""`；`main()` 把 stdout/stderr 重配成 UTF-8，避免中文 FAIL 标签在 cp1252 控制台二次翻车。验证：清空 `PYTHONUTF8` / `PYTHONIOENCODING` 后本机 cp936 **复现原错误**，修复后十六套 + media 全绿（2581 + 220）；再用 `locale.getencoding = lambda: "cp1252"` 强制模拟 runner，`run_v16_unit.py` 114 断言通过。README 中英「假绿陷阱」补一条硬规则：`capture_output` + `text=True` 必须显式 `encoding`，不许依赖宿主 locale。

**没做的（只记录）**：仓库体量与依赖锁死未改（不加可选依赖分组、不拆包）；`quick_validate.py` 的 `agent_created` 提示未采纳；真实在线平台 discontinuity 仍未取样；ARM proot 环境本身未复测（所有 CPU 数字来自本机 RTX 4060 机器的 `--device cpu`）；`extract_subs` 对平台链接不做 yt-dlp 字幕文件下载（多数平台字幕是独立文件，当前只能从流里找轨）。


**起点**：v1.4 让单文件产物有了四态 `task_status`，但 `batch_transcribe.py` 仍只看子进程退出码与 JSON/MD 是否齐全——一个转写出空文本（`needs_review`）的文件在批处理里仍是 `ok`，整个批次会被标成 `completed`。单文件状态和批次状态对不上，这是 v1.4 口径上的漏洞，列为 P1。

**P1 批次继承单文件状态（`scripts/batch_transcribe.py`）**：`read_metrics()` 增读 `task_status` / `task_reasons` / `task_status_origin`，每个结果记录保留这三个键；新增 `infer_task_status()` 处理没有 `task_status` 的历史 JSON（`error` / QC ERROR → failed；空分段 / `timestamps=false` / QC REVIEW / `timeline.reliable=false` → needs_review；`timeline.incomplete` / 有 `missing_intervals` → partial；分段非空且无负面信号 → completed；一律标 `origin=inferred`；未知取值 → needs_review）。`judge_task(counts, finished, file_states)` 的优先级：无输入 / 全部 failed 或 timeout → failed；有 needs_review → needs_review；有失败但有可用结果 / 有 partial / 中断 → partial；否则 completed。`task_reasons` 逐文件保留（`<key>: task=<status> (<reasons>)`）。`is_done()` 不再把声明 `failed` 的产物视为已完成。退出码保持 v1.4 口径（有 failed / timeout → 1），控制台末尾打印 `task status:` 行。证据在 `tests/run_batch_status_unit.py`：场景 A 全绿 → completed；B 单文件 needs_review、exit 0、JSON+MD 齐全 → 不是 completed；C 1 failed → partial；D 1 needs_review → needs_review 且带原因；E 全失败 → failed；F 中断 → 不是 completed；G 历史 JSON → 推断值 + `inferred`，不抛异常；H 只有 JSON / 坏 JSON → failed。全部以最终 `_batch/summary.json` 为断言对象。

**P1 HLS discontinuity 真实媒体验证（`tests/run_media_unit.py`，`media_stream.py` 未改）**：用 ffmpeg 生成每 2 s 换一个频率的音频块，两套编码（A：AAC 48 kHz 单声道；B：AAC 44.1 kHz 立体声，独立运行故 PTS 从 0 重置）分别切成 TS 与 fMP4 分片，手工拼播放列表并插入 `#EXT-X-DISCONTINUITY`（fMP4 同时换 `EXT-X-MAP`），本机回环 HTTP 服务后走真实 `fetch_audio` → Goertzel 逐秒测频。实测：断点处音频块边界与播放列表位置偏差 ≤ 20 ms（8.0 s 处测得 7.98），其余为 0；TS 中 B 的首个分片媒体 `start_time` 为 1.400 s、fMP4 为 0.000 s，而播放列表位置为 8.000 s，证明 PTS 确实重置且现有按游程解码 + 原位放回的策略成立。缺失 B 首分片 → `partial`、`reliable` 保持 true、QC 只报 `AUDIO WINDOW INCOMPLETE`（8.0–10.0 s）；再损坏一个 A 分片 → 两条 RED、`needs_review`，缺失区间位置正确。**边界**：ASR 一步是假模型，不是在线平台验证；真实平台上的 discontinuity 清单尚未专门取样。同轮发现并修正 `online_transcribe.run_windows` 对绝对区间重复加窗口偏移的问题（见版本表）。

**P2 字幕导出实测（`to_subtitle.py` 未改）**：真实在线 / 本地转写 JSON 导出 SRT / VTT，ffprobe 解析出 2 包、pts 20.82 / 26.79 与时长 5.97 / 13.19 与 JSON 完全一致，SRT 为 `HH:MM:SS,mmm`、VTT 有 `WEBVTT` 头；ffmpeg 往返转换通过（ffmpeg 自带的 VTT 编码器不转义 `-->`，本仓库实现更严格）。边界用例（毫秒进位、负数、`e <= s`、空文本、`&` `<` `>` 转义、不覆盖、源 JSON sha256 不变）由 `run_subtitle_unit.py` 69 条覆盖。

**测试账本**：十四套离线 **2446**（v1.4 为 2291，+155），加 `run_media_unit.py` 220 共 **2666**；CI 加入 `run_batch_status_unit.py`，`run_media_unit.py` 在无 ffmpeg 的 runner 上打印 SKIPPED。真实回归：B 站免 Cookie 窗口转写（2 段 / 38 字，QC OK，completed）、本地 cuda 转写、真实批处理 CLI（1 语音 + 1 静音 → `done: 2 ok` 但 `task status: needs_review`）均通过；cp936 控制台 `--help`、中文 / 空格路径通过。

**没做的**：批处理退出码语义未改（保持 CI 兼容）；中断后 `counts.total` 只含已处理文件（原有行为）；损坏分片导致的解出时长不符仍走 `reliable=false` → `needs_review` 的保守策略，未加逐分片检测；真实在线平台 discontinuity 清单未取样。

### v1.4 时间轴正确性、统一任务状态与字幕导出（2026-11-30）

**起点**：v1.3 的在线链路已经能按窗口取音频，但“窗口内有分片下载失败”只被记成 warning：旧实现把**存活分片首尾拼接**再解码，缺失点之后的音频因此整体前移，ASR 时间戳系统性偏早。产物看起来正常，时间轴却是错的——这比明确报错更危险，所以列为 P0。

**P0 修复（`scripts/media_stream.py` + `scripts/online_transcribe.py`）**：成功分片现在按 playlist 连续性分组成 **runs**（连续游程），每个 run 单独解码后按原位置放回目标时间轴；缺失区间在原位补**静音**，不再移动后文音频。`fetch_audio` 保持 `covered_start=start` / `covered_end=end`（WAV 与请求 `[start, end)` 精确对齐），返回 `timeline` 块：`placement` / `reliable` / `incomplete` / `requested` / `missing_intervals` / `audio_intervals` / `audio_seconds` / `missing_segments` / `discontinuity_crossed` / `issues`，另有 `missing_fragments`（前 100 条缺失分片，含截断标志）。`EXT-X-DISCONTINUITY` 与 `EXT-X-MAP` 变化都切分 run，跨断点不拼接。`fetch_frame` 在覆盖请求时间点的分片缺失时抛 `StreamError`，**不取相邻分片画面冒充**。证据在 `tests/run_stream_unit.py`：假解码器断言「失败的中段分片变成静音、后文音频不前移」（`test_hls_timeline_missing`）、「断点 / 初始化段变化切分 run」（`test_hls_timeline_discontinuity_and_map`）、「解码失败或时长不匹配标 `reliable=false`」（`test_hls_decode_isolation`）。

**QC 两个新 RED**：`AUDIO WINDOW INCOMPLETE`（窗口缺音频，报缺失秒数与区间）与 `TIMELINE UNRELIABLE`（`timeline.reliable=false`，该文件时间戳不可信）。只在 JSON 带 `timeline` 块时出现，旧产物判定不变。

**统一任务状态（`scripts/task_status.py`）**：四态 `completed` / `partial` / `needs_review` / `failed`，`SEVERITY` 只升不降、原因去重；`transcribe.py` / `extract_subs.py` / `ocr_subs.py` / `online_transcribe.py` / `merge_sources.py` / `video_digest.py` 写 `task_status` + `task_reasons`，`batch_transcribe.py` 写 `_batch/summary.json` 顶部。**写出 MD / 退出码 0 ≠ completed**：completed 只表示“有产物且无已知缺失”；窗口缺失是 partial，时间轴不可靠或 QC REVIEW 是 needs_review，没有可用产物才是 failed。旧 `status` / `qc.status` 键与词表保留不动。

**字幕导出（`scripts/to_subtitle.py`）**：把任一产物 JSON 的段级时间轴直接导出为 SRT/VTT——不重跑 ASR、不改源 JSON；默认写 JSON 同目录，`--format srt|vtt|both`，默认不覆盖已存在的 `.srt` / `.vtt`（可能是视频自带字幕），`--force` 才覆盖；毫秒用 `int(round(s*1000))`，小时不封顶，不可表示的 cue（非法 / 负值 / 非有限 / `end<=start` / 乱序 / 空文本）跳过并计数，不静默改写。退出码 0 干净 / 1 至少写出一个文件但有 cue 被跳过或某个输入失败 / 2 什么都没写。这条补上了 v1.3 已知缺口里的「字幕导出 SRT/VTT 未做」。

**摘要修正（`scripts/video_digest.py`）**：选句前先按归一化文本 + `difflib` 相似度 ≥ 0.90 去重，重复广告句不再占满摘要；有时间轴时按时间分桶选句，长视频覆盖全片而不是只取开头；被选句带原始 `s/e`（只有段文本与正文逐字可拼接时才给时间，否则 `null`）；每个摘要块记录 `source` / `picked` / `coverage`，综合摘要记 `sources`，与语音摘要完全相同则标 `duplicate_of`、MD 不重复渲染；超预算的单句截断并标 `…`。

**测试与平台账本**：十三套离线测试 **2291** 断言（v1.3 为 1928，+363）：新增 `run_online_unit.py` 53、`run_status_unit.py` 46、`run_subtitle_unit.py` 69，`run_stream_unit.py` 78 → 174、`run_digest_unit.py` 110 → 130，其余不变；CI 同步为十三套。平台真实回归记录继续维护在 `references/11-platforms.md`，不在本文件重复。

**保留不动**：v1.3 的 JSON schema、平台解析、`fetch_audio` / `fetch_frame` 函数签名与 `covered_start` / `covered_end` 语义；旧产物的 `status` / `qc.status` 判定；本地转写 / 字幕 / OCR / 互校 / 批处理链路。

### v1.3 融合 video-digest：在线视频进入同一条流水线（2026-11-30）

**起点**：另一个同作者项目 `video-digest`（MIT）已经能"给一条央视频链接，产出官方稿+抽帧+转写"。它的问题也明确：Node 脚本、`cleanup.sh` 会 `pip uninstall` 用户依赖、路径写死 Android、自带第二套 faster-whisper 调用。这一版把它**重构进主项目**，而不是把两个目录拼在一起。

**架构**：八层抽象（输入来源 / 平台解析 / 媒体处理 / ASR / 字幕·OCR / 内容整合 / QC / 统一输出），详见 `docs/融合架构.md`。新增代码全部标准库优先：AES-128 自带实现（`adapters/crypto.py`，过 NIST SP800-38A 向量），不引入 cryptography 硬依赖；yt-dlp 作为**可选**适配器底座，没装时本地能力不受影响。

**平台结论（只写真跑过的，2026-11-30，yt-dlp 2026.07.23.234303）**：

| 平台 | 状态 | 证据 |
|---|---|---|
| 央视频 | ✅ 已验证 | `yspapp.cn/6Ifc`《新闻周刊》20261128，2511.12 s，1080p HLS 243 分片；窗口音频与抽帧真跑成功 |
| B 站 | ✅ 已验证 | `BV1Xf1xzoEiG`，109.9 s，15 格式，无字幕轨（画面有硬字幕），免 Cookie |
| 微博 | ✅ 已验证 | 918 s，4 格式，免 Cookie |
| 央视网 | ✅ 已验证 | `tv.cctv.com` 节目 5572.8 s，仅 460p HLS，无字幕；与央视频是两个平台 |
| YouTube | ✅ 已验证 | 213 s，49 格式，多语言字幕；本机经系统代理 |
| 腾讯视频 | ⚠️ 部分 | 能拿 720p 直链，但标题占位、时长 null |
| 抖音 / 西瓜 / 优酷 / Vimeo | ⚠️ 需 Cookie | yt-dlp 明确报需要登录态；不伪造成功 |
| 小红书 / 爱奇艺 | ❌ 失败 | `No video formats found!` / `Can't find any video` |
| 快手 / 微信视频号 | ❌ 手动导入 | 无 extractor / 无公开播放地址，给录屏或本地导入提示 |

**保留不动**：原有 7 个脚本接口、JSON schema、原子写入、GPU→CPU 回退、六套既有测试（1551 断言）逐条通过。

**删除/未迁移**：`ysp.js`（Node/ESM）→ 纯 Python 适配器；`stream_asr.py`（第二套 WhisperModel）→ 复用 `transcribe.py`；`frames.py` → 通用取流 + 抽帧；`cleanup.sh` 的全局卸载/清缓存与硬编码 `/sdcard`、`/root/workspace` 路径 → 不迁移，改为任务目录内临时文件；`package.json {"type":"commonjs"}` 补丁随 Node 代码消失。

**测试**：新增 `run_adapters_unit.py` 126、`run_stream_unit.py` 78、`run_frames_unit.py` 63、`run_digest_unit.py` 110，合计 1928；CI 从六套扩到十套，全部 mock 网络与 ffmpeg。真实链路另做：央视频窗口 ASR（60–80 s，GPU cuda/float16，1.26 s / 98 字）、B 站窗口 ASR、YouTube 平台字幕跳过 ASR、`video_digest` 三种模式与本地文件实跑。

**已知缺口**：网页官方文字稿不自动抓取（需人工/Agent 核对后作文件输入）；DASH 不自研；字幕导出 SRT/VTT 未做（JSON 已有段级时间轴；v1.4 已由 `scripts/to_subtitle.py` 补齐）；腾讯等部分平台元数据不全。



### v1.2 第二轮审查：五条意见的核实与取舍

用户重新审查代码后给出 2 条 P1、3 条 P2。逐条读代码核实，**五条都成立**；其中 P2「长视频采样密度」只采纳"明确标记"，不采纳"自动分段"。

**P1-1 固定文案误删（采纳）**。原实现 `drop` 是 `norm_key(text)` 的集合，主循环对全片每一帧套 `if norm_key(g["text"]) not in drop`。审查者描述的场景成立，且用改动前后两版代码在同一组帧上复现：固定文案停 12 帧、空 20 帧、后面又出现 2 帧同样文字时，旧版 `drop={'亮点1项目来自真正的业务场景'}`，第 32 帧的正常字幕被删；新版 `pairs` 只覆盖前 12 帧，第 32 帧保留。修法：`furniture_texts` 返回 `(槽位, 帧)` 掩码，抽出纯函数 `prune_furniture(lines, frame_idx, pairs)` 便于无 ffmpeg 单测；`report` 新增 `runs` / `occurrences`，MD 头部说明"剔除的是这几段停留"。

**代价如实记录**：A/B 用改动前后脚本重跑 4 条真实素材，`new1/01`、`new1/03`、`new2/13` **逐字一致**；`new2/14` 由 1031 字变 1100 字，多出的 69 字是 `亮点6/7` 要点条。dump 逐帧数据查明：`亮点1–5` 在槽位 46 的长 run（9–11 帧）被正确删除，`亮点6/7` 因 OCR 框漂移落到**相邻槽位 45**、各只出现 1 帧，够不上 5 秒下限。旧规则靠"按文字全局删"碰巧盖住了它们——这正是被判为 bug 的过宽行为。纯像素法无法把这种碎片和真台词分开，**不为了消除这 69 字把过宽规则加回来**：多留可见文字好过静默删掉真台词。已写进 README 能力边界。

**P1-2 互校时间轴过松（采纳，但限定拒绝范围）**。`load()` 确实做了 `max(e, s)` 和 `sort()`，与 `qc_check.validate()` 写明的"能解析 ≠ 时间轴有效"原则冲突。新增 `validate_timeline()`：拒绝非有限值、字符串/bool、负起点、`end < start`、乱序，报错里给出 `qc_check.py` 命令；**允许轻微重叠**（质检里是 review 不是 error，字幕轨本来就会重叠），不做过度拒绝。扫描 63 份既有 ASR/OCR 产物，0 份被误拒。

**P2-1 采样密度（采纳标记，不采纳自动分段）**。审查者的表格正确：158 分钟降到 0.095 fps，约 10.5 秒一帧，字幕 2–3 秒一换。抽 `sampling_plan()` 纯函数，`fps <= 0.5` 时把 `low_coverage` 写进 `params`（含 `sampling_interval_s`）、MD 头部醒目提示、控制台 `[LOW COVERAGE]` 与总结警告；README 中英新增「长视频与采样上限」小节，列出各时长实测采样率与切片命令，并说明每段时间轴从 0 开始、拼接要加偏移。**不做自动分段**：那会改变一进一出的语义，还要处理去重与时间轴拼接，是功能扩展不是修正。真跑 `--max-frames 100` 的 10 分钟片段，三层提示与 MD 警示行均已验证。

**P2-2 缓存完整性（采纳，并发现更常见的触发路径）**。除审查者说的"ffmpeg 失败留下 >44 字节残文件"外，`TimeoutExpired` 分支更常触发：ffmpeg 被 kill 时通常已写出一个几 MB 的截断 WAV，旧代码不清理。新增 `wav_ok()`（16 kHz / 单声道 / 16 bit / seek 到最后一帧 `readframes` 校验截断）；ffmpeg 只写 `.part-<pid>.wav`，校验通过才 `os.replace`，所有失败路径在 `finally` 清理；缓存命中同样校验。真跑首次解码成功 → 重跑跳过 → 把 2.7 MB 缓存截断一半 → 下一次自动重解码并恢复成完整文件、无 `.part` 残留。真跑还抓到一个自引入的问题：临时文件名以 `.part-14500` 结尾时 ffmpeg 报 `Unable to find a suitable output format`，改为保留 `.wav` 后缀并显式 `-f wav`。

**P2-3 备份静默失败（采纳）**。后果比"破坏成对约定"更具体：JSON 移走、MD 移走失败时，重跑会用新稿覆盖旧 MD 且没有 `.prev`，旧稿静默丢失。现在任一份失败即回滚已移走的那份（回滚失败也明确列出待手工恢复的文件），`run_one` 直接判失败且不启动转写。测试注入第二次 `os.replace` 失败，验证回滚、错误上报、旧稿完好、子进程未被调用。

**回归**：六套 1551 断言全绿；中英标题镜像 54/54；4 条真实素材 A/B（3 条逐字一致、1 条如上所述）；63 份产物时间轴扫描 0 误拒；真实批处理与低覆盖率真跑均通过。

### v1.1 用长电影和纪录片再测一次（2026-11-06 傍晚）

上一轮结尾写着"长音频（>30 分钟）未实测，这是目前最大的未知"。这一轮就用 D 盘 `电影/`（5 部，95–158 分钟）和 `人间世/`（3 集，各 44.2 分钟）把它填上，顺便看电影字幕和短视频字幕是不是一回事——**不是**。

**素材与选择**：8 条共 776 分钟，全部无文字字幕轨。逐条抽 6 帧拼图确认画面：5 部电影均为烧录字幕，《纵横四海》《至暗时刻》是**中英双语**，《英雄本色》带浮动赌博广告水印，《人间世》有台标与字卡。选 2 条全长做"听"（《人间世》第 4 集 44.2 分钟、《悲情城市》158.5 分钟，后者是台语/国语/日语混杂 + 大段配乐，最刁），4 条 10 分钟片段做"看"（双语 / 浮动广告 / 英文原声 / 纪录片）。

**长音频：能跑完，但会造假正文**

| 素材 | 时长 | 耗时 | 倍率 | 段数 / 字数 | 质检 |
|---|---|---|---|---|---|
| 人间世 第4集 | 2649.86 s | 91.86 s | 28.85× | 530 / 4473 | LONG GAP 38.70 s，1 条 125.5 s 尾静音 |
| 悲情城市 | 9512.45 s | 172.82 s | 55.04× | 1103 / 8792 | LONG GAP 738.66 s + **REPEAT LOOP 8 段 / 1066 字** |

两者都 0 失败、显存未随片长增长。《悲情城市》的复读是"北京"×111（单段 222 字）、"妳就吃虧了"×37 之类；《至暗时刻》10 分钟片段开头 45 秒是"不"字循环，用 `--language en --no-vad` 单跑前 60 秒只变成"呃"字循环——**不是 VAD 的锅**。25 条短访谈里 0 次触发，所以短素材永远测不出这个边界。处理办法只有标为未知，不能回听硬补。`qc_check.py` 新增 `repeat_run()`（短单元连续重复 ≥ 20 字）、`REPEAT LOOP` RED、`repeat_segments` / `repeat_chars` 字段；只对听的一方生效，字幕/OCR 稿里的歌词叠句不误报。

**看：字幕带找对了，还可能读错行**

- **缺陷一：纯字幕画面没有字号层级**。`calibrate` 按 60 分位数"保留更大的字"（为屏幕录制界面小字设计）。《纵横四海》10 分钟片段 30 帧只有 18 个框，全在 4.1%–6.2% 高，一刀砍成 8 个、只剩 4 帧有字，支持率 0.13 < 0.25 → 明明有双语字幕却判"on-screen text exists but does not change like a subtitle"。修法：`_score_bands` 抽出打分循环，严格路径失败后**原样重试**（`FALLBACK_DISTINCT=3` 挡住台标抖动），产物 `params` 记 `cut`。严格路径通过的素材一个都不变。
- **缺陷二：窄裁剪把两行并成一个框**。同一帧 t=147.8 s 的对照：裁剪 `0.805–0.967` → 1 个高 16% 的框，读出"，摘什么鬼，晚，这黑每幅画都过于万，"；裁剪 `0.50–0.995` → 2 行，"搞什么鬼哎这里每幅画都过千万" / "I don't believe it! ..."。修法：`_mark_stacked` 数校准帧里的 y 层（间隔 > 半个行高算另一层），双行时用整块下半幅检测，**接受范围也放宽到整个 padded band**——因为校准只选中两行中的一行，`core` 会把另一行（实测恰好是中文行）排除。代价是同一 10 分钟片段 27 s → 约 4.5 分钟，只对双行生效。
- **回归证据**：`new1/01`（单行，窄裁剪）与 `new1/03`（双行，宽裁剪）改动前后**逐字一致**，59 段 / 596 字与 62 段 / 692 字都不变。

| 片段 | 旧（窄） | 新（宽） |
|---|---|---|
| 纵横四海 10 min | 59 段 / 506 字，大量错字，英文译文 0 行剔除 | 90 段 / 545 字，"这里每幅画都过千万"，剔 136 行英文 |
| 至暗时刻 10 min | 129 段 / 1151 字，"全线满败""法国淤陷" | 156 段 / 1301 字，"全线溃败""法国沦陷"，剔 342 行英文 |
| 英雄本色 10 min | 53 段 / 457 字 | 未改动路径；浮动广告**没有**混进稿子 |
| 人间世 10 min | 165 段 / 1340 字 | 未改动路径；字卡仍混入 |

**互校：两个方向都测了**

同语言（《人间世》20–30 分钟窗口，听 916 字 vs 看 1340 字）：105 对，中位 0.667 / 均值 0.579，25 一致 / 32 接近 / 29 不一致。短访谈约 0.90，纪录片掉到 0.67——**互校上限由"看"的质量决定**，字卡混入和电影背景下的形近字都会拉低它。

跨语言（《至暗时刻》，英文听写 + 中文画字幕）：98 对，0 一致、75 不一致、中位 0.000。旧提示说"两路可能不是同一段内容"，是误导；现在 `language_mismatch()` 要求两边都 ≥ 200 字母、一边 CJK < 20% 另一边 > 60%，命中就明说"不是同一种文字，各自单独用"。实测听的一方 4%、看的一方 96%。

**仍未做**：说话人分离、词级时间戳、SRT 导出、并发；纪录片字卡（`预计生存期仅剩三十天` 之类）仍会混进 OCR 稿，固定文案过滤对它们无效；双行宽裁剪的耗时已写明，没有做进一步优化。

**产物**：`WorkBuddy/2026-11-05-17-17-33/longvid/`（拼图 9 张、切片 4 条、ASR 4 份、OCR 8 份、互校 2 份、REPORT.md）。

### v0.9 听的能力回归：英文专名是硬缺口

v0.7 / v0.8 两轮都在修「看」。这一轮把同一批 25 条素材交给「听」，回答一个此前没有数据的问题：**听到底能覆盖多少、错在哪**。

| 项 | 结果 |
|---|---|
| 覆盖 | **25 / 25 出稿，0 失败**（对比：看 24 / 25，`new/02` 画面无字、拒答正确） |
| 体量 | 19543 字 / 2924 秒 = **6.68 字/秒**；逐条 5.0–7.6，无一条异常 |
| 速度 | 3 分 54 秒跑完 48.7 分钟，**约 20× 实时** |
| 质检 | **0 ERROR / 3 RED**：2 条尾部幻觉 + 1 条 17.66 秒长间隙 |
| 互校 | 中位数 0.90（口播配同步字幕）→ 0.90（流程图但 OCR 只覆盖一半）→ 0.71（大字卡）→ 0.64（花字重复污染） |

**短板一：英文专名靠猜音，且是系统性的，不是偶发。** 全 25 条词频统计：

| 词 | 听 | 看 |
|---|---|---|
| `RAG` 写对 / `RIG`+`REG` 听错 | 10 / **32** | 18 / 0 |
| `DeepSeek` 写对 / `Dipsick` 听错 | **0** / 4 | 6 / 0 |
| `LangChain` 写对 / `LongChang` 听错 | **0** / 5 | 6 / 0 |
| `Claude` 写对 / `Cloud Code` 听错 | **0** / 2 | 4 / 0 |
| `Agent` 写对 / `a整`+`急诊` 看错 | 189 / 2 | 152 / **15** |

中文稳、英文崩，与 OCR 正好互补。这解释了为什么 v0.7 定的「听为主、看为辅」要改成更明确的「**听出底稿，看只纠专名和数字**」——不能指望听写自己把缩写听对，也不能因为 OCR 中文错字多就否定它。

**短板二：快语速中英混读会整段消失，且不会自己报警。** `new2/05` 的 43–61 秒一个字没转出。排除法做了三步：音量正常（−18.2 dB，前后段 −17.2 dB）；切出这 26 秒关掉 VAD 单跑，仍只有一句话；画面上这段有完整字幕（`关键实体，语义检索只在这层用…第四层：滑动窗口`），证明有人声。**唯一能自动发现它的信号是 `qc_check.py` 的 LONG GAP** —— 这是「转完必做三查」不能省的实测依据。

**尾部幻觉仍是最高频的单点故障**：`new/02` 在最后 0.6 秒编出 `谢谢大家`（时间戳超出去 29.4 秒），`new2/17` 结尾冒出 `请不吝点赞、订阅、转发、打赏、明镜`（超出 16.0 秒）。两条都被 `tail closing phrase` + `TAIL OVERRUN` 同时命中，说明这套阈值组合是有效的，不需要调。

产物与报告：`listen-test/`（工作区，未入库）；结论已写入 `README.md`「两种能力」、`SKILL.md` 三条铁律后、`references/01-selection.md` §1.1。

### v0.8 按行读，不是按帧读（真实素材回归）

| 项 | 结果 |
|---|---|
| 触发 | 用户指定 `面试视频 new`（8 条）与 `面试视频 new2`（17 条）做基本测试，合计 48.8 分钟 |
| 素材画像 | 竖屏 576×1024 / 576×1142 / 720×1428 / 1080×2142，横屏 1024×576；**没有一条带字幕轨**（`ffprobe` 全片零 subtitle stream），只能走 OCR |
| 结果 | 24 条读出、1 条拒答（`new/02.mp4` 在 5/20/40/60/80/100/110 秒七个时刻，画面下方一个字都没有，拒答正确） |
| 总量 | 31623 字 → 18835 字（-40%）；逐条语速从最高 25.8 字/秒回到 4.3–9.3 字/秒 |
| 测试 | `run_ocr_unit.py` 51 → 73 断言；其余五套不变 |

**缺陷一：双语字幕被整段并进正文。** 字幕带只回答"哪一片区域有字"，不回答"哪一行在说话"。中文行和英文译文同步变化，图里没有线索能分开，结果两行被 join 成一句：

```text
你会如何设计治理方案呢 Howwouldyoudesignagovernanceplan?
```

字数因此翻倍（`new/03` 2816 字 / 111 秒 = 25.2 字/秒，正常人说话 5–6），而且英文把听看互校的相似度压垮——拿**完全正确**的中文转写稿去比这套 OCR 稿，相似度中位数 **0.395**，62 段里 **59 段低于 0.55**（`differ` 阈值），等于把 95% 的段落误判成"说法冲突"。修法是按 `--language` 只留主语言：四条双语素材降到 692 / 571 / 776 / 614 字，语速回到 5.5–6.5，共丢弃 439 行译文，行数写进 `params.translations_dropped` 与产物头部。

**缺陷二：带内固定文案粘在每条字幕后面。** `new2/14` 的字幕下面压着「亮点N：…」要点条和一整块流程图，字幕带把三层都框进去，每条 cue 变成"台词 + 28 字重复文案"（2174 字 / 127 秒 = 17.1 字/秒）。判据是**停留时长**：口播每秒换一行，要点条十几秒才换。实测口播 2 帧、要点条 9–17 帧。

这个判据迭代了三次，前两版都是错的，都留了证据：

1. **按 y 槽位整条剔除** → 数字好看（14 降到 444 字），但 `new2/13` 有一个槽位同时装章节点和台词，`发票要寄到上海办公室`（确认是字幕，不是卡片）被一起删掉，13 降到 383 字 = 3.5 字/秒，反而低于正常语速。**单位必须是停留，不是位置。**
2. **按停留、但判"一字不变"** → OCR 对同一张卡每帧有一两个字的抖动，9 帧的卡被切成 2 帧的碎片，看起来和对话一模一样；14 残留 15 条 `…亮点3：…`。**判据必须是"几乎不变"**，相似度取 0.9（放宽到 0.82 会把两句相邻台词粘成一段长停留，再被当成固定文案删掉）。
3. 最终版：按停留、按 0.9 相似度成段，超过阈值才删。14 残留 15 → 7 条，6 条素材共剔除 50 段。

**仍然分不开的**：逐帧都在变的图表。`new2/14` 的流程图每帧高亮不同的框，文字变化节奏和对话一样快，位置也对齐字幕带，25 条里剩 7 条这种残留。这是像素法的边界，已写进 README「能力边界」，不再用更多特例去追。

**回归证据**：23 条素材无固定文案可删，走不到过滤分支，输出与上一版逐字一致（`new1/01` 始终 59 条 / 596 字）；旧素材 6 条里 5 条读出，`使用Claude方法` 6.46 字/秒、`招聘软件` 9.89 字/秒、`Top K` 4.84 字/秒，`直升飞机` 照旧拒答。

### v0.7 硬字幕 OCR 与听看互校（C5 第二步）

| 项 | 结果 |
|---|---|
| 触发 | 使用者把产品定位说清楚了：「一种是听的能力，一种是看的能力，听看结合都需要。比如你听不清的时候，可以看看字幕……你看到字幕之后觉得很模糊，因为有些字幕也有可能是乱写的，这时候你听到声音之后，也会恍然大悟。」并要求「继续解决黄字的问题」+「拿真实的视频去跑一跑现在这一版，好不好用」。 |
| 为什么是两条通路 | 两边的错误方向不同，所以能互补：ASR 错在同音字（`RAG`→`RAW`、`Rerank 精排`→`RUNK 金牌`），OCR 错在形近字和漏字（`懵逼`→`憎逼`），且会把标题水印当成字幕。**同一个视频的两份稿子互相能查出对方错在哪**，但两边一致也不等于正确（同一个专名可能被两边一起写错）。 |
| 黄字问题：换机制而不是调参数 | 原方案是纯 Pillow（亮度 + 低饱和 + 行投影），黄字被「饱和度 ≤ 70」直接排除。v0.7 不再判断颜色：**字幕带由 OCR 自己的框反推**，黄字只是一行被读出来的字。实测黄字两行置信度 0.81 / 0.67，稳定命中。这条把「颜色掩码」整类问题删掉了，而不是打补丁。 |
| 字幕带算法（三步，无聚类） | ① 只留高度在本片 60 分位以上的框（屏幕录制的几十行界面小字在这一步消失，且是分位数、与分辨率无关）；② 对每个框中心开 ±5% 窗打分 `支持度 × min(不同文本数, 8) × 字号权重`，文字从不变化的窗（台标/水印/固定标题）得分趋零；③ 收紧到 `h ≥ 0.6 × 中位行高` 的框。**明确不做单链聚类**——见下方「自己揪出的缺陷」。 |
| 裁剪切两段口径 | `crop` = 核心带 ± `BAND_PAD`（给检测器的上下文）；`core` = 核心带（判定什么算字幕行）。两者分开，所以加大留白不会把叠在字幕上方的界面元素（`95.9万`、法务横幅）读进正文——同一素材实测 2537 字 → 1736 字，多出来的全是叠字。 |
| 互校的产物契约 | **不产出合并稿**。`merge_sources.py` 只输出分歧清单：五类（一致/接近/不一致/只有语音/只有字幕）+ 按可疑度排序的「需要核对」+ 结论段；同名 `.json` 存全量。刻意不做三件事：不裁决谁对、不改任何一边的时间戳、不重写句子。 |
| 中点归属 | 字幕条按**中点**落在哪段语音里归属，不用重叠法——一个 3 s 的 ASR 段与 2 s 的字幕条本来就会互相跨越，按重叠算会把同一句引用两次；中点落在静音里就成为 `seen-only`（字幕比声音早出现，值得单列）。 |
| 数字优先级 | 字符相似度 ≥ 0.85 仍有两边不共有的 token → 降级为 `near`；若该 token 是数字 → 直接 `differ`。`K=50` 与 `K=60` 的差别，同音字和字形都看不出来，只有数字能看出来。 |
| 实测（8 条真实素材） | 竖屏 576×1024 / 720×1280 / 1080×1920、横屏 640×360 / 1920×900、屏幕录制、人物口播、纯动画，共 7 条读出、1 条拒答（1920×900 纯动画，画面下方确实没有字幕，`--list` 与全量跑一致）。读出者 58–217 条 cue、591–2823 字，字幕带 y 跨度 0.545–0.664 到 0.803–1.000。 |
| 实测（互校） | `懂王AI面试合集` 第 66 条（183 s）：听 101 段 / 899 字，看 92 段 / 909 字；对齐 101 对，一致 38 / 接近 30 / 不一致 5 / 只有语音 28 / 只有字幕 0；相似度中位数 0.882、均值 0.849。清单头部就是该看的东西：`Rawker` vs `Rerank`、`最大的招火率计可` vs `最大的召回率即可`。 |
| 自己揪出的缺陷①（最重要） | 字幕带最初用**单链聚类**（相邻/重叠的框连成一簇）。在屏幕录制素材上整块下半屏被连成一条 49% 高的「字幕带」，两条素材直接返回 `no changing subtitle band found`。改成「按垂直重叠分组」也一样失败（界面文字每几像素一个框，链式连通）。最终彻底取消聚类：字号分位预筛 + 中心开窗 + 收紧。修复后同一批素材从 5 读 / 3 拒变成 7 读 / 1 拒。 |
| 自己揪出的缺陷② | 留白 1.2% 时，裁剪线压在第一行的字形描边上，PP-OCR 把 `Topk要用最小的值获得` 读成 `doL`——**连续 6 秒的关键句**变成 `doL 最大的召回率`。逐步加大留白实测：1.2% 全错、3% 错一半、5% 全对（置信度 0.91）。代价是裁剪面积变大、耗时上升，且对 640×360 这类小字号素材反而略差（两种留白跑同一片的字符一致率 0.815）——**权衡后选 5%**，因为「整句变乱码」比「个别字读错」严重得多，而竖屏 720p/1080p 才是主流素材。 |
| 自己揪出的缺陷③ | 校准用的 16 帧原本复用「大区域」检测出来的框，而这些框与后续按字幕带裁剪的帧**检测尺度不同**，导致校准帧的读数与相邻帧不一致（同一句一会全对一会只剩 `doL`）。改成所有帧一律按字幕带重新检测，多花 16 次推理换一致性。 |
| 自己揪出的缺陷④ | 数字升级规则最初无条件生效，于是「画面这一秒没有字幕、语音里有 `N 是 5 还是 10`」被判成 `differ`（两路不一致），把「覆盖缺口」和「说法冲突」混成了一类。改为**只有两边都有字时才升级**。 |
| 自己揪出的缺陷⑤ | 一条字幕常盖住两段语音，按整句算相似度必然打折，`获得最大的招回率`（7 字）对 `Topk要用最小的值获得最大的召回率`（17 字）只有 0.54，看起来像说错了。增加「覆盖率」判定：短边 ≥ 80% 的字能在长边找到 → 降级 `near` 并注明「断句不同」；少的是数字则仍判 `differ`。该片 `differ` 从 10 段降到 5 段。 |
| 验证（离线） | `tests/run_ocr_unit.py` **51 断言**（文本清洗、8 种字幕带场景含屏录不串联与分辨率无关、cue 合并与置信度取舍、留白下限）；`tests/run_merge_unit.py` **58 断言**（中点对齐、半开区间、五类 flag、术语/数字升级、断句覆盖、时间偏移、报告结构）。smoke **998 → 1026**（新增 `ocr_no_density_warn`）。六套合计 **1026 + 43 + 102 + 79 + 51 + 58**。都不需要 OCR 运行时。 |
| 性能 | 约 0.38 s/帧（= 859 帧 / 325 s 实测，含抽帧与写盘；只算 OCR 约 0.25 s）。3 分钟视频 1 fps 约 1 分钟。`--fps` 是唯一的成本旋钮，`--max-frames` 会在超限时自动降 fps 并写进产物。 |
| 仍未做 | ① `batch_transcribe.py` 仍只吃 WAV，OCR 与字幕抽取各跑一遍，不做隐式回落。② 叠进字幕带的界面弹窗仍会被读成字幕（`--core` 只能按位置挡，挡不住压在同一水平带上的元素）。③ 字幕带只搜画面下半幅，字幕在顶部或中部的素材会被拒答。④ 没做「多尺度投票」：同一帧在两种缩放下的读数取优，能进一步压掉小字号的抖动，但成本翻倍。 |

### v0.6 字幕轨抽取（C5 第一步）

| 项 | 结果 |
|---|---|
| 触发 | 使用者问「能不能识别音轨里的字幕、或画面里的内嵌字幕」，随后要求「用你觉得最好的方案去执行」。调研（`docs/字幕识别与OCR_调研与设计.md`、`docs/参考项目评估_native-subtitle-quote-image.md`）把三条通路分开：文本字幕轨 / 图形字幕轨 / 硬字幕。只有第一条是**零成本**的，所以先做它。 |
| 为什么排在最前 | 一条内嵌文本轨是零成本真值：不用模型、不用 GPU、不会听错人名，几秒钟出稿。有它却去跑 ASR 是纯亏。顺序因此变成「外挂 srt → 内嵌文本轨 →（v0.7）硬字幕 OCR → ASR」。 |
| 产物契约 | 与 `transcribe.py` **同 schema**：`duration` + `timestamps` + `segments[{s,e,t}]` + `stats`，所以 `qc_check.py` 与既有下游不用改一行。额外写 `<key>.srt` 留档，`source_track` 记 `order/index/codec/language/title`，`engine` 标 `subtitle-track`。`write_pair()` 沿用「MD 先改名、JSON 后改名」，不变式仍是「有 JSON ⇒ 有 MD」。 |
| 边界（刻意不做） | ① **图形轨不硬抽**：PGS/VobSub/DVB 出来是图片，抽了也只是把 OCR 问题推后；脚本明确报「需要 OCR」而不是产出垃圾。② **未知 codec 当图形处理**：猜错会写出一份看起来正常的乱码稿，而拒绝只损失一次 ASR。③ **不改时间轴**：源字幕重叠就照着重叠写，只在 `stats.overlaps` 与 MD 头部报数——改时间戳等于改证据。④ **不翻译不润色**：原样搬运，MD 头部写明「这是字幕不是逐字稿」。 |
| 实测（自造样本） | 10 s / 640×360 黑屏 + 两条 `mov_text` 轨（chi/eng）：默认取中文轨 3 段 32 字、`--stream 1` 取英文轨、`--lang ja` 明确拒绝并列出实际可选语言（`found: en, zh`）。外挂 `.srt`（BOM + CRLF + `{\an8}` + `<font color>` + 一处重叠 + 一条空字幕）→ 标签全剥、空条丢弃、重叠计数 1、时间轴原样。损坏外挂旁边有正常内嵌轨时**自动回落内嵌**，不整条失败。 |
| 自己揪出的缺陷 | 外挂模式最初不 probe 容器，`duration` 回落成「最后一条字幕的结尾」：一个 10 s 视频、字幕只到 6 s，报成 6 s，于是 `coverage` 从真值 0.55 变成 0.83、`tail_gap` 从 4 s 变成 0。改成**无论走哪条路都 probe 一次**拿容器时长，只有 probe 失败才回落（`duration_source` 字段写明来源）。 |
| 第二个隐患 | 编码探测原本按 `utf-8-sig → utf-8 → gb18030 → utf-16` 试。UTF-16 正文几乎全是 NUL 字节，而 **gb18030 几乎能解开任意字节对**——记事本「Unicode」另存的字幕会被解成看起来像正文的乱码，而不是报错。改成**先看 BOM**：`FF FE`/`FE FF` 直接走 UTF-16，其余再按顺序试。 |
| 为什么动 qc_check | 字幕稿字/min 天然低于逐字稿（作者会省语气词、合并长句）：实测 172.5/min、114/min，全部落在 ASR 的 200–450 区间外。若照原样跑，**每一份字幕稿都带两条假警告**——而常年亮着的警告等于没有警告。所以按 `engine` 分两把尺子：只跳过密度两条，重叠（`>0.001 s`）、长间隙、片尾话术、提示语回音全部照旧，JSON 增加 `source` 字段说明用了哪把尺子。错误行（解析失败）的 `source` 是 `unknown`，因为那时根本不知道谁写的。 |
| 验证（真机） | ffmpeg N-125829（`/d/ffmpeg/...`）。抽取中文轨 → 3 段 / 32 字，输出 UTF-8 **无 BOM**；`<i>` 标签被剥；`--force` 重跑覆盖、无 `.tmp` 残留；次轮 `skipped`。`qc_check.py` 对字幕稿：密度警告消失、重叠仍 `REVIEW`、退出码 1（符合门槛语义）。 |
| 验证（离线） | `tests/run_subs_unit.py` **79 断言**：codec 分类（未知当图形）、选轨 8 种走法、时间戳补零方向、BOM/CRLF/点号毫秒/坐标后缀/无空行分隔、**纯数字正文不被当序号吞掉**、中英文合并空格规则、GB18030 与 UTF-16 解码、`write_pair` 的「MD 失败则不留 JSON」、无 ffprobe 时外挂仍成稿。smoke **883 → 998**（新增 3 个来源感知用例：ASR 低密度仍告警 / 字幕稿不告警 / 字幕稿重叠仍 REVIEW）。四套合计 **998 + 43 + 102 + 79**。 |
| 仍未做 | ① `batch_transcribe.py` 仍只吃 PCM WAV，字幕抽取要单独跑一遍（不做隐式回落，避免「以为转写了其实只抽了字幕」）。② v0.6.5 纯 Pillow 字幕带定位、v0.7 硬字幕 OCR 未开工。③ 黄色字幕的掩码条件（饱和度 ≤ 70 会排除黄字）是 v0.6.5 的前置问题，尚未解。 |

### v0.5.1 产物一致性（第七轮审核）

| 项 | 结果 |
|---|---|
| 触发 | 审核指出「JSON 与 MD 可能不一致」，并给出四条：两条 P1（完成判据只看 JSON、`--force` 只暂存 JSON）、两条 P2（`--pattern` 示例暗示支持 m4a、批处理缺端到端测试）。 |
| 复现（改前实测） | ① 用只写 JSON 的假 `transcribe.py` 跑一个文件：首轮报 **`ok`**、退出码 0，`out/` 里只有 `01.json` 没有 `01.md`；次轮直接 `1 already done` 跳过——**那份给人看的 `.md` 永远不会生成**。② 先跑出正常的一对产物，再 `--force` + 子进程失败：`01.json` 变成 `01.json.prev`，但 **`01.md` 留在原位**，内容还是上一轮的。③ `--pattern "*.wav" "*.m4a"` 能收进 m4a，随后以 `cannot read WAV …: Error: file does not start with RIFF id` 退出 2。④ `tests/run_batch_unit.py` 只覆盖键名/碰撞/判据/摘要 + `--dry-run`，整条批处理循环从未被自动化跑过。四条全部成立。 |
| 修法 1（完成判据） | `is_done(json_path, md_path=None)` 增加 MD 校验：存在且非空。缺 MD 时 `run_one` 不再借 `exit code 0, no message` 兜底，而是记 `exited 0 but output is incomplete: markdown missing` 并判 `failed`——**退出码 0 不等于交付完成**。`--dry-run` 的 `skip_reason` 也进了 `_batch/summary.json`，跳过原因可见。 |
| 修法 2（写入顺序，审核没提但必需） | 只加判据会带来一个新坑：真被 kill 在半路时，JSON 完好、MD 缺失，于是**每一轮都重跑这个文件**。所以 `transcribe.py` 新增 `write_pair()`：两份各写 `.tmp`，**先 `os.replace` MD、后 `os.replace` JSON**。不变式变成「有 JSON ⇒ 有 MD」，判据只是兜底（也兼容 v0.5 生成的旧输出）。这是把「检测不一致」换成「构造上不可能不一致」。 |
| 修法 3（`--force` 成对） | `stage_aside` / `drop_prev` 改为同时处理 `<key>.json` 与 `<key>.md`。审核说「旧 MD 留下来会被误认为本次结果」——实际风险比他描述的更高：`.json` 缺失时人也不会去读 JSON，但 `.md` 是**唯一会被直接打开阅读的那份**，它留下就等于留下了一份假结果。 |
| 修法 4（格式表述） | `references/10-commands.md` 删掉 `--pattern "*.wav" "*.m4a"` 示例；`02-workflow.md`、`README`、`SKILL.md`、`--pattern` 的 help 全部写明「只支持 stdlib `wave` 能读的 PCM WAV，`--pattern` 只筛文件名」。另加一条**开跑前**告警：匹配到非 `.wav` 时打印数量、前三个路径和一句 `ffmpeg … -c:a pcm_s16le` 转换命令。 |
| 没照单全收 | ① 审核建议「不支持格式在扫描或执行前给出明确错误」——没有做成**硬失败**，只做 `[WARN]` 不阻断。理由：解码能力的事实来源是 `transcribe.py`（它先 `wave.open`，失败即退出 2），在批量侧再设一道硬门就是第二个事实来源，两边迟早不一致；告警负责「别白等」，真错误仍由子进程报。② 没有引入临时文件级的两阶段提交（写两遍再校验）。MD 先改名已经把不变式做到位，再加一层只会增加失败面。 |
| 验证（真机） | `faster-whisper-large-v3-turbo` / `--device cpu --compute int8`，3 个文件（2 正常 + 1 坏 WAV）：首轮 2 ok + 1 failed、退出码 1；`out/` 只有 `01.json/.md`、`02.json/.md`，**无 `.tmp` 残留**；次轮 `1 to run, 2 already done`；把 `01.wav` 改坏后 `--force`：得到 `01.json.prev` + `01.md.prev`，**活路径上不再有 `01.md`**；非 `.wav` 匹配打印 `[WARN] 1 of 4 …` 并附 ffmpeg 命令。 |
| 验证（离线） | `tests/run_batch_unit.py` **102 断言**（原 61）：新增 7 条 MD 判据 / 成对 `.prev` 断言，以及 `case_integration` 用假 `transcribe.py` 驱动 `main()` 跑完整循环——成功+失败+继续、二次运行只重试失败项、修复后转为成功、**JSON 无 MD 记失败且次轮仍重跑**、`--force` 失败后两份都进 `.prev`、恢复后备份被清掉、全完成时 0 to run；`case_non_wav_warning` 验告警。`tests/run_transcribe_unit.py` **43 断言**（原 35）：新增 `write_pair` 的两份落盘、**改名顺序（MD 先、JSON 后）**、无 `.tmp` 残留、覆盖写入。都不需要模型 / GPU / 网络 / ffmpeg。 |
| 仍未做 | 单文件场景失败无产物（C4 未变）；目录级汇总报表；SRT 导出。 |

### v0.5 串行批处理（第六轮反馈 → C2 到期）

| 项 | 结果 |
|---|---|
| 触发 | 使用者反馈「为了跑 8 条自己写了约 50 行循环，给两个文件夹它不会自己遍历」。这正好命中 C2 自己写的触发条件（「明确出现一次要处理很多文件的需求」），属于**计划内项到期**，不是临时加功能。 |
| 新增 | `scripts/batch_transcribe.py`：多目录 / 多模式收集 → 串行逐条调 `transcribe.py` → 每文件独立 JSON + MD → `_batch/summary.json` 每处理完一个就落盘。零新依赖。 |
| 只做四件事 | ① **串行**：一次一个模型实例，不并发（也符合「GPU 与 CPU 不并发」的硬约束）；② **跳过已完成**：判据＝输出 JSON 可解析、无 `error`、含 `segments` 与 `duration`；③ **失败隔离**：单文件非零退出 / 超时只记一笔，不影响其余；④ **每文件独立 JSON**：与单跑同 schema，可直接喂 `qc_check.py`。 |
| 明确不做 | 任务队列、并发、锁文件、重试调度、数据库、目录级汇总指标。**状态只有一个来源：输出 JSON 本身**，不引入第二份进度文件——两份状态一定会漂移。 |
| 几个不显然的决定 | ① 摘要写 `out/_batch/summary.json` 而不是 `out/`：否则 `qc_check.py "out/*.json"` 会把摘要当成没有 segments 的坏稿报 ERROR（已实测确认）。② 重跑前把旧输出改名为 `<key>.json.prev`：否则 `--force` 失败会留下旧 JSON，下一轮被判「已完成」而**永久跳过**该文件。③ 跳过项从旧 JSON 回填时长/倍率，摘要不至于只剩一个 `skipped`。④ 子进程显式 `-X utf8` + `PYTHONUTF8`，沿用 v0.4.3 的教训（`-X` 不会被继承）。⑤ 非 TTY 时输出重定向，进度行不写 `\r`，日志可读。 |
| 验证（真机） | 3 个文件（正常 / 坏 WAV / 中文名含空格）：首轮 2 ok + 1 failed（exit 2，错误原文进摘要）+ 进程退出码 1；次轮 2 skipped + 1 重试（0.4 s 完成跳过）；修好坏文件后该文件转为 ok；`--force` 重跑不留 `.prev`；`--timeout 1` 得 `timeout` 且不留残 JSON；`out/*.json` 喂 qc → 3 文件 0 ERROR。 |
| 验证（离线） | `tests/run_batch_unit.py` 61 断言：键名派生（含 Windows 反斜杠）、跨目录同名碰撞、跳过判据（缺失/空/截断/带 error/非对象/空 segments）、`.prev` 轮转、摘要 UTF-8、`--dry-run` 退出码、缺 `--model` 退出码 2。不需要模型 / GPU / 网络。 |
| 未做 | 目录级汇总报表、SRT 导出、并发、把失败也写进**单文件** JSON（C4 目前只被批量场景覆盖）。 |

#### v0.5 中「改了主意」的部分

B4（v0.3）当时写的是「**不写批处理脚本**」，理由是审核建议 P1-7 与它自己「保持轻量」的原则冲突。现在改口，原因写清楚，不悄悄删：

1. **那条判断的前提没了**：当时没有真实批量需求，属于「假设的便利」；现在需求出现，而且使用者已经自己写了 50 行循环补上——说明缺口成本 > 脚本成本。
2. **规模可控**：单文件、零新依赖、430 行（含注释，与 `qc_check.py` 同量级）、不改单文件路径的任何行为。
3. **不是反复**：C2 本来就写了触发条件，触发即执行；反过来，若一直不触发，这个脚本就不该存在。
4. **当时的顾虑保留**：不上并发、不上队列、不做调度，功能面就停在「串行 + 跳过 + 隔离 + 独立产物」四件事。

### v0.3 阶段 A（P0，已全部完成）

| 项 | 结果 |
|---|---|
| A1 输入校验 | `qc_check.py` 新增 `validate()`：字段缺失、非数字、负起点、`end < start`、乱序、`segments` 类型错/空、duration 缺失或 ≤ 0、JSON 损坏、文件不存在，全部给出**可读诊断**且**非零退出**。区分 `ERROR`（确定性问题）与 `RED/REVIEW`（需人工复核）；重叠、空文本、越界、长间隙、幻觉词、无时间戳归 REVIEW。 |
| A1 阈值固定 | 严格大于：`gap > 8.00 s`（8.00 不报、8.01 报）、`overrun > 0.50 s`、`overlap > 0.001 s`；写进脚本文档字符串与 `references/04-quality.md` §5.2.1。duration 无效时明写「无法检查 / cannot check」，相关指标为 `null`。 |
| A1 接口兼容 | 保留 `error` / `red` / `warn` / `duration` / `has_timestamps` / `note` 等旧键；新增 `status` / `errors` / `thresholds` 为附加字段。文本与 `--json` 模式都在有 ERROR 或 RED 时退出 1。 |
| A2 回归测试 | `tests/run_smoke.py`：保留原 5 类，新增 21 类边界（含 8.00/8.01、0.40/0.60 越界、非数字、乱序、重叠、空文本、无 duration、空 JSON、损坏 JSON、NFKC 标点、误报防护等）。**26 类 × 文本/JSON 两种模式 = 666 条断言，0 失败**，零依赖、不联网、不加载模型。 |
| A2 真实回归 | 131 份历史转写输出全量跑一遍：**0 个 ERROR**（新增校验零误伤）、92 OK / 39 REVIEW；39 个 REVIEW 全部是真实质量问题（尾段越界、长间隙、片尾话术、提示语回音、无时间戳），无时间戳恰好 26 份对应纯文本引擎输出。 |
| A3 能力归属 | `SKILL.md` 工作流表加「谁来做」；新增「能力归属」与 `README.md` §5 表，明确区分已自动化 / Agent 工作流 / 手动；**明确标注 SenseVoice 与批处理没有脚本**。 |
| A4 支持范围 | `README.md` §3 新增「已验证范围」矩阵（已验证 / 理论未验证 / 不支持）、关键依赖版本要求表、CPU 回退触发条件与「读输出 JSON 的 `device` 字段判断实际设备」。未验证平台不写成已支持。 |

### v0.3 阶段 B（P1，已全部完成）

| 项 | 结果 |
|---|---|
| B1 决策入口 | `SKILL.md` 加「方案分层与决策入口」（默认推荐 / 备用可选 / 实验性）；`references/01-selection.md` §1.0 落地**五问决策表**（有无 GPU → 资源够不够 → 要快还是要准 → 要不要异源交叉 → 主方案失败怎么办），并再次强调 turbo 与 large-v3 同源、不算独立验证。**未新增任何模型。** |
| B2 Quick Start | `README.md` §0 新增 6 步最短路径；命令与 `transcribe.py` / `check_env.py` / `qc_check.py` / `run_smoke.py` 的实参逐条核对；附输出位置与格式、排查入口。 |
| B3 安装说明 | `README.md` §6 收敛为「通用 Skill 结构约定 + WorkBuddy 已验证 + 其他工具按各自文档放置、不声称已兼容 + 安装后 5 条自检清单」。不虚构任何未测工具的兼容性。 |
| B4 明确不做 | **不写批处理脚本**。审核建议 P1-7 与其自身「保持轻量／不要急于加功能」原则冲突；本轮只在能力表标明「批处理是 Agent 工作流，脚本未实现」。**v0.5 已改口**（真实批量需求出现），原因见上文 v0.5 专节。 |

### v0.3 中「没照单全收」的部分

1. 审核意见低估了 v0.2 已打通的「环境自检 → 转写 → 质检」主链；本轮做的是**标注能力归属**，不是补自动化。
2. 审核意见 P1-7（加批处理入口）与它的原则 3（保持轻量）自相矛盾 → 不实现。
3. 审核意见 P1-8 若按字面写「给一堆未测 Agent 的安装示例」会违反它自己的原则 8（不虚构测试结果）→ 收敛为通用约定 + 已验证清单。
4. 审核意见 P2-9（用 CER 建真实音频回归集）与本项目最核心的底线「没有可信标准答案就不报准确率」冲突 → 降级为条件触发，见下。
5. 审核意见未提「接口兼容」→ 本轮把「保留旧 JSON 键」写成硬约束并加进测试断言。
6. 本轮实测还额外发现并修掉两个原脚本缺陷：只有两段时 `segs[-2:]` 会把开头内容误判成片尾话术（改为按**时间窗口**判定结尾）；单段轻微越界 0.4 s 曾被 0.5 s 容差误判成「无时间戳」（改为显式字段优先 + 0.05 s 占位判定）。

---

### v0.4 健壮性（第三轮审核，已全部完成）

| 项 | 结果 |
|---|---|
| B1 非有限数值 | `qc_check.py` 新增 `is_finite_number()`：`NaN` / `+Inf` / `-Inf` / 超出 float 范围的整数一律 ERROR。**修复前实测**：`duration=NaN` 与 `segment.s=NaN` 都返回 `status=OK`、退出码 0——坏输入能拿到「合格」。 |
| B2 无效时间戳不参与统计 | 只要任一时间戳不可用，`max_gap_s` / `tail_gap_s` / `tail_overrun_s` 输出 `null`，`note` 写 `INVALID TIMESTAMPS`；占位值只用于保住文本。修复前「起点缺失」虽是 ERROR，但旁边照旧打印 `maxgap=1.00 tail=1.00` 这类编造数字。 |
| B3 严格 JSON | `--json` 出口递归 sanitize + `allow_nan=False`。修复前 `max_gap_s: NaN` 会直接写进输出，`jq` / JS / Go 解析失败。 |
| B4 DLL 句柄存活 | `prepare_cuda_dlls()` 用模块级列表接住 `os.add_dll_directory()` 的返回值。实测该句柄在函数返回瞬间即被回收、目录被移出搜索路径；`PATH` 前插同时保留（本机实测真正生效的是它，两者管的查找机制不同）。 |
| B5 回退收窄 | 只对命中 `cuda / cublas / cudnn / cudart / nvml / gpu / out of memory / no kernel image` 的错误回退；模型、音频、参数类错误直接报原始错误。新增 `--no-fallback`；GPU 与 CPU 两侧错误同时保留；退出码 `2` 输入/模型不可用、`3` 当前设备失败、`4` 两侧都失败。 |
| B6 耗时口径 | 建模型与推理分开计时；`load_s` / `asr_s` 只描述最终成功的设备，`asr_s` 为纯推理，`rtf_x = duration / asr_s`；新增 `fallback_load_s` 记录失败那次已完成加载的耗时。修复前回退时 `asr_s` 混入 CPU 模型加载、加载失败时 `load_s` 为 `null`。 |
| B7 回归 | 131 份历史输出仍为 **0 ERROR / 39 REVIEW**（分布不变），28 份批次仍 **0 ERROR / 13 REVIEW**；`run_smoke.py` 33 类 / 863 断言、`run_transcribe_unit.py` 35 断言全绿。真机三连：GPU 正常出 `cuda`；强制 CUDA 失败回退 `cpu` 且 `rtf_x` 与纯 CPU 基线一致；损坏 `model.bin` 不回退、退出码 3。 |

### v0.4.3 Windows 可移植性（第五轮审核，已完成）

| 项 | 结果 |
|---|---|
| W1 测试 harness 编码 | 复现：清空 `PYTHONUTF8` / `PYTHONIOENCODING` 后 `python tests/run_smoke.py
python tests/run_smoke.py` → **2 failures**（`no_duration` 找不到中文诊断）。原因：子进程 stdout 是 cp936，harness 按 UTF-8 解码 + `errors="replace"`，中文变 U+FFFD。修复：子进程显式 `-X utf8` + `PYTHONUTF8=1` / `PYTHONIOENCODING=utf-8`（`-X utf8` 不会被继承，必须显式传）。三环境复验：默认 / 清空变量 / `PYTHONUTF8=0` 均 **883 断言 0 失败**。 |
| W1b 教训 | 之前多次报「全绿」是在 `PYTHONUTF8=1` 的注入环境下跑的，属于**假绿**。自检清单已加一条：必须在清空这两个变量的情况下再跑一遍。 |
| W2 `--json` 编码（审核未提，同族问题） | 复现：legacy 编码下 `qc_check.py --json > report.json` 写出的是 **GBK 字节**，`json.load(encoding="utf-8")` 失败、jq 拒绝——`--json` 声称「严格 JSON」，编码却不合法。修复：非 TTY 输出时 `sys.stdout.reconfigure(encoding="utf-8")`；控制台（TTY）保持本机代码页，中文诊断照常显示。新增 2 条断言（可解码 + 可 `json.loads`）。 |
| W3 自检命令 | `python -m py_compile scripts/*.py tests/*.py` 依赖 shell 展开通配，Windows shell 下报 `[Errno 22] Invalid argument`。改为 `python -m compileall -q scripts tests`。 |
| W4 `--word-timestamps` | 该开关只传给 `model.transcribe`，输出从不写 `words`——打开只更慢、还会细微改动段边界，等于空开关。**移除**，`params.word_timestamps` 固定为 `false`；`references/01`、`references/03`、`SKILL.md` 同步说明「本脚本不产出词级，词级属 C3 未排期」。真机复验：`device=cuda`、`rtf=9.13`、输出无 `words` 键。 |
| W5 性能数据出处 | `references/01` §1.7 原本只写「1–4 分钟量级、多轮实测」。补为：**4 段**（1.31 / 1.50 / 2.12 / 3.90 分钟）、**9 配置 28 次运行**、2026-11-05、单机，并明确「样本量个位数、±30% 波动、只能看相对关系」。README 同处加一行指引。 |

### v0.4.2 时间轴有效性（第四轮审核，已完成）

| 项 | 结果 |
|---|---|
| 问题 | `validate()` 只在时间戳**读不出来**（缺失 / 非数字 / 非有限）时置 `ts_ok=False`；负起点、`end < start`、乱序虽然都报了 ERROR，但 `ts_ok` 仍为 `True`，后续照旧算 gap/tail/overrun。 |
| 实测（修复前） | `start=-3` → ERROR 却给出 `max_gap=3.00 tail=0.00 overrun=0.00`、`has_timestamps=true`；`s=10,e=5` → `max_gap=7.00`；乱序（20s 段在前、0s 段在后）→ **`max_gap=-25.00`、`tail_overrun=-25.00`**，物理上不可能，且 `has_timestamps` 仍为 `true`。 |
| 修复 | `validate()` 内部分成两个判定：`ts_ok`（数值可解析）与 `timeline_bad`（负值 / 倒序 / 乱序），返回值改为 `(..., ts_ok and not timeline_bad, ts_problem)`；`ts_problem` ∈ `""` / `numeric` / `timeline` / `numeric+timeline`，只用来选措辞。乱序检测仍以数值可解析为前提，保证错误信息不丢。 |
| 输出变化 | 时间轴失效时 `max_gap_s` / `tail_gap_s` / `tail_overrun_s` 全 `null`、`has_timestamps=false`、`note` 写 `INVALID TIMELINE`（与 `INVALID TIMESTAMPS` 区分）；`chars` / `punct_per_100` / `chars_per_min` 照常输出——稿子还能读，只废掉时间维度。文本模式打印 `maxgap/tail/overrun = N/A (invalid timeline)`，不再印出编造数字。 |
| 测试 | `run_smoke.py` 新增 `TIMELINE_INVALID_CASES`（3 个已有用例并入时间指标必须为 null 的断言，另加 note 前缀、文本指标存活、文本模式 N/A 原因），**863 → 881 断言**。 |
| 回归 | 131 份历史输出仍 **0 ERROR / 39 REVIEW**，28 份批次仍 **0/13**——真实 faster-whisper 输出没有触发这类输入，改动只影响异常输入。 |

### v0.4 中「没照单全收」的部分

1. **没把 DLL 句柄当成「P0 阻断项」**：机制确实成立（句柄返回即死），但本机没有系统 CUDA Toolkit、GPU 仍跑通全部批次，说明 `PATH` 那一路在兜底 → 按**潜伏雷**处理，修复照做、优先级下调。
2. **没引入异常分类框架**：审核建议「尽可能区分错误类型」，落实为 8 个关键字的白名单 + 入参预检，够用且不增加维护面。
3. **没做「失败也落一份 JSON」**：确有必要，但超出本轮「只修可靠性」的边界，列入 C4。
4. **没动任何既有 JSON 键**，26 个旧用例的 `status` 与 131 份回归的分布都未改变。

## 二、阶段 C：条件触发，暂不排期

以下四项**不是待办清单**，而是「满足前置条件才启动」的开关。没满足条件就做，会走回「拿错尺子量出假数字」的老路。

### C1 真实音频回归集（前置条件：人工标准答案）

**通俗地说，「人工标准答案」是什么、为什么难：**

> 想知道「哪个转写方案更准」，得先有一把**标准尺子**：一段音频，由真人戴着耳机一字一句听写出来、核对过的**正确文稿**。
> 拿机器转的稿子跟它比，数「错了几个字」，才敢说「准确率 95%」或「A 比 B 好 20%」。
> **没有这把尺子，就只能说「两个方案转得不一样」，不能说「谁更准」**——因为根本不知道正确答案是什么。
>
> 这把尺子只能由人来做，AI 不能既当考生又当阅卷老师。之前试过偷懒：用视频画面里的字幕（OCR 识别）当尺子，结果字幕里混进了固定标题、装饰字、滚动字幕，尺子本身就是歪的，量出来的「准确率」是假的。所以本项目现在宁可写「这一项测不出来」，也不报一个好看的百分比。

**所以「人工标准答案从哪来」实际是在问：这份人写好的正确文稿，由谁提供？** 可选来源只有四条：

| 来源 | 说明 | 代价 / 限制 |
|---|---|---|
| ① 使用者自己（或同事）听写一小段 | 最可靠；选 1 分钟、含几个英文缩写和人名 | 要花人的时间；要懂行话 |
| ② 素材自带官方字幕文件 / 官方逐字稿 | 接近真值，可直接用 | 得确认它是逐字稿而非润色版；很多素材没有 |
| ③ 委托人工标注 / 听打服务 | 可覆盖安静、嘈杂、多人、专名等多种情况 | 要花钱；公开仓库还涉及**音频授权** |
| ④ 暂时不做 | 只报「两边哪里不一样」+ 人工抽听，不报准确率 | 完全可行，也是当前状态 |

**这不是技术问题，是「谁愿意投入人力/费用、以及音频能不能公开」的决策**，所以我自己解决不了，需要您定。加上公开仓库不能随便放未授权音频，条件比看上去更严。

**条件满足后只做骨架**：公开评测脚本与数据格式，音频由使用者自备；不把少量样本的指标包装成普遍准确率结论。

### C2 批量处理与断点续跑（✅ 已于 v0.5 实现）

触发条件：明确出现「一次要处理很多文件」的真实需求。**2026-11-06 触发**，已交付 `scripts/batch_transcribe.py`：串行、跳过已成功项、失败隔离、每文件独立结果，**没有**任务队列 / 数据库 / 并发调度。细节与验证见上文 v0.5 专节；v0.5.1 补齐了产物一致性（JSON 与 MD 成套判定、写入顺序、成对 `.prev`）。

下一步（未排期，等真实需要再说）：目录级汇总报表、按目录分组的 qc 汇总。

### C3 能力扩展（不排期）

词级时间戳、说话人分离、SRT/VTT 导出、更细的音频预处理、更多硬件后端。每一项都会增加依赖与维护成本，**先确认是否服务于「转写质量与可靠工作流」这个核心目标**。

### C4 失败也落盘（批量场景 ✅ 已覆盖 / 单文件场景仍待办）

转写失败时 `transcribe.py` 本身不产出任何文件，单文件场景只能靠「文件不存在」推断失败。

- **批量场景已解决**：`batch_transcribe.py` 把每个失败文件的退出码、耗时、错误尾部写进 `_batch/summary.json`，并在进程退出码上体现（1 = 有失败）。这就够回答「哪几条没成、为什么」。
- **单文件场景仍待办**：直接调 `transcribe.py` 失败时依旧无产物。真要补，就补一份最小 JSON（`status` / `error` / `device` / 尝试次数），不改成功路径的字段。等出现「不带批量的失败统计」需求再做。

### C5 字幕识别与 OCR（条件触发，v0.6 已实施第一部分）

触发条件：出现「视频字幕要单独拿出来」的真实需求（2026-11-06 由使用者提出）。

**已交付（v0.6，2026-11-06）**：`scripts/extract_subs.py` 打通上面三条通路里的**第一条**——外挂 `.srt/.ass/.ssa/.vtt` 与内嵌文本字幕轨，产出与 `transcribe.py` 同 schema 的 JSON + MD，零推理、零新依赖、`engine=subtitle-track`；图形轨显式拒绝并指向 OCR。79 条单测，细节见本文件「v0.6 字幕轨抽取」小节。**后两条（图形轨、硬字幕）仍未实施。**

已完成调研，结论与设计写在 **`docs/字幕识别与OCR_调研与设计.md`**，此处只留要点：

- v0.6 之前是**零代码**。`references/04-quality.md` 里那套 OCR 是「量转写准确率的尺子」，不是产物。
- 三条通路必须分开：软字幕轨（FFmpeg 直抽，零 OCR）→ 图形字幕轨（解成图再 OCR）→ 硬字幕（抽帧 + OCR + 重建时间轴）。
- 选型已定：FFmpeg + PP-OCR（三个模型共 13.07 MB，已随 `rapidocr-onnxruntime` 装在 pip 包里）+ ONNX Runtime CPU。**不引入 torch，不引入视频理解大模型。**
- 实测发现的坑：裸裁字幕带会**静默漏检**（返回空、不报错、耗时反而快），整帧降采样到 1280 宽才是当前最优。
- 实施前必须先解两处冲突：① `SKILL.md` 铁律 #2 的「OCR 只能做旁证」要补限定；② **红线 2「不引入新依赖」需要显式豁免**——OCR 依赖只能作为可选依赖，缺了必须报错、不能静默降级。

补充（2026-11-06，参考项目评估）：字幕带的**上下边界可以零依赖自动定位**——用同一套「亮 + 低饱和 + 局部对比」掩码做行投影，加「只看下半幅 / 行高合理 / 向上合并两行」三条先验，实测 6/6 命中、640 宽下 14 ms/帧。因此排期改为在 v0.6 与 v0.7 之间插一步 **v0.6.5 纯 Pillow 字幕带探测**：不依赖 OCR、可离线全测，先把 v0.7 最大的不确定项消掉。详见 `docs/参考项目评估_native-subtitle-quote-image.md` §3.1 与 §6.1。

两条硬约束同时成立：① 检测到的带**只用于定位与判定**，OCR 输入仍走整帧或限宽 1280 的整帧——裸裁窄条会静默漏检；② 去重口径必须换成**字幕带内**（整帧口径对「只换一行字幕」只有 1% 差异，阈值 0.005 的余量仅 2 倍）。

下一步：v0.6.5 纯 Pillow 字幕带探测（先解黄色字幕的饱和度条件）→ v0.7 硬字幕 OCR，等真实素材测出字错率再决定是否发布。字幕轨这一条已无准确率风险：它不识别，只搬运。

---

## 三、红线（任何后续修改都要守）

1. **不破坏 `--json` 现有键**：`error` / `red` / `warn` / `duration` / `has_timestamps` / `note` 及全部指标键保留；新字段只能是附加。
2. **不引入新依赖、不联网、不上传素材**；测试必须零依赖、可离线重复。
3. **不放音频、模型权重、逐字稿、凭据或本机绝对路径进仓库**。
4. **`SKILL.md` 保持精简**（v0.5.3 为 106 行 / 10.0 KB，远低于规范的 5k 词上限）；新增细节一律下放 `references/`（10 个文件），架构性说明放 `README.md`，版本规划放 `ROADMAP.md`。
5. **`docs/` 归档与 `references/` 防漂移**：事实性修正必须同步两份；Skill 层的增量说明（脚本契约、决策表、能力矩阵）只在 `references/` 与 `README.md` 维护，不回填归档。归档顶部已写明「不一致时以 references 为准」。
6. **ERROR ≠ 判错**：ERROR 是输入数据问题，RED 是需人工复核；两者都不能写成「稿子转错了」。
7. **没有可信标准答案就不报准确率**；差异度不是准确率；推测标推测，数字标出处。
8. **不虚构测试结果与平台兼容性**；未验证的平台、Agent、模型一律不写成「已支持」。
9. **不为了功能数量扩张**：核心是转写质量控制与可靠工作流，不是接入更多 ASR 模型。

---

## 四、维护自检清单

每次改动后按顺序跑：

```bash
python -m compileall -q scripts tests adapters   # 含 adapters；跨 shell 可用；py_compile 的 *.py 通配在 Windows shell 下不展开
# 十六套离线测试（零网络 / 零模型 / 零 GPU），顺序与 CI 一致
for t in smoke transcribe_unit subs_unit batch_unit batch_status_unit ocr_unit merge_unit adapters_unit stream_unit frames_unit digest_unit online_unit status_unit subtitle_unit skillmeta_unit v16_unit; do
  python "tests/run_$t.py"
done
# 真实 ffmpeg 媒体套件（需要本机 ffmpeg/ffprobe；没有则 SKIPPED）
python tests/run_media_unit.py
# Windows 必做：清空 UTF-8 变量再整轮跑一遍，避免「假绿」
for t in smoke transcribe_unit subs_unit batch_unit batch_status_unit ocr_unit merge_unit adapters_unit stream_unit frames_unit digest_unit online_unit status_unit subtitle_unit skillmeta_unit v16_unit; do
  env -u PYTHONUTF8 -u PYTHONIOENCODING python "tests/run_$t.py"
done
python scripts/qc_check.py "out/<配置>_<编号>.json" --json
python scripts/check_env.py --json
```

再核对：官方 `quick_validate.py` 通过（v1.6 起它对平台写入的 `agent_created` 键报「不允许」，已知、不处理；真正起作用的是 `run_skillmeta_unit.py`）→ 主文件行数 → README/SKILL 里的命令与脚本实参逐字一致 → 凭证扫描 0 命中 → 打包不含 `__pycache__` / `.pyc` → 推送后匿名可访问。

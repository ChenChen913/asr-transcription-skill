# 官方文字稿与字幕：先查稿，再决定要不要听写

> 核心原则：**能拿到可靠的整段文字，就不重复花 GPU 去听写**；但"看起来像全文"不等于可靠，必须校验完整性与对应关系。
> 相关脚本：`scripts/video_digest.py`（`--text-source` / `--official-text` / `--allow-auto-captions`）。

## 文字来源优先级

| 优先级 | 来源 | 可信度 | 怎么拿到 |
|---|---|---|---|
| 1 | **用户提供的官方稿/文字稿** | 取决于文件本身；工具只能确认"能解析、有/无时间轴" | `--official-text <file>`（txt / srt / vtt / json） |
| 2 | **平台官方字幕轨** | 平台提供，未经人工校对证明；覆盖整片时可跳过 ASR | `probe_media` 看 `subtitles[].kind == "official"`；`video_digest` 自动优先 |
| 3 | **本地文件的内嵌/外挂字幕轨** | 同上；`extract_subs.py` 抽出来才算 | 本地输入自动检测 |
| 4 | **平台自动字幕** | 机器识别，**不是官方稿** | 必须显式 `--allow-auto-captions` 才用 |
| 5 | **ASR** | 主力兜底；有断句但会同音字错 | `transcribe.py` / `online_transcribe.py` / `video_digest.py` |

**网页上的"官方文字稿"（新闻稿/节目官网文案）不自动抓取。** 这类内容需要 Agent 检索并核对是否对应当前视频，工具不做"搜到相似标题就当全文"的事；用户确认后可存成文件走第 1 条。

## 完整性校验：数字先于标签

`video_digest.assess_text()` 产出可复核的数字：

```json
{"kind": "platform-subtitle", "chars": 2029, "segments": 61,
 "time_aligned": true, "covered_s": 2029.0, "coverage": 1.0,
 "first_s": 0.0, "last_s": 211.0, "chars_per_second": 9.6,
 "confidence": "high", "reliable_full_text": true, "warnings": ["..."]}
```

- `coverage` = 字幕覆盖时长 / 处理范围（有 `--start/--end` 时按窗口算，不按整片）。
- `reliable_full_text` 只有同时满足「有时间轴 + 覆盖率 ≥80% + 高可信来源」才为真；**用户文件永远不为真**（工具没和视频比对过）。
- 覆盖率 <50% 会明确警告"只覆盖处理范围的 x%，不能当全文"；只有纯文本没有时间轴时警告"无法定位到秒"。
- 高可信 + 覆盖整片 → `--mode auto` 下**跳过 ASR**；否则照常转写，再把两路交给 `merge_sources.py` 互校。

## 支持的字幕格式

| 格式 | 解析器 | 备注 |
|---|---|---|
| SRT / VTT | `extract_subs.parse_cues` | BOM / CRLF / GB18030 / UTF-16 都试 |
| JSON | `parse_json_subtitles` | B 站 `{"body":[{from,to,content}]}`、YouTube json3 `events[]`、通用 list |
| TTML / DFXP | `parse_ttml_subtitles` | 只读 `<p begin end>`，不处理样式 |
| ASS / SSA | `parse_ass_subtitles` | 去 `{\\...}` 覆盖标签与 HTML 标签 |
| 纯文本 | `read_text_file` | 无时间轴；只能当全文参考 |

解析失败会明说"试过 SRT/VTT、JSON、TTML、ASS"，不猜。

## 输出里怎么体现来源

`digest.json` 的 `text_source` 块记录：`kind`（`asr` / `platform-subtitle` / `platform-auto` / `local-subtitle` / `user-file`）、数字指标、`confidence`、`reliable_full_text`、`warnings`。`summary` 分开写语音摘要 / 官方稿摘要 / 综合摘要（仅文字），并明确 `visual.available=false`——没有视觉模型就不假装理解画面。

`summary` 的每个块都带来源与可追溯的选句：`source`（`asr` / `official` 等，MD 里显示为「来源: ASR 语音转写 / 官方文字稿」）、`picked[]`（选中的句子，带原始 `s/e` 时间——只有段级文字与正文逐字可拼接时才给时间，否则为 `null`，不猜）、`coverage`（选句数 / 去重句数 / 时间跨度 / 截断数）。选句前先去掉重复与近重复句（归一化相同或相似度 ≥0.90），有时间轴时按时间分桶，避免长视频只取开头；超预算的单句截断并标 `…`。`combined.sources` 记录综合摘要用到的块；若综合摘要与语音摘要（或官方稿摘要）正文完全相同，则标 `duplicate_of`，MD 里只注明「与语音摘要同源且选句相同，不重复列出」，不再渲染一遍。逐句来源标签为 `asr` / `official`（映射见 `video_digest.SOURCE_LABELS`）。

**审核口径**：官方字幕轨也只是一份证据，不是"标准答案"；要报准确率仍需人工稿或官方登记的文本。详见 `references/08-methodology.md`。

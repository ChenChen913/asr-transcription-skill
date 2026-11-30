# 在线视频：解析、选流、按窗口取用

> 目标不是"下载视频"，而是**只取需要的那几十秒**：一段 41 分钟的节目，整片约 350 MB；两分钟 ASR 窗口只下 1–3 MB，一帧约 1 MB。
> 相关脚本：`scripts/probe_media.py`、`scripts/media_stream.py`、`scripts/online_transcribe.py`、`scripts/frame_grab.py`、`scripts/video_digest.py`。

## 三层结构

```
输入（URL / 本地路径）
  └─ adapters.registry.resolve()       平台解析：谁家的视频？交给哪个适配器？
       └─ MediaInfo（26 键统一契约）   平台、标题、时长、流、字幕、status、error...
            ├─ media_stream.fetch_audio()   只取一段音频（16 kHz 单声道 WAV）
            ├─ media_stream.fetch_frame()   只取若干帧
            └─ video_digest.main()          文字稿优先 + 抽帧 + 按需 ASR + 摘要 + QC
```

**ASR 核心不知道平台存在**：无论是 B 站还是本地 MP4，最后都是同一个 16 kHz WAV 进 `scripts/transcribe.py` 的模型与参数。

## 解析：先看清楚再动手

`registry.resolve()` 按特异度顺序试适配器：央视频 > 央视网 > 直链 > yt-dlp > 本地。每个适配器返回同构 `MediaInfo`：

```json
{
  "schema_version": 1,
  "platform": "bilibili", "platform_label": "B 站", "adapter": "ytdlp",
  "source_type": "url", "url": "...", "media_id": "BV1...",
  "title": "...", "author": "...", "published": null,
  "duration": 109.9, "thumbnail": "...",
  "formats": [...], "video_streams": [...], "audio_streams": [...],
  "subtitles": [{"kind": "official", "lang": "zh", "url": "...", "ext": "json"}],
  "login_required": false, "status": "ok", "status_label": "解析成功",
  "error": null, "warnings": [], "playlist": {"type": "ytdlp", "...": "..."},
  "official_text": null, "extra": {...}, "probed_at": "...", "probe_s": 1.2
}
```

- `status`：`ok` / `partial` / `needs_cookie` / `unsupported` / `error`；**不要只看是否抛异常**。
- `playlist`：`{"type":"hls"}` 可直接按分片取；`{"type":"ytdlp"}` 带直链或窗口下载参数；`{"type":"file"}` 本地。
- `subtitles[].kind`：`official` 平台字幕轨 / `auto` 机器字幕（不能当官方稿）。

## HLS 处理（`adapters/hls.py` + `scripts/media_stream.py`）

自研解析只覆盖标准 HLS，足够处理央视频/央视网/YouTube 的公开流；复杂 DASH 交给 ffmpeg。

| 特性 | 处理方式 |
|---|---|
| master / media 清单 | 分别解析；master 按 `--prefer-height`/`--max-height` 选 variant；有 `EXT-X-MEDIA` 音频轨时音频优先走音频轨 |
| 相对 / 绝对分片 URL | 按清单 URL `urljoin` |
| `EXT-X-MAP` 初始化段 | 前置一次请求，拼在分片前 |
| `EXT-X-BYTERANGE` | 用 HTTP Range 只取字节区间 |
| AES-128 | 取 key（带缓存）、显式 IV 或按 `EXT-X-MEDIA-SEQUENCE` 大端生成；纯 Python AES 实现，**不需要 cryptography/pycryptodome** |
| 时间轴不连续 | `EXT-X-DISCONTINUITY` 与 `EXT-X-MAP` 变化都切分连续游程（run），跨断点不拼接；断点记入分片元数据、warning 与 `timeline.discontinuity_crossed`，不静默重排 |
| 分片缺失 / 网络中断 | 成功分片按连续性分组、各自解码后按原位置放回；缺失区间在原位补静音（不把后文音频前移），返回 `timeline.incomplete` / `missing_intervals` / `issues`，单分片失败记录后继续；全失败才报错 |
| 超时 / 重试 | HTTP 层默认超时+重试；ffmpeg 网络读超时 20 s（`-rw_timeout`） |
| 大小上限 | 单窗口 ≤ 1800 s / 600 分片 / 单分片 64 MB / 窗口 512 MB；超了明确报错，不硬撑 |

DRM（Widevine/PlayReady/FairPlay）**不支持也不绕过**：检测到就说明"这是加密/付费内容，本工具不处理"。

## 取音频：精确到请求区间

`fetch_audio(info, start, end, out_wav, opts)` 返回：

```json
{"method": "hls", "requested_start": 60.0, "requested_end": 75.0,
 "covered_start": 60.0, "covered_end": 75.0,
 "segment_start": 54.0, "segment_end": 78.0,
 "segments": 2, "missing_segments": 0, "bytes": 573000,
 "wav": "...", "elapsed": 0.68, "covered": true, "warnings": []}
```

- HLS 按分片取，**分片边界天然更宽**（上例实际覆盖 54–78 s），但输出 WAV 会精确裁到请求的 [60,75)，ASR 时间戳按请求段对齐；窗口内若有分片缺失，缺失区间同样按原位置补静音，WAV 长度与请求区间一致（见下节「窗口完整性契约」）。
- 本地文件走 FFmpeg 输入侧 seek；HTTP 直链走 FFmpeg + Range；yt-dlp 平台最后才用 `--download-sections` 兜底（会真正下载该区间，成本最高）。
- 音频统一 16 kHz 单声道 WAV，与主项目所有方案共用同一份输入。

## 窗口完整性契约

窗口取音频不只返回一段 WAV，还返回「这段 WAV 里哪些秒是真音频、哪些秒是静音占位」。契约固定为：

- `covered_start` / `covered_end` 恒等于请求的 `start` / `end`，WAV 与请求区间 `[start, end)` 精确对齐；**缺失分片不会让区间缩水，只会让对应秒数变成静音**。
- `timeline` 块：`placement`（HLS 窗口恒为 `playlist`，即按清单中的位置摆放）、`reliable`（解码结果与请求区间对得上；有 `issues` 时为 `false`）、`incomplete`（存在缺失区间）、`requested`（`[start, end]`）、`missing_intervals`（缺失秒区间）、`audio_intervals`（真实音频秒区间）、`audio_seconds`（真实音频总秒数）、`missing_segments`（缺失分片数）、`discontinuity_crossed`（窗口是否跨断点）、`issues`（不可靠原因，人读文本）。
- HLS 路径顶层另给 `incomplete` / `missing_intervals` / `audio_intervals` / `audio_seconds` / `window_seconds`，以及 `missing_fragments`（前 100 条缺失分片明细，超出时 `missing_fragments_truncated=true`）。
- 非 HLS 路径（本地 / HTTP / yt-dlp）也补同样的 `timeline` 块，`placement` 记为实际取法；没有缺失时 `reliable=true`、`incomplete=false`。
- `fetch_frame` 在 HLS 下只取覆盖目标时间点的那一个分片；**该分片缺失时直接抛 `StreamError`**（不取相邻分片画面冒充），结果里带 `segment_start` / `segment_end` / `segment_count` / `missing_segments` / `missing_intervals`。窗口别处缺失只写 warning，不影响这一帧。

`qc_check.py` 对带 `timeline` 块（在线产物）的 JSON 新增两个 RED：`AUDIO WINDOW INCOMPLETE`（窗口缺音频，报缺失秒数与区间）和 `TIMELINE UNRELIABLE`（`timeline.reliable=false`，该文件时间戳不可信）。旧 JSON 没有 `timeline` 时判定与以前完全一致。

## 取帧：一帧只碰一个分片

`fetch_frame(info, ts, out_jpg, opts, width=960)`：HLS 只下载覆盖该时间点的分片（约 1 MB），直链用 Range，本地免费。窗口 TS 的 PTS 可能不从 0 开始，所以 HLS 一律**输出侧 seek**（`-i` 之后再 `-ss`）；这个坑已在 `scripts/media_stream.py` 里踩过并修好。覆盖目标时间点的分片缺失时直接拒绝（`StreamError`），不取相邻分片充数。

## 按需转写：模型只加载一次

`scripts/online_transcribe.py` 不复制 ASR 逻辑，直接 `import transcribe`：

1. `plan_windows(start, end, chunk, duration)` 把请求切成 ≤1800 s 的窗口；
2. 建一次模型（GPU 失败按原逻辑回退 CPU）；
3. 每个窗口 `fetch_audio` → `transcribe.transcribe` → 段级时间戳加窗口偏移；
4. 拼成与 `transcribe.py` 同 schema 的 JSON + MD；单窗口失败不拖垮整批，全失败才退出。

**窗口口径**：`duration` 是绝对时间轴末尾，`segments` 是原始绝对时间；另给 `window: {start, end, seconds}`。`qc_check.py` 见到 `window` 时按窗口长度算密度、<60 s 跳过密度告警，tail/gap 仍按绝对时间轴判。

**完整度与任务状态**：每个窗口的 `timeline` 会汇总到顶层 `timeline`：`coverage_ratio`（真实音频 / 请求秒数）、`audio_seconds`、`missing_intervals`、`missing_audio_s`、`missing_segments`、`windows_incomplete` / `windows_failed`、`unreliable_windows`、`reliable` / `complete`；`window` 块也带 `coverage_ratio`。产物顶层写 `task_status` + `task_reasons`（`scripts/task_status.py` 四态：`completed` / `partial` / `needs_review` / `failed`，严重度只升不降）。**写 MD 或退出码 0 都不等于 completed**。

**HLS 缺失分片与 discontinuity（v1.5 实测口径）**：`fetch_audio` 返回的 `missing_intervals` 是**原片绝对区间**，`run_windows` 直接汇总到顶层（v1.5 修正了窗口起点 > 0 时再叠加一次窗口偏移的 bug，之前顶层区间与 QC RED 的位置会偏晚 `start` 秒）。缺分片不会让后文音频前移——缺失处原位补静音，状态 `partial`，QC 报 `AUDIO WINDOW INCOMPLETE`；某个连续游程解出的时长与请求区间不符（分片损坏 / 解不出）则 `timeline.reliable=false`、状态 `needs_review`、QC 报 `TIMELINE UNRELIABLE`。`EXT-X-DISCONTINUITY` / `EXT-X-MAP` 变化处切分游程、分别解码后按播放列表位置放回，跨断点只记 warning 不改状态。用 ffmpeg 现场生成的 TS（AAC 48 kHz 单声道 → 44.1 kHz 立体声，PTS 重置）与 fMP4（换 `EXT-X-MAP`）清单实测，跨断点的音频块位置误差 ≤ 20 ms（`tests/run_media_unit.py`）；**真实在线平台的 discontinuity 清单尚未专门取样**。

## 失败与成本（实测，2026-11-30）

| 场景 | 实测 |
|---|---|
| 央视频 60–75 s 音频窗口 | 573 KB，0.68 s |
| 央视频 65 s 单帧（960×540） | 1 个分片，约 115 KB |
| B 站 20–35 s 音频窗口 | 480 KB（HTTP Range），0.76 s |
| B 站 20 s 单帧 | 约 31 KB |
| 本地 WAV 2–7 s | 0.07 s，不联网 |
| 41 分钟节目整片 | 约 350 MB（本工具不下载整片） |

失败语义：**不伪造成功**。窗口部分失败写 `failed_windows` 与 warning，**不会**让顶层 `error` 非空；任务级结论看 `task_status`（覆盖缺失 → `partial`，时间轴不可靠 → `needs_review`），只有全部窗口失败才非零退出。平台不可用按 `status` 分类；解析失败与"视频不存在"分开说。

## 常用命令

```powershell
# 只列流与分片，不下载
python scripts/media_stream.py "<URL>" --list

# 取 60–80 s 音频
python scripts/media_stream.py "<URL>" --audio out.wav --start 60 --end 80

# 转写 60–140 s（只下这段音频）
python scripts/online_transcribe.py "<URL>" --model "D:\hf-models\faster-whisper-large-v3-turbo" --out out.json --start 60 --end 140 --qc

# 抽 4 帧 + 摘要 + QC
python scripts/video_digest.py "<URL>" --out-dir digest --start 60 --end 140 --frames 4

# 把已转写好的 JSON 导出为 SRT/VTT（不重跑 ASR、不改源 JSON）
python scripts/to_subtitle.py "digest/A1.json" --format both
```

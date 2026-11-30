# 在线视频：解析、选流、按窗口取用

> 目标不是"下载视频"，而是**只取需要的那几十秒**：一段 41 分钟的节目，整片约 350 MB；两分钟 ASR 窗口只下 1–3 MB，一帧约 1 MB。
> 相关脚本：\`scripts/probe_media.py\`、\`scripts/media_stream.py\`、\`scripts/online_transcribe.py\`、\`scripts/frame_grab.py\`、\`scripts/video_digest.py\`。

## 三层结构

\`\`\`
输入（URL / 本地路径）
  └─ adapters.registry.resolve()       平台解析：谁家的视频？交给哪个适配器？
       └─ MediaInfo（26 键统一契约）   平台、标题、时长、流、字幕、status、error...
            ├─ media_stream.fetch_audio()   只取一段音频（16 kHz 单声道 WAV）
            ├─ media_stream.fetch_frame()   只取若干帧
            └─ video_digest.main()          文字稿优先 + 抽帧 + 按需 ASR + 摘要 + QC
\`\`\`

**ASR 核心不知道平台存在**：无论是 B 站还是本地 MP4，最后都是同一个 16 kHz WAV 进 \`scripts/transcribe.py\` 的模型与参数。

## 解析：先看清楚再动手

\`registry.resolve()\` 按特异度顺序试适配器：央视频 > 央视网 > 直链 > yt-dlp > 本地。每个适配器返回同构 \`MediaInfo\`：

\`\`\`json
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
\`\`\`

- \`status\`：\`ok\` / \`partial\` / \`needs_cookie\` / \`unsupported\` / \`error\`；**不要只看是否抛异常**。
- \`playlist\`：\`{"type":"hls"}\` 可直接按分片取；\`{"type":"ytdlp"}\` 带直链或窗口下载参数；\`{"type":"file"}\` 本地。
- \`subtitles[].kind\`：\`official\` 平台字幕轨 / \`auto\` 机器字幕（不能当官方稿）。

## HLS 处理（\`adapters/hls.py\` + \`scripts/media_stream.py\`）

自研解析只覆盖标准 HLS，足够处理央视频/央视网/YouTube 的公开流；复杂 DASH 交给 ffmpeg。

| 特性 | 处理方式 |
|---|---|
| master / media 清单 | 分别解析；master 按 \`--prefer-height\`/\`--max-height\` 选 variant；有 \`EXT-X-MEDIA\` 音频轨时音频优先走音频轨 |
| 相对 / 绝对分片 URL | 按清单 URL \`urljoin\` |
| \`EXT-X-MAP\` 初始化段 | 前置一次请求，拼在分片前 |
| \`EXT-X-BYTERANGE\` | 用 HTTP Range 只取字节区间 |
| AES-128 | 取 key（带缓存）、显式 IV 或按 \`EXT-X-MEDIA-SEQUENCE\` 大端生成；纯 Python AES 实现，**不需要 cryptography/pycryptodome** |
| 时间轴不连续 | \`EXT-X-DISCONTINUITY\` 记录到分片元数据与 warning，不静默重排 |
| 分片缺失 / 网络中断 | 单分片失败记 \`missing_segments\`，保留已取到的部分并写 warning；全失败才报错 |
| 超时 / 重试 | HTTP 层默认超时+重试；ffmpeg 网络读超时 20 s（\`-rw_timeout\`） |
| 大小上限 | 单窗口 ≤ 1800 s / 600 分片 / 单分片 64 MB / 窗口 512 MB；超了明确报错，不硬撑 |

DRM（Widevine/PlayReady/FairPlay）**不支持也不绕过**：检测到就说明"这是加密/付费内容，本工具不处理"。

## 取音频：精确到请求区间

\`fetch_audio(info, start, end, out_wav, opts)\` 返回：

\`\`\`json
{"method": "hls", "requested_start": 60.0, "requested_end": 75.0,
 "covered_start": 60.0, "covered_end": 75.0,
 "segment_start": 54.0, "segment_end": 78.0,
 "segments": 2, "missing_segments": 0, "bytes": 573000,
 "wav": "...", "elapsed": 0.68, "covered": true, "warnings": []}
\`\`\`

- HLS 按分片取，**分片边界天然更宽**（上例实际覆盖 54–78 s），但输出 WAV 会精确裁到请求的 [60,75)，ASR 时间戳按请求段对齐。
- 本地文件走 FFmpeg 输入侧 seek；HTTP 直链走 FFmpeg + Range；yt-dlp 平台最后才用 \`--download-sections\` 兜底（会真正下载该区间，成本最高）。
- 音频统一 16 kHz 单声道 WAV，与主项目所有方案共用同一份输入。

## 取帧：一帧只碰一个分片

\`fetch_frame(info, ts, out_jpg, opts, width=960)\`：HLS 只下载覆盖该时间点的分片（约 1 MB），直链用 Range，本地免费。窗口 TS 的 PTS 可能不从 0 开始，所以 HLS 一律**输出侧 seek**（\`-i\` 之后再 \`-ss\`）；这个坑已在 \`scripts/media_stream.py\` 里踩过并修好。

## 按需转写：模型只加载一次

\`scripts/online_transcribe.py\` 不复制 ASR 逻辑，直接 \`import transcribe\`：

1. \`plan_windows(start, end, chunk, duration)\` 把请求切成 ≤1800 s 的窗口；
2. 建一次模型（GPU 失败按原逻辑回退 CPU）；
3. 每个窗口 \`fetch_audio\` → \`transcribe.transcribe\` → 段级时间戳加窗口偏移；
4. 拼成与 \`transcribe.py\` 同 schema 的 JSON + MD；单窗口失败不拖垮整批，全失败才退出。

**窗口口径**：\`duration\` 是绝对时间轴末尾，\`segments\` 是原始绝对时间；另给 \`window: {start, end, seconds}\`。\`qc_check.py\` 见到 \`window\` 时按窗口长度算密度、<60 s 跳过密度告警，tail/gap 仍按绝对时间轴判。

## 失败与成本（实测，2026-11-30）

| 场景 | 实测 |
|---|---|
| 央视频 60–75 s 音频窗口 | 573 KB，0.68 s |
| 央视频 65 s 单帧（960×540） | 1 个分片，约 115 KB |
| B 站 20–35 s 音频窗口 | 480 KB（HTTP Range），0.76 s |
| B 站 20 s 单帧 | 约 31 KB |
| 本地 WAV 2–7 s | 0.07 s，不联网 |
| 41 分钟节目整片 | 约 350 MB（本工具不下载整片） |

失败语义：**不伪造成功**。窗口部分失败写 \`failed_windows\` 与 warning；平台不可用按 \`status\` 分类；解析失败与"视频不存在"分开说。

## 常用命令

\`\`\`powershell
# 只列流与分片，不下载
python scripts/media_stream.py "<URL>" --list

# 取 60–80 s 音频
python scripts/media_stream.py "<URL>" --audio out.wav --start 60 --end 80

# 转写 60–140 s（只下这段音频）
python scripts/online_transcribe.py "<URL>" --model "D:\hf-models\faster-whisper-large-v3-turbo" --out out.json --start 60 --end 140 --qc

# 抽 4 帧 + 摘要 + QC
python scripts/video_digest.py "<URL>" --out-dir digest --start 60 --end 140 --frames 4
\`\`\`

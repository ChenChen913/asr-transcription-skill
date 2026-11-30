# 平台解析支持矩阵（实测分级，不按"听说过"算）

> 最后实测：2026-11-30，Windows 11，Python 3.13，yt-dlp `2026.07.23.234303`，本机可访问国际网络（系统代理）。换机器或换日期都要重测，不要照抄。
> 复测命令：`python scripts/probe_media.py <URL> --json`，见本文末「自己怎么复测」。

## 先分清四种"支持"

| 说法 | 含义 | 证据要求 |
|---|---|---|
| **已验证** | 解析 → 元数据 → 可播放流 → 至少取到音频/画面 | 本条矩阵里有真实 URL、时长、流格式、抓取字节数 |
| **部分支持** | 能拿到媒体，但标题/时长等元数据缺失，或只有单一低清晰度 | 明确写出缺什么 |
| **需登录 / Cookie** | 平台要求登录态或风控 Cookie，**没有就明确报 needs-cookie** | 保存平台返回的错误摘要（已脱敏） |
| **不支持 / 手动导入** | 没有公开可解析的播放地址，或没有可靠开源实现 | 给出录屏/手动下载后的本地导入路径 |

**解析失败 ≠ 视频不存在。** 输出里的 `status` 就是给这句话用的：`needs_cookie`、`unsupported`、`error` 各自有中文标签，不要混成"视频没了"。

## P0 平台

| 平台 | 状态 | 适配器 | 实测证据（2026-11-30） | 限制与备注 |
|---|---|---|---|---|
| **央视频** | ✅ 已验证 | `yangshipin_adapter`（专用，不走 yt-dlp） | `https://www.yspapp.cn/6Ifc` → 《新闻周刊》20261128，2511.12 s，1080p HLS，243 个分片；窗口取音频、抽帧与在线窗口 ASR（60–75 s，QC OK）均真跑成功 | 短链 `yspapp.cn/<code>` 与 `m.yangshipin.cn/video?vid=...` 都支持。依赖 `playvinfo` 接口与 `cKey` 签名常量，平台改版会失效；只处理免登录公开内容 |
| **B 站** | ✅ 已验证 | `ytdlp_adapter` | `https://www.bilibili.com/video/BV1Xf1xzoEiG`，109.9 s，15 个格式，无字幕轨（画面有硬字幕），免 Cookie；在线窗口取音频 + ASR（5–25 s，QC OK）与抽帧（10 s，960×540）均真跑 | 高码率 / CC 字幕常要求登录 → `--cookies-from-browser edge`；直链 m4s 支持 HTTP Range 只取窗口 |
| **微博** | ✅ 已验证 | `ytdlp_adapter`（短链由 `registry.expand_shortlink` 先展开） | `https://weibo.com/7827771738/N4xlMvjhI`，918 s，4 个格式，无字幕，免 Cookie；短链 `http://t.cn/AXTFSfE2` → `weibo.com/tv/show/1034:5370664362901526`（20 s）跟随后直接可读，15 s 英文窗口 ASR 0.64 s / 252 字 | 单条微博视频；长文/多视频页需要挑目标条目。`t.cn`、`passport.weibo.com/visitor/...?url=` 两种包装都能解开 |
| **央视网** | ✅ 已验证 | `cctv_adapter`（yt-dlp CCTV extractor 优先，`vdn` native 备用） | `https://tv.cctv.com/2026/11/29/VIDE1cPHSJNS645j4aqWoYnP261129.shtml`，5572.8 s，仅 1 条 460p HLS，无字幕 | **与央视频是两个平台**，别把 ysp 的专用解析套到 tv.cctv.com；清晰度普遍偏低 |
| **抖音** | ⚠️ 需 Cookie | `ytdlp_adapter` | yt-dlp 报 `Fresh cookies (not necessarily logged in) are needed`；页面本身可访问 | 先用浏览器登录一次再 `--cookies-from-browser`；没有 Cookie 时按"需登录"处理，不要猜 |
| **快手** | ❌ 不支持 | 无 | yt-dlp 内置 1751 个 extractor 中没有 kuaishou/kwai；首页只返回 63 B 反爬壳 | 录屏或手动下载后按本地文件处理；`probe_media` 会给中文手动导入提示 |
| **微信视频号** | ❌ 不支持 | 无 | 无 yt-dlp extractor；`weixin.qq.com/sph/<id>` → `channels.weixin.qq.com/finder-preview` 只返回预览壳，视频流经 `WeixinJSBridge` 在微信内部下发 | 两条可行路：① 微信里保存视频 → 本地文件模式；② 用 `wx_channels_download`（本地代理 + 给微信 PC 端注入下载按钮 + WASM 解密，需管理员权限）导出 mp4 再转录。**本项目不做代理注入/抓包**：那要求微信客户端常驻与根证书安装，超出零依赖 Python 工具的边界 |

## P1 平台

| 平台 | 状态 | 实测证据 | 限制与备注 |
|---|---|---|---|
| **YouTube** | ✅ 已验证（本机需代理） | `https://www.youtube.com/watch?v=dQw4w9WgXcQ`，213 s，49 个格式，多语言字幕轨 | 代理只被 python/yt-dlp 继承，浏览器/curl 直连不通不代表 yt-dlp 不通；部分视频报 bot check，需要 Cookie |
| **腾讯视频** | ⚠️ 部分支持 | `v.qq.com` 视频能拿到 8 条 720p mp4 直链，但**标题是占位符**（`vqq-video video #...`）、**时长 null** | 只能当"能播"，不能当"元数据可用"；输出 `status=partial` 并写 warning |
| **小红书** | ❌ 失败 | yt-dlp 报 `No video formats found!`，疑需登录态 + `xsec_token` | 不伪造成功；需要用户提供 Cookie 后重测 |
| **西瓜视频** | ⚠️ 需 Cookie | yt-dlp 报需要 Cookie | `--cookies-from-browser` |
| **优酷** | ⚠️ 需 Cookie | yt-dlp 报 `-6004` 风控 | 同上 |
| **爱奇艺** | ❌ 失败 | yt-dlp 报 `Can't find any video`（站方改版/反爬） | 等 yt-dlp 上游修复；不自己写反爬 |
| **Vimeo** | ⚠️ 需 Cookie | extractor 强制登录 | 公开 Embed 视频另说，未验证 |
| **直链 / 本地** | ✅ 已验证 | `.m3u8` / `.mpd` / 常见容器 / 本地文件 | HLS 走自研解析；MPD 交给 ffmpeg（`status=partial`，不自研 DASH） |

## 回归记录（只记真实网络测试，mock 不算）

矩阵是结论，这一节是证据账本：每做一次真实链接测试就追加一行。**单元测试 / 假 HTTP / mock 适配器的结果不进这张表**，它们只证明代码路径，不证明平台可用。

| 日期 | 平台 | 标识（脱敏） | 需要 Cookie | 已验证到什么 | 未验证 / 限制 |
|---|---|---|---|---|---|
| 2026-11-30 | 央视频 | `yspapp.cn/6Ifc` | 否 | 元数据（2511.12 s、1080p HLS、243 分片）、窗口取音频、抽帧 | 在线窗口 ASR 未真跑（同日复测行已补上）；cKey 签名常量硬编码，平台改版即失效 |
| 2026-11-30 | B 站 | `BV1Xf1xzoEiG` | 否 | 元数据（109.9 s、15 个格式）；确认无字幕轨（画面有硬字幕）；在线窗口取音频 + ASR（5–25 s，20 s 音频，1 段 / 56 字，QC OK，task_status=completed） | 抽帧未真跑（同日复测行已补上）；高码率与 CC 字幕要登录 |
| 2026-11-30 | 微博 | `weibo.com/7827771738/N4xlMvjhI` | 否 | 元数据（918 s、4 个格式）；确认无字幕 | 取音频 / 抽帧 / ASR 未真跑 |
| 2026-11-30 | 央视网 | `tv.cctv.com/.../VIDE1cPHSJNS645j4aqWoYnP261129.shtml` | 否 | 元数据（5572.8 s、仅 1 条 460p HLS）；确认无字幕 | 取音频 / 抽帧 / ASR 未真跑；清晰度低 |
| 2026-11-30 | 抖音 | 测试条目 URL 未归档 | 是 | 未取得元数据：yt-dlp 明确报 `Fresh cookies ... are needed` | 需登录后用 `--cookies-from-browser` 重测；不猜结果 |
| 2026-11-30 | 快手 | 首页 + 单条（未归档） | - | 不支持：yt-dlp 无 kuaishou extractor；首页只返回 63 B 反爬壳 | 录屏 / 手动下载后按本地文件处理 |
| 2026-11-30 | 微博（短链） | `t.cn/AXTFSfE2` → `weibo.com/tv/show/1034:5370664362901526` | 否 | 短链展开后元数据（20 s）+ 15 s 窗口取音频 + ASR（0.64 s / 252 字，英文） | 证明 `expand_shortlink` 有效；长片未测 |
| 2026-11-30 | 微信视频号 | `weixin.qq.com/sph/AxTOHJFa29`（未归档完整 id） | - | 确认：跳转 `channels.weixin.qq.com/finder-preview`，yt-dlp 报 `Unsupported URL`，页面无直链 | 只能手动保存或用 `wx_channels_download`；不做注入 |
| 2026-11-30 | YouTube | `youtube.com/watch?v=dQw4w9WgXcQ` | 否（本机走代理） | 元数据（213 s、49 个格式）、多语言字幕轨 | 取音频 / 抽帧 / ASR 未真跑；部分视频 bot check 要 Cookie |
| 2026-11-30 | 腾讯视频 | `v.qq.com`（单条未归档） | 否 | 8 条 720p mp4 直链（只能算“能播”） | 标题是占位符、duration 为 null → 只能 `partial`，元数据不可用 |
| 2026-11-30 | 小红书 | 单条（未归档） | 未定 | yt-dlp 报 `No video formats found!` | 疑需登录 + xsec_token；不伪造成功 |
| 2026-11-30 | 西瓜视频 | 单条（未归档） | 是 | yt-dlp 明确要求 Cookie | 需 `--cookies-from-browser` 重测 |
| 2026-11-30 | 优酷 | 单条（未归档） | 是 | yt-dlp 报 `-6004` 风控 | 同上 |
| 2026-11-30 | 爱奇艺 | 单条（未归档） | 未定 | yt-dlp 报 `Can't find any video`（站方改版 / 反爬） | 等上游修复，不自己写反爬 |
| 2026-11-30 | Vimeo | 单条（未归档） | 是 | extractor 强制登录 | 公开 Embed 另说，未验证 |
| 2026-11-30 | 直链 / 本地 | 本地文件与 `.m3u8` | 否 | 本地全链路（转写 / 字幕轨 / OCR / 批量）已在 Windows + NVIDIA 实测 | 在线直链窗口取流未单独归档；MPD 交给 ffmpeg（`status=partial`） |
| 2026-11-30 | B 站（复测） | `BV1Xf1xzoEiG` | 否 | 在线窗口 ASR（5–25 s，20 s 音频，1 段 / 56 字，QC OK，task_status=completed）+ 抽帧（10 s，960×540，69.6 KB） | 高码率与 CC 字幕要登录；长片窗口未复测 |
| 2026-11-30 | 央视频（复测） | `yspapp.cn/6Ifc` | 否 | 在线窗口 ASR（60–75 s，15 s 音频，1 段 / 76 字，QC OK，task_status=completed）+ 抽帧（60 s，HLS 分片 54–66 s，960×540，116.7 KB） | 高码率 / 其他节目未复测；cKey 签名常量硬编码，平台改版即失效 |

记录纪律：

- **只记真实测试。** 单元测试、mock HTTP、假 ffmpeg 一律标「离线」，不写进上表，也不据此宣称平台可用。
- **URL 识别 ≠ 可下载。** 适配器认领一个 URL 只说明“认得这个域名”；只有 `probe_media.py` 返回可用流、并真的取到音频或画面，才算通过。只认领未取流的标「已识别·未取流」。
- **脱敏。** 带签名 / token / `xsec_token` 的链接只留 host + 视频 id，查询串整段丢弃；Cookie 文件路径、Cookie 内容、`cKey` 明文、`signature` 不写进本表、日志、报告或 git。
- **状态五档**：已真实验证 / 需 Cookie / 部分可用 / 暂不支持 / 尚未测试。文档与 README 用同一套词。
- **重测不改旧账**：结论变化时更新矩阵行，并在本表**追加**新行，保留旧记录和日期。

## 通用约束（所有平台）

- **不绕过 DRM / 付费权限**：Widevine / PlayReady / FairPlay 一律明确拒绝，只处理标准 HLS AES-128 与公开直链。判定"能不能合法拿到"是用户的事，工具只负责"拿不到就说拿不到"。
- **Cookie 不落日志**：`--cookies` 只传文件路径；错误摘要经 `base.redact()` 打码；输出 JSON 不保存带签名的完整媒体 URL（只存 host/格式）。
- **统一接口**：每个适配器只负责填 `adapters/base.py` 的 26 键 `MediaInfo`，ASR 核心不知道平台存在。
- **失败隔离**：一个平台适配器抛异常不会影响其他平台；`resolve()` 返回首个可用结果，`resolve_all()` 用于诊断。

## 自己怎么复测

```powershell
# 1) 单条：打印平台、标题、时长、流、字幕、状态
python scripts/probe_media.py "https://www.bilibili.com/video/BV1Xf1xzoEiG"

# 2) 目录：15 个平台各自适配器与备注
python scripts/probe_media.py --list-platforms

# 3) 诊断：所有候选适配器都试一遍（不会写文件）
python scripts/probe_media.py "<URL>" --all --json

# 4) 交叉验证 yt-dlp 原始行为（不经本项目封装）
yt-dlp -J "<URL>" | python -c "import json,sys; d=json.load(sys.stdin); print(d.get('title'), d.get('duration'), len(d.get('formats') or []))"
```

复测后把日期、版本、URL、时长、状态写回本表；**没有真跑过的平台不要标已验证**。

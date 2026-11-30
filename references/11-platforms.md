# 平台解析支持矩阵（实测分级，不按"听说过"算）

> 最后实测：2026-11-30，Windows 11，Python 3.13，yt-dlp \`2026.07.23.234303\`，本机可访问国际网络（系统代理）。换机器或换日期都要重测，不要照抄。
> 复测命令：\`python scripts/probe_media.py <URL> --json\`，见本文末「自己怎么复测」。

## 先分清四种"支持"

| 说法 | 含义 | 证据要求 |
|---|---|---|
| **已验证** | 解析 → 元数据 → 可播放流 → 至少取到音频/画面 | 本条矩阵里有真实 URL、时长、流格式、抓取字节数 |
| **部分支持** | 能拿到媒体，但标题/时长等元数据缺失，或只有单一低清晰度 | 明确写出缺什么 |
| **需登录 / Cookie** | 平台要求登录态或风控 Cookie，**没有就明确报 needs-cookie** | 保存平台返回的错误摘要（已脱敏） |
| **不支持 / 手动导入** | 没有公开可解析的播放地址，或没有可靠开源实现 | 给出录屏/手动下载后的本地导入路径 |

**解析失败 ≠ 视频不存在。** 输出里的 \`status\` 就是给这句话用的：\`needs_cookie\`、\`unsupported\`、\`error\` 各自有中文标签，不要混成"视频没了"。

## P0 平台

| 平台 | 状态 | 适配器 | 实测证据（2026-11-30） | 限制与备注 |
|---|---|---|---|---|
| **央视频** | ✅ 已验证 | \`yangshipin_adapter\`（专用，不走 yt-dlp） | \`https://www.yspapp.cn/6Ifc\` → 《新闻周刊》20261128，2511.12 s，1080p HLS，243 个分片；窗口取音频与抽帧均成功 | 短链 \`yspapp.cn/<code>\` 与 \`m.yangshipin.cn/video?vid=...\` 都支持。依赖 \`playvinfo\` 接口与 \`cKey\` 签名常量，平台改版会失效；只处理免登录公开内容 |
| **B 站** | ✅ 已验证 | \`ytdlp_adapter\` | \`https://www.bilibili.com/video/BV1Xf1xzoEiG\`，109.9 s，15 个格式，无字幕，免 Cookie | 高码率 / CC 字幕常要求登录 → \`--cookies-from-browser edge\`；直链 m4s 支持 HTTP Range 只取窗口 |
| **微博** | ✅ 已验证 | \`ytdlp_adapter\` | \`https://weibo.com/7827771738/N4xlMvjhI\`，918 s，4 个格式，无字幕，免 Cookie | 单条微博视频；长文/多视频页需要挑目标条目 |
| **央视网** | ✅ 已验证 | \`cctv_adapter\`（yt-dlp CCTV extractor 优先，\`vdn\` native 备用） | \`https://tv.cctv.com/2026/11/29/VIDE1cPHSJNS645j4aqWoYnP261129.shtml\`，5572.8 s，仅 1 条 460p HLS，无字幕 | **与央视频是两个平台**，别把 ysp 的专用解析套到 tv.cctv.com；清晰度普遍偏低 |
| **抖音** | ⚠️ 需 Cookie | \`ytdlp_adapter\` | yt-dlp 报 \`Fresh cookies (not necessarily logged in) are needed\`；页面本身可访问 | 先用浏览器登录一次再 \`--cookies-from-browser\`；没有 Cookie 时按"需登录"处理，不要猜 |
| **快手** | ❌ 不支持 | 无 | yt-dlp 内置 1751 个 extractor 中没有 kuaishou/kwai；首页只返回 63 B 反爬壳 | 录屏或手动下载后按本地文件处理；\`probe_media\` 会给中文手动导入提示 |
| **微信视频号** | ❌ 不支持 | 无 | 无 yt-dlp extractor，页面不暴露公开播放地址 | 电脑端/手机端录屏，或保存后按本地文件处理。**不做浏览器注入/抓包** |

## P1 平台

| 平台 | 状态 | 实测证据 | 限制与备注 |
|---|---|---|---|
| **YouTube** | ✅ 已验证（本机需代理） | \`https://www.youtube.com/watch?v=dQw4w9WgXcQ\`，213 s，49 个格式，多语言字幕轨 | 代理只被 python/yt-dlp 继承，浏览器/curl 直连不通不代表 yt-dlp 不通；部分视频报 bot check，需要 Cookie |
| **腾讯视频** | ⚠️ 部分支持 | \`v.qq.com\` 视频能拿到 8 条 720p mp4 直链，但**标题是占位符**（\`vqq-video video #...\`）、**时长 null** | 只能当"能播"，不能当"元数据可用"；输出 \`status=partial\` 并写 warning |
| **小红书** | ❌ 失败 | yt-dlp 报 \`No video formats found!\`，疑需登录态 + \`xsec_token\` | 不伪造成功；需要用户提供 Cookie 后重测 |
| **西瓜视频** | ⚠️ 需 Cookie | yt-dlp 报需要 Cookie | \`--cookies-from-browser\` |
| **优酷** | ⚠️ 需 Cookie | yt-dlp 报 \`-6004\` 风控 | 同上 |
| **爱奇艺** | ❌ 失败 | yt-dlp 报 \`Can't find any video\`（站方改版/反爬） | 等 yt-dlp 上游修复；不自己写反爬 |
| **Vimeo** | ⚠️ 需 Cookie | extractor 强制登录 | 公开 Embed 视频另说，未验证 |
| **直链 / 本地** | ✅ 已验证 | \`.m3u8\` / \`.mpd\` / 常见容器 / 本地文件 | HLS 走自研解析；MPD 交给 ffmpeg（\`status=partial\`，不自研 DASH） |

## 通用约束（所有平台）

- **不绕过 DRM / 付费权限**：Widevine / PlayReady / FairPlay 一律明确拒绝，只处理标准 HLS AES-128 与公开直链。判定"能不能合法拿到"是用户的事，工具只负责"拿不到就说拿不到"。
- **Cookie 不落日志**：\`--cookies\` 只传文件路径；错误摘要经 \`base.redact()\` 打码；输出 JSON 不保存带签名的完整媒体 URL（只存 host/格式）。
- **统一接口**：每个适配器只负责填 \`adapters/base.py\` 的 26 键 \`MediaInfo\`，ASR 核心不知道平台存在。
- **失败隔离**：一个平台适配器抛异常不会影响其他平台；\`resolve()\` 返回首个可用结果，\`resolve_all()\` 用于诊断。

## 自己怎么复测

\`\`\`powershell
# 1) 单条：打印平台、标题、时长、流、字幕、状态
python scripts/probe_media.py "https://www.bilibili.com/video/BV1Xf1xzoEiG"

# 2) 目录：15 个平台各自适配器与备注
python scripts/probe_media.py --list-platforms

# 3) 诊断：所有候选适配器都试一遍（不会写文件）
python scripts/probe_media.py "<URL>" --all --json

# 4) 交叉验证 yt-dlp 原始行为（不经本项目封装）
yt-dlp -J "<URL>" | python -c "import json,sys; d=json.load(sys.stdin); print(d.get('title'), d.get('duration'), len(d.get('formats') or []))"
\`\`\`

复测后把日期、版本、URL、时长、状态写回本表；**没有真跑过的平台不要标已验证**。

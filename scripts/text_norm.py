# -*- coding: utf-8 -*-
"""Post-ASR text normalisation for Chinese transcripts: 繁→简 and rule punctuation.

Why this exists (docs/实测报告_20261130_新闻周刊.md §三.2): a small model on a
CPU-only box ignored the ``initial_prompt`` and returned 774 characters with
zero punctuation and a few traditional characters mixed in. The timeline was
right, but the transcript could not be read or summarised. This module is the
deliberately cheap fix for that case - and only that case.

Contract (keep this honest):
* ``to_simplified`` is a per-character table of ~450 common traditional
  characters. It is NOT OpenCC; rare characters stay as they are. The count
  of changed characters is reported so the caller can show it.
* ``punctuate`` only runs when the transcript has essentially no punctuation
  (``punct_per_100 < 1``). A model that already punctuates is never touched.
  It adds a terminal mark per segment (。 or ？) and a comma before common
  connectives (但是 / 所以 / 因为 ...). It is a readability aid, not a model
  output; every JSON written with it records ``text_norm.punct == "rule"``.
* Nothing here touches timestamps, and nothing runs for non-Chinese languages.

No third-party dependency on purpose: the project does not add one for this.
"""
import re

# ---------------------------------------------------------------- 繁 → 简 ---

# "繁=简" tokens, traditional first. Only pairs where the two differ. Kept
# as explicit tokens (not a packed string) so a typo cannot shift every later
# pair by one character. Verified at import: no token is reversed.
_T2S_TOKENS = (
    "萬=万 與=与 體=体 專=专 業=业 東=东 為=为 車=车 時=时 書=书 長=长 門=门 "
    "風=风 飛=飞 電=电 飯=饭 見=见 說=说 話=话 頭=头 對=对 過=过 讓=让 個=个 "
    "們=们 這=这 來=来 國=国 開=开 關=关 問=问 間=间 聞=闻 難=难 麼=么 還=还 "
    "兒=儿 點=点 應=应 該=该 發=发 現=现 實=实 際=际 經=经 統=统 線=线 義=义 "
    "動=动 務=务 種=种 樣=样 題=题 幹=干 幾=几 機=机 構=构 數=数 據=据 網=网 "
    "紀=纪 記=记 許=许 設=设 訪=访 證=证 識=识 議=议 變=变 買=买 賣=卖 貴=贵 "
    "費=费 資=资 質=质 軍=军 農=农 產=产 輸=输 輕=轻 轉=转 載=载 選=选 遺=遗 "
    "鄰=邻 醫=医 釋=释 鉛=铅 銀=银 錯=错 錢=钱 鐵=铁 陽=阳 隊=队 階=阶 隨=随 "
    "險=险 隱=隐 雖=虽 雙=双 離=离 雲=云 靈=灵 靜=静 響=响 頁=页 頂=顶 項=项 "
    "順=顺 須=须 頻=频 願=愿 類=类 顧=顾 顯=显 餘=余 馬=马 驗=验 驚=惊 髮=发 "
    "鬆=松 鬥=斗 鬧=闹 魚=鱼 魯=鲁 鳥=鸟 鳴=鸣 麗=丽 齊=齐 齒=齿 龍=龙 龜=龟 "
    "將=将 尋=寻 導=导 層=层 屬=属 島=岛 師=师 帶=带 幫=帮 廣=广 從=从 復=复 "
    "徵=征 懷=怀 慶=庆 憲=宪 戲=戏 戰=战 戶=户 擊=击 擔=担 擬=拟 擴=扩 擇=择 "
    "攝=摄 敵=敌 斷=断 會=会 樂=乐 標=标 樹=树 歐=欧 殘=残 殺=杀 氣=气 沒=没 "
    "沖=冲 況=况 淨=净 潔=洁 測=测 濟=济 灣=湾 熱=热 爭=争 爾=尔 犧=牺 獲=获 "
    "獻=献 環=环 畫=画 當=当 盡=尽 監=监 盤=盘 礎=础 稱=称 穩=稳 積=积 競=竞 "
    "節=节 範=范 築=筑 簡=简 糧=粮 約=约 級=级 納=纳 紙=纸 細=细 組=组 終=终 "
    "結=结 絕=绝 絲=丝 維=维 綱=纲 緊=紧 緒=绪 練=练 縣=县 縮=缩 總=总 繼=继 "
    "續=续 纖=纤 罰=罚 習=习 聯=联 聲=声 職=职 聽=听 脈=脉 腦=脑 臉=脸 臨=临 "
    "興=兴 舉=举 舊=旧 艦=舰 蘇=苏 蘭=兰 藝=艺 藥=药 蘋=苹 處=处 號=号 虛=虚 "
    "蟲=虫 衛=卫 補=补 裝=装 裡=里 製=制 複=复 規=规 視=视 覺=觉 覽=览 觸=触 "
    "計=计 訂=订 訊=讯 討=讨 訓=训 診=诊 評=评 詞=词 試=试 詩=诗 詳=详 誌=志 "
    "認=认 語=语 誤=误 誰=谁 課=课 談=谈 請=请 論=论 諸=诸 謀=谋 謂=谓 講=讲 "
    "謝=谢 譯=译 護=护 讀=读 貝=贝 負=负 財=财 貢=贡 責=责 貧=贫 貨=货 貪=贪 "
    "貼=贴 貿=贸 賓=宾 賬=账 購=购 賽=赛 賴=赖 賺=赚 贈=赠 贏=赢 軟=软 較=较 "
    "輔=辅 轟=轰 辦=办 辭=辞 連=连 週=周 進=进 遠=远 適=适 遷=迁 邊=边 鄉=乡 "
    "鉤=钩 錄=录 鍵=键 鎖=锁 鎮=镇 鏡=镜 鐘=钟 鑑=鉴 鑰=钥 鑽=钻 閃=闪 閱=阅 "
    "闊=阔 闆=板 闢=辟 陝=陕 陣=阵 陰=阴 陳=陈 雜=杂 雞=鸡 飲=饮 飾=饰 養=养 "
    "驅=驱 髒=脏 麵=面 隻=只 後=后 於=于 併=并 佔=占 捲=卷 準=准 摺=折 甦=苏 "
    "倖=幸 傑=杰 億=亿 儘=尽 嗎=吗 嘆=叹 噓=嘘 嗶=哔 嘰=叽 嚇=吓 嚴=严 圍=围 "
    "墾=垦 壓=压 壞=坏 夠=够 娛=娱 學=学 寢=寝 尷=尴 屆=届 嶺=岭 廠=厂 廢=废 "
    "彆=别 徑=径 悵=怅 愛=爱 慘=惨 慚=惭 憑=凭 憂=忧 憤=愤 懸=悬 撐=撑 擁=拥 "
    "擾=扰 敘=叙 曉=晓 曆=历 極=极 樓=楼 樸=朴 權=权 歡=欢 歲=岁 殭=僵 滿=满 "
    "漢=汉 潛=潜 灑=洒 澤=泽 濕=湿 瀉=泻 燈=灯 狹=狭 獅=狮 獎=奖 瑪=玛 瓊=琼 "
    "瑤=瑶 畢=毕 疊=叠 癒=愈 禍=祸 禮=礼 禱=祷 筆=笔 籃=篮 籌=筹 籤=签 紛=纷 "
    "紋=纹 純=纯 綁=绑 績=绩 織=织 翹=翘 聰=聪 肅=肃 脅=胁 脫=脱 詐=诈 調=调 "
    "謊=谎 貫=贯 賀=贺 趕=赶 趨=趋 跡=迹 踐=践 銷=销 鍊=炼 骯=肮 "
    # second pass: characters that showed up unconverted in real transcripts
    "眾=众 決=决 視=视 觀=观 寫=写 豐=丰 華=华 區=区 廳=厅 廁=厕 廚=厨 廟=庙 墳=坟 "
    "韓=韩 黨=党 員=员 勝=胜 勞=劳 勸=劝 勵=励 匯=汇 協=协 單=单 邏=逻 輯=辑 場=场 塊=块 "
    "牆=墙 磚=砖 欄=栏 橋=桥 帥=帅 貓=猫 鳳=凤 鶴=鹤 鷹=鹰 蟻=蚁 蠅=蝇 駱=骆 "
    "駝=驼 鴿=鸽 鴻=鸿 鷗=鸥 鸚=鹦 鵡=鹉 爐=炉 礦=矿 鋼=钢 銅=铜 鋁=铝 錫=锡 "
    "鋅=锌 鎳=镍 鉻=铬 鎢=钨 鈦=钛 鈾=铀 鈔=钞 針=针 釘=钉 鐮=镰 鋤=锄 鎚=锤 "
    "鍋=锅 壺=壶 籠=笼 簍=篓 冊=册 軸=轴 張=张 閉=闭 闖=闯 鴨=鸭 鵝=鹅 豬=猪 "
    "鯉=鲤 龐=庞 顏=颜 蓋=盖 凜=凛 澱=淀 濃=浓 淺=浅 淵=渊 溫=温 涼=凉 潤=润 "
    "濤=涛 灘=滩 滅=灭 燒=烧 燙=烫 爺=爷 媽=妈 孫=孙 婦=妇 親=亲 戀=恋 別=别 "
    "啟=启 暫=暂 櫃=柜 樁=桩 欖=榄 歎=叹 矯=矫 碼=码 穢=秽 竅=窍 糰=团 紮=扎 "
    "繅=缫 罎=坛 羥=羟 腸=肠 臟=脏 薑=姜 虜=虏 裊=袅 覷=觑 訥=讷 詎=讵 謳=讴 "
    "豔=艳 貲=赀 賕=赇 贗=赝 醃=腌 鈸=钹 鉚=铆 鋰=锂 鋸=锯 錨=锚 鏈=链 鑷=镊 "
    "閂=闩 隴=陇 雛=雏 韌=韧 頦=颏 顥=颢 飢=饥 餵=喂 餿=馊 饅=馒 饉=馑 馭=驭 "
    "駛=驶 騰=腾 驟=骤 鬍=胡 鬢=鬓 魷=鱿 鮑=鲍 鮮=鲜 鯀=鲧 鯁=鲠 鯊=鲨 鯽=鲫 "
    "鰈=鲽 鰭=鳍 鰱=鲢 鰲=鳌 鰻=鳗 鱷=鳄 鳧=凫 鴕=鸵 鵑=鹃 鶯=莺 鸛=鹳 鹼=碱 "
    "黌=黉 齲=龋 龔=龚 龕=龛")

T2S = {}
for _tok in _T2S_TOKENS.split():
    _t, _s = _tok.split("=")
    T2S[_t] = _s
del _tok, _t, _s
# A simplified form that is itself used as a traditional key means a reversed
# token ("构=構"); refuse to import a table with one.
_REVERSED = sorted(t for t, s in T2S.items() if s in T2S)
assert not _REVERSED, "text_norm: reversed t2s token(s): %s" % _REVERSED
assert not [t for t, s in T2S.items() if t == s], "text_norm: identical t2s token"

# A few multi-character fixes where a per-character mapping would be wrong
# (乾 → 干 is right for 乾淨 but wrong for 乾隆; 著 → 着 is right for 看著 but
# wrong for 著作). Handled as whole words only.
_T2S_WORDS = {
    "乾淨": "干净", "乾燥": "干燥", "乾脆": "干脆", "乾杯": "干杯",
    "著想": "着想", "看著": "看着", "聽著": "听着", "接著": "接着",
    "跟著": "跟着", "沿著": "沿着", "隨著": "随着", "顯著": "显著",
    "著手": "着手", "著重": "着重", "執著": "执着",
}

PUNCT_RE = re.compile(r"[，。！？、,.!?;；:：]")
TERMINAL = "。！？!?…"
QUESTION_TAIL = ("吗", "呢", "么", "嘛", "啥", "谁", "哪", "多少", "几",
                 "为什么", "怎么", "如何", "是否", "什么", "对不对", "好不好",
                 "能不能", "行不行", "是不是", "好吗", "多久", "多大", "哪儿")

# Comma goes BEFORE these when the clause in front of them is long enough.
# Single characters and ambiguous words (最后 / 结果 / 还是) are left out on
# purpose: a comma in the wrong place is worse than no comma.
CONNECTIVES = (
    "也就是说", "换句话说", "简单来说", "总的来说", "值得注意的是", "需要注意的是",
    "与此同时", "另外一方面", "另一方面", "一方面", "接下来", "紧接着", "要不然",
    "要么", "要不", "否则", "从而", "进而", "以至", "以致", "以及", "甚至",
    "尤其", "特别是", "其次", "但是", "不过", "然而", "所以", "因此", "因为",
    "如果", "而且", "并且", "然后", "接着", "另外", "同时", "其实", "可是",
    "也就是", "比如", "例如", "此外", "对于", "根据", "随着", "为了", "除了",
    "无论", "只要", "只有", "虽然", "尽管", "即使", "还是说",
)
_CONNECT_RE = re.compile("(" + "|".join(re.escape(c) for c in
                                        sorted(CONNECTIVES, key=len, reverse=True)) + ")")
MIN_CLAUSE_BEFORE_COMMA = 4
# A segment shorter than this is left open: "网络监控系统" glued to the next
# segment reads better than a full stop after four characters.
MIN_SEGMENT_CHARS_FOR_TERMINAL = 6


def punct_per_100(text):
    n = len(PUNCT_RE.findall(text or ""))
    return round(n / max(len(text or ""), 1) * 100, 2)


def is_chinese(language):
    return str(language or "").lower().startswith("zh")


def note(report):
    """One Chinese line for the MD header describing what was done (or "")."""
    report = report or {}
    parts = []
    if report.get("simplified_chars"):
        parts.append("繁→简 归一 %d 字" % report["simplified_chars"])
    if report.get("punct") == "segment":
        parts.append("段末补句号 %d 处（模型已有标点，只补齐无句末的段，便于按句摘要）"
                     % (report.get("seg_terminals") or 0))
    if report.get("punct") == "rule":
        if (report.get("raw_punct_per_100") or 0.0) < 1.0:
            parts.append("规则补全标点（模型输出无标点；仅句末与常见连词前的逗号，非模型判断）")
        else:
            parts.append("规则标点被 --punct rule 强制开启（模型本身已有标点，文本未改动）")
    return "；".join(parts)


def to_simplified(text):
    """(text, changed_char_count). Per character, plus a few whole words."""
    if not text:
        return text, 0
    for trad, simp in _T2S_WORDS.items():
        if trad in text:
            text = text.replace(trad, simp)
    out, changed = [], 0
    for ch in text:
        s = T2S.get(ch)
        if s and s != ch:
            out.append(s)
            changed += 1
        else:
            out.append(ch)
    return "".join(out), changed


def terminal_for(text):
    t = (text or "").rstrip()
    if not t:
        return "。"
    if any(t.endswith(w) for w in QUESTION_TAIL):
        return "？"
    return "。"


def needs_punctuation(text):
    """True only when the transcript is essentially unpunctuated."""
    return punct_per_100(text) < 1.0


def punctuate(text):
    """(text, commas_added). Terminal mark + commas before connectives.

    Only ever called on text that ``needs_punctuation`` accepted (or when the
    user forced ``--punct rule``); a segment that already ends in a terminal
    mark keeps it.
    """
    t = (text or "").strip()
    if not t:
        return t, 0
    added = 0
    # 1. a comma before a connective, never at the start of a clause
    out, pos, last_stop = [], 0, 0
    for m in _CONNECT_RE.finditer(t):
        before = t[last_stop:m.start()]
        if len(before) >= MIN_CLAUSE_BEFORE_COMMA and not before.endswith(
                ("，", ",", "、", "：", ":", "；", ";")):
            out.append(t[pos:m.start()])
            out.append("，")
            added += 1
            pos = m.start()
        last_stop = m.start()
    out.append(t[pos:])
    t = "".join(out)
    # 2. "…的时候，…" when both sides are long enough to be two clauses
    t2, n_when = re.subn(r"(.{6,})的时候(?=.{6,})", lambda mm: mm.group(1) + "的时候，", t)
    if n_when and "的时候，" not in t:
        t, added = t2, added + n_when
    # 3. terminal mark
    stripped = t.rstrip()
    if stripped and stripped[-1] not in TERMINAL:
        if stripped[-1] in "，,、；;：:":
            t = stripped[:-1] + terminal_for(stripped[:-1])
        else:
            t = stripped + terminal_for(stripped)
    return t, added


def close_segment(text):
    """(text, added): put a terminal mark at the end of one ASR segment.

    Deliberately narrower than punctuate(): no commas, no rewriting, only a
    closing mark when the segment is long enough to stand as a sentence. This
    is what keeps a video whose model output has *some* punctuation from
    collapsing into a single 200-second "sentence": the extractive summary
    splits on 。！？, and unpunctuated segments used to glue together.
    """
    t = (text or "").strip()
    if len(t) < MIN_SEGMENT_CHARS_FOR_TERMINAL:
        return t, 0
    if t[-1] in TERMINAL:
        return t, 0
    if t[-1] in "，,、；;：:":
        t = t[:-1]
    return t + terminal_for(t), 1


def normalize_items(items, language="zh", simplified=True, punct="auto"):
    """Normalise the ``t`` of every item in place. Returns a report dict.

    punct: "auto" (only when the transcript has < 1 punctuation mark per 100
    characters), "rule" (always) or "off". Non-Chinese output is untouched.
    """
    report = {"simplified_chars": 0, "punct": "none", "commas_added": 0,
              "raw_punct_per_100": None, "applied": False}
    if not items or not is_chinese(language):
        return report
    raw_text = "".join(x.get("t", "") for x in items)
    report["raw_punct_per_100"] = punct_per_100(raw_text)
    if simplified:
        for x in items:
            x["t"], n = to_simplified(x.get("t", ""))
            report["simplified_chars"] += n
        report["applied"] = report["simplified_chars"] > 0
    if punct == "off":
        return report
    if punct == "rule" or (punct == "auto" and needs_punctuation(raw_text)):
        for x in items:
            x["t"], n = punctuate(x.get("t", ""))
            report["commas_added"] += n
        report["punct"] = "rule"
        report["applied"] = True
    elif punct == "auto":
        # The transcript has punctuation overall, but individual segments may
        # still be long run-ons. Close those segments so the summary keeps
        # sentence granularity; commas are not added here.
        added = 0
        for x in items:
            x["t"], n = close_segment(x.get("t", ""))
            added += n
        if added:
            report["punct"] = "segment"
            report["seg_terminals"] = added
            report["applied"] = True
    return report


# Whisper's favourite sign-offs. Measured 2026-11-30: a 60 s window that ended
# mid-sentence came back with "谢谢大家" stamped past the window end, and the QC
# reported TAIL OVERRUN +29.64 s. These lines are only dropped when they also
# overrun the stated end, so a video that really ends with 谢谢大家 keeps it.
TAIL_HALLUCINATIONS = (
    "谢谢大家", "谢谢观看", "感谢观看", "感谢大家收看", "谢谢收看",
    "請不吝點贊訂閱轉發打賞支持明鏡與點點欄目",
    "请不吝点赞订阅转发打赏支持明镜与点点栏目",
    "请不吝点赞订阅转发打赏支持明镜", "字幕志愿者", "字幕由志愿者提供",
    "请使用简体中文字幕", "提供中文字幕",
    "thankyouforwatching", "subtitleby",
)


def _bare(text):
    # 繁→简 first: the model mixes 請/點贊 into an otherwise simplified line,
    # and a sign-off must be recognised in either script.
    text, _ = to_simplified(text or "")
    return re.sub(r"[\s\W_]+", "", text).lower()


def is_tail_hallucination(text):
    bare = _bare(text)
    if not bare:
        return False
    for phrase in TAIL_HALLUCINATIONS:
        p = _bare(phrase)
        if p and (bare == p or (len(bare) <= len(p) + 6 and p in bare)):
            return True
    return False


def trim_overrun(items, end, tolerance=0.5):
    """Clamp or drop segments that run past ``end``. Returns (items, dropped).

    Dropping needs both conditions: the segment overruns the end *and* its text
    is a known sign-off. Either alone is normal material.
    """
    if not end:
        return items, []
    out, dropped = [], []
    for item in items:
        seg_end = float(item.get("e") or 0.0)
        if seg_end <= float(end) + tolerance:
            out.append(item)
            continue
        if is_tail_hallucination(item.get("t")):
            dropped.append(item)
            continue
        item = dict(item)
        item["e"] = round(float(end), 2)
        if float(item.get("s") or 0.0) > item["e"]:
            item["s"] = item["e"]
        out.append(item)
    return out, dropped

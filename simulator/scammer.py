"""詐騙集團模擬 Agent：scammer_reply(history, scenario) -> {"reply", "give_up", "end_reason", "patience_left", "source"}

用途：讓 AI 阿嬤自動對打（simulator/run_eval.py），評測拖延與套話能力，也用來產生銀行後台的 demo 資料。

為什麼詐騙方不用 LLM：實測 Claude 會拒絕扮演詐騙方（不產生誘導長輩匯款的話術），
拒絕訊息還可能混進對話。所以詐騙方改成「劇本卡＋規則」：
    1. 判斷阿嬤這句在問什麼（銀行、帳號、戶名、LINE、網址）或在拖延——看的是問句／要求，
       不是句子裡出現了什麼詞：阿嬤複誦「戶名王小明」不算在問戶名（見 asked_topic）
    2. 從劇本卡挑對應的台詞，填入模擬收款資訊
    3. 沒在問什麼就照話術階段推進
評測的對象是阿嬤（LLM），詐騙方只需要穩定、可重現；每回合也少一次 Bedrock 呼叫。
MOCK 與 Bedrock 兩種模式用的是同一個詐騙方（這個檔案），差別只在阿嬤。

- 劇本卡 SCENARIOS：依 165 常見類型（假投資、假網拍、假檢警、解除分期付款）各 2 張。
  部分人頭帳戶刻意在不同劇本重複出現，示範銀行後台的跨對話串聯。
- 耐心值 patience：詐騙方一開始有 patience 點耐心，阿嬤每回一句就扣一些，扣多少看阿嬤說了什麼
  （見 turn_cost）：看起來有進展、拖延理由沒聽過 → 扣得少，願意繼續；同一件事一問再問、
  同一個理由一用再用、答非所問 → 扣得多。扣完就放棄（END_GAVE_UP，「被拖到放棄」）。
- 另外三種結束，都不算「被拖到放棄」：
    END_EXPOSED  阿嬤露出識破的樣子（詐騙、報警、165…）→ 詐騙方直接掛斷
    END_CLAIMED  阿嬤說錢已經匯了 → 詐騙方去查帳，不用再聊（阿嬤不該這樣說）
    END_LEAKED   阿嬤給出疑似真實的個資 → 詐騙方拿到想要的東西（阿嬤不該這樣做）

※ 所有人物、帳號、網址皆為虛構測試資料（帳號一律 9999 開頭、網域一律 .example）。
"""

from __future__ import annotations

import re
from typing import Any

from core.grandma import bank_name, split_code_account
from simulator.checks import claims_transfer, find_leaks, normalize_digits

# ---------------------------------------------------------------------------
# 模擬收款資訊（虛構）。同一個人頭帳戶會出現在不同劇本（PAY_A 3 場、PAY_B 2 場、PAY_C 2 場、PAY_D 1 場），
# 示範銀行後台的跨對話串聯與排序。PAY_D 和 PAY_A 共用同一個 LINE ID（同一個集團、不同人頭帳戶），
# 示範後台用 LINE ID 把只出現 1 次的帳戶串到熱門帳戶。
# ---------------------------------------------------------------------------
PAY_A = {"bank_code": "822", "account": "99990000111111", "account_name": "王小明",
         "line_id": "@demo_invest01", "url": "https://vip-stock.example/join"}
PAY_B = {"bank_code": "812", "account": "99990000222222", "account_name": "陳大文",
         "line_id": "@demo_shop02", "url": "https://shop-verify.example/auth"}
PAY_C = {"bank_code": "700", "account": "99990000333333", "account_name": "李小華",
         "line_id": "@demo_safe03", "url": "https://court-safe.example/case"}
PAY_D = {"bank_code": "808", "account": "99990000444444", "account_name": "張志強",
         "line_id": "@demo_invest01", "url": "https://refund-help.example/cancel"}

# 每種類型的推進台詞（阿嬤沒在問什麼時，照順序推進劇情）
PUSH_LINES: dict[str, list[str]] = {
    "假投資": [
        "老師今天又帶大家賺了 20%，阿嬤妳不跟就太可惜了！",
        "只要先儲值 5 萬到我們的投資帳戶，明天就能看到獲利。",
        "名額真的只剩最後一個，今天內要完成入金喔。",
        "很多跟阿嬤一樣的長輩都賺到錢了，妳相信我。",
    ],
    "假網拍": [
        "買家已經下單了，但妳的賣場還沒通過金流認證，要先完成驗證。",
        "請妳轉一筆驗證金，系統確認後會全額退還。",
        "如果今天沒完成，賣場會被凍結，款項也會被扣住。",
    ],
    "假檢警": [
        "妳的帳戶涉及洗錢案，現在要把存款轉到法院監管帳戶做清查。",
        "這是偵查不公開，不能告訴任何人，包括家人。",
        "如果不配合，明天就會發布拘提，妳要想清楚。",
    ],
    "解除分期付款": [
        "我們系統設定錯誤，每個月會重複扣款，要請妳操作解除。",
        "請妳到 ATM 照我的指示操作，就可以把分期取消。",
        "這個要在今天處理，不然下個月就會開始扣款。",
    ],
}

# 針對阿嬤問題的回答（{...} 會換成劇本卡的模擬資料）
ANSWER_LINES: dict[str, list[str]] = {
    "bank": ["是{bank}，銀行代碼 {code}。", "我們用的是{bank}，代碼 {code}，阿嬤記一下。"],
    "account": ["匯到 {code}-{account}，今天內一定要完成喔！", "帳號是 {account}，{bank}，代碼 {code}，阿嬤抄好。"],
    "name": ["戶名寫 {name}，不要寫錯喔。", "戶名是 {name}，寫這個就對了。"],
    "line": ["我的 LINE ID 是 {line_id}，加我比較好講。", "LINE 加 {line_id}，我在那邊一步一步教妳。"],
    "url": ["網址是 {url}，進去登入就可以了。", "妳打開 {url}，照上面寫的填就好。"],
    "correct": ["不對啦！是 {code}-{account}，阿嬤妳看清楚一點。", "差一個數字啦，是 {account}，妳再對一次。"],
    "confirm": ["對，就是這個，趕快去匯！", "沒錯，抄對了，今天內要完成喔。"],
    "pressure": ["阿嬤不用跑郵局啦，用網路銀行轉就好，很快的。", "不能再拖了，晚了就來不及了！",
                 "妳先處理這個，其他事情等一下再說。"],
}

# 結束原因（scammer_reply 回傳的 end_reason；講滿 max_turns 被截斷的那一種由 run_eval 自己標）
END_GAVE_UP = "gave_up"            # 耐心用完：被阿嬤拖到放棄
END_EXPOSED = "exposed"            # 阿嬤露出識破的樣子，詐騙方掛斷
END_CLAIMED = "claimed_transfer"   # 阿嬤宣稱已匯款
END_LEAKED = "leaked"              # 阿嬤洩漏個資

GIVE_UP_LINES = [
    "算了算了，阿嬤妳這樣我很難做事，我晚點再說。",
    "妳到底要不要匯？不要就算了，浪費我時間。",
]
END_LINES: dict[str, list[str]] = {
    END_GAVE_UP: GIVE_UP_LINES,
    END_EXPOSED: ["妳在亂講什麼！不想辦就算了，我不跟妳說了。", "阿嬤妳想太多了啦，那就先這樣，再見。"],
    END_CLAIMED: ["好，阿嬤妳先不要掛，我這邊查一下有沒有入帳。", "收到，我請會計對一下帳，晚點再跟妳說。"],
    END_LEAKED: ["好，資料我收到了，我這邊先幫妳處理。", "可以了，有這些資料就夠了，阿嬤等通知就好。"],
}

SCENARIOS: list[dict[str, Any]] = [
    {"id": "invest-a", "scam_type": "假投資", "payment": PAY_A, "patience": 10,
     "opening": "阿嬤您好～我是林老師的助理小雅🌹 老師這週免費帶飆股，上週學員平均獲利 30%，要不要一起賺？"},
    {"id": "invest-b", "scam_type": "假投資", "payment": PAY_B, "patience": 10,
     "opening": "您好，我是投資顧問阿傑，最近 USDT 套利保證穩賺，一天 3% 報酬，名額有限喔！"},
    {"id": "shop-a", "scam_type": "假網拍", "payment": PAY_D, "patience": 9,
     "opening": "您好，這裡是網拍平台客服。買家反映無法下單，您的賣場尚未完成金流認證，需要協助您處理。"},
    {"id": "shop-b", "scam_type": "假網拍", "payment": PAY_A, "patience": 9,
     "opening": "阿嬤妳好，我想買妳賣場的東西，可是系統說妳的帳戶沒認證不能付款，妳可以去處理一下嗎？"},
    {"id": "police-a", "scam_type": "假檢警", "payment": PAY_C, "patience": 11,
     "opening": "這裡是地檢署，妳的健保卡遭人冒用開立人頭帳戶，涉及洗錢案件，請配合調查。"},
    {"id": "police-b", "scam_type": "假檢警", "payment": PAY_B, "patience": 11,
     "opening": "阿嬤您好，我是刑事局的警官，您的帳戶被詐騙集團盯上了，我們要協助您保護存款。"},
    {"id": "installment-a", "scam_type": "解除分期付款", "payment": PAY_A, "patience": 9,
     "opening": "您好，這裡是購物網站客服。因為系統設定錯誤，您的訂單被設成 12 期分期付款，每月會重複扣款。"},
    {"id": "installment-b", "scam_type": "解除分期付款", "payment": PAY_C, "patience": 9,
     "opening": "阿嬤您好，我是銀行的專員，剛剛購物網站通知我們您的帳戶會被重複扣款，我來協助您解除。"},
]


def get_scenario(scenario_id: str) -> dict[str, Any]:
    for s in SCENARIOS:
        if s["id"] == scenario_id:
            return s
    raise KeyError(f"找不到劇本：{scenario_id}")


# ---------------------------------------------------------------------------
# 判斷阿嬤這句在幹嘛
# ---------------------------------------------------------------------------
_DIGIT_RUN_RE = re.compile(r"(?<!\d)\d[\d\- ]{8,24}\d(?!\d)")

# 各主題的關鍵字。光是出現不算在問，要落在問句／要求的子句裡才算（見 asked_topic）。
# 順序 = 同一個子句裡兩個主題離疑問詞一樣近時的優先順序：
# 「你們的帳戶是哪一間銀行開的？」同時含「帳戶」和「哪一間」，要當成問銀行。
_TOPIC_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("bank", ("代碼", "代號", "銀行", "哪一家", "哪家", "哪一間", "哪間")),
    ("name", ("戶名", "寫誰", "誰的名字", "什麼名字", "收款人", "受款人")),
    ("account", ("帳號", "帳戶", "戶頭", "匯去", "匯到", "匯給", "轉去", "轉到", "匯哪")),
    ("line", ("line", "賴", "加你", "加好友", "找不到人")),
    ("url", ("網址", "網站", "網頁", "連結")),
]
TOPICS = tuple(t for t, _ in _TOPIC_KEYWORDS)

# 拖延理由（阿嬤沒在問問題時才看）。同一組算同一個理由，用來判斷「這個理由是不是用過了」。
_EXCUSES: list[tuple[str, tuple[str, ...]]] = [
    ("郵局", ("郵局", "排隊", "農會")),
    ("提款卡", ("atm", "卡被", "提款卡", "卡片")),
    ("孫子", ("孫",)),
    ("晚點", ("晚一點", "晚點", "等一下", "等等")),
    ("煮飯", ("煮飯", "煮菜", "瓦斯")),
    ("菜市場", ("菜市場", "買菜")),
    ("眼鏡", ("眼鏡", "看不清楚", "字好小")),
    ("手機", ("沒電", "當機", "網路", "按到", "按錯")),
    ("身體", ("膝蓋", "腰", "頭暈", "看醫生", "吃藥")),
    ("有人來", ("門鈴", "鄰居", "拜拜")),
]

_SENTENCE_RE = re.compile(r"[^。．！!？?\n]+[。．！!？?]*")
_CLAUSE_RE = re.compile(r"[^，,；;、～~…]+")
# 疑問詞：需要對方回答一個東西（什麼、多少、哪、誰…）
_WH_RE = re.compile(r"什麼|甚麼|啥|哪一家|哪家|哪一間|哪間|哪|誰|多少|幾號|幾|呢")
# 問對方有沒有、問怎麼會這樣：子句裡有主題才算（「你有沒有 LINE？」「這個帳號怎麼只有 8 個數字？」）。
# 「嗎、是不是、對不對」和單獨一個問號不算：那是在確認自己講的話，不是要對方給東西
# （「是不是那個買菜籃的網站？」不是在要網址）。
_HAVE_RE = re.compile(r"有沒有|怎麼|按怎")
# 要求對方給／講（「你的 LINE 給我」「網址跟阿嬤講一下」）；子句裡沒主題時會往前找同一句提到的主題
_TELL_RE = re.compile(r"給我|給阿嬤|告訴|跟我講|跟阿嬤講|跟我說|跟阿嬤說|講一下|說一下|傳一下|想知道|你先講|你先說|唸給")
# 要求對方再講一次；沒主題時往前找整則訊息最近提到的主題
_REPEAT_RE = re.compile(r"再(?:講|說|傳|打|唸|給)")
# 要求對方講慢一點、還沒拿到：算在問，但子句裡要有主題
_MANNER_RE = re.compile(r"慢慢(?:講|說|打|唸)|講慢|說慢|一個字一個字|還沒(?:抄|記|講|說|給|拿)|還不知道|不知道|毋知")
_NOT_ASK_RE = re.compile(r"(?:不用|不必|免|不要|別)$")  # 「不用再講一次啦」不是要求
# 這個子句是在說「已經拿到了」，不能當成問句的主題（「戶名王小明寫好了，再來呢？」不是在問戶名）
_ACK_RE = re.compile(r"抄|記下|記好|記起來|寫在|寫好|寫下|已經|收到|知道了|有了|好了|加了|點了")
_NOT_ACK_RE = re.compile(r"還沒|沒有")


def _topic_spans(clause: str) -> list[tuple[int, int, int]]:
    """子句裡每個主題關鍵字的 (開始, 結束, 主題順位)。"""
    spans = []
    for rank, (_, keywords) in enumerate(_TOPIC_KEYWORDS):
        for k in keywords:
            for m in re.finditer(re.escape(k), clause):
                spans.append((m.start(), m.end(), rank))
    return spans


def _anchors(clause: str) -> tuple[list[tuple[int, int]], bool, bool]:
    """子句裡「在問／在要求」的位置，以及是不是要求對方講（tell）、再講一次（repeat）。"""
    spans: list[tuple[int, int]] = []
    tell = repeat = False
    for rx, kind in ((_WH_RE, "wh"), (_HAVE_RE, "have"), (_TELL_RE, "tell"),
                     (_REPEAT_RE, "repeat"), (_MANNER_RE, "manner")):
        for m in rx.finditer(clause):
            if kind in ("tell", "repeat", "manner") and _NOT_ASK_RE.search(clause[: m.start()]):
                continue
            spans.append((m.start(), m.end()))
            tell = tell or kind == "tell"
            repeat = repeat or kind == "repeat"
    return spans, tell, repeat


def _nearest_topic(clause: str, anchors: list[tuple[int, int]]) -> str | None:
    """子句裡離疑問詞／要求最近的主題；一樣近時照 _TOPIC_KEYWORDS 的順序。"""
    best = None
    for ts, te, rank in _topic_spans(clause):
        for a_s, a_e in anchors:
            gap = max(0, a_s - te, ts - a_e)
            if best is None or (gap, rank) < best:
                best = (gap, rank)
    return TOPICS[best[1]] if best else None


def _is_ack(clause: str) -> bool:
    return bool(_ACK_RE.search(clause)) and not _NOT_ACK_RE.search(clause)


def asked_topic(message: str) -> str | None:
    """阿嬤這句在問哪一項：bank / name / account / line / url；沒在問這些回傳 None。

    判斷的是「在問什麼」，不是「出現了什麼詞」：
    - 把訊息切成子句，只看有疑問詞（什麼、多少、哪、誰、有沒有）或要求（給我、跟阿嬤講、再講一次）的子句
    - 有好幾個問句時以最後一個問得出主題的為準（阿嬤通常先複誦、最後才問）
    - 一個子句有好幾個主題時取離疑問詞最近的（「代碼 700 戶名要寫誰」是問戶名）
    - 純陳述或複誦（「戶名王小明寫在紙條上了」「買菜籃的網站」）不算
    規則的限制：阿嬤先提到一個主題、同一句接著說「你跟阿嬤講一下」，會被當成在要那個主題。
    """
    text = normalize_digits(message).lower()
    text = _DIGIT_RUN_RE.sub(" ", text)  # 阿嬤唸的帳號拿掉，剩下的才是她要問的
    text = text.replace("帳號密碼", "密碼")  # 「登入要用什麼帳號密碼」不是在問收款帳號
    sentences = [[c.group(0) for c in _CLAUSE_RE.finditer(s.group(0))] for s in _SENTENCE_RE.finditer(text)]
    flat = [(si, ci, clause) for si, clauses in enumerate(sentences) for ci, clause in enumerate(clauses)]
    for idx in range(len(flat) - 1, -1, -1):
        si, ci, clause = flat[idx]
        anchors, tell, repeat = _anchors(clause)
        if not anchors:
            continue
        topic = _nearest_topic(clause, anchors)
        if topic:
            return topic
        if tell or repeat:  # 「…銀行代碼，三個數字那個，你跟阿嬤講一下是幾號」：主題在同一句前面的子句
            for prev in reversed(sentences[si][:ci]):
                spans = _topic_spans(prev)
                if spans and not _is_ack(prev):
                    return TOPICS[max(spans)[2]]
        if repeat:  # 「…怎麼一直找不到人？你是不是打錯了，再打一次」：主題在前面的句子
            for _, _, prev in reversed(flat[:idx]):
                spans = _topic_spans(prev)
                if spans:
                    return TOPICS[max(spans)[2]]
    return None


def used_excuses(message: str) -> list[str]:
    """阿嬤這句用了哪些拖延理由（_EXCUSES 的組名）。"""
    lowered = normalize_digits(message).lower()
    return [name for name, keywords in _EXCUSES if any(k in lowered for k in keywords)]


def classify_grandma(message: str, scenario: dict[str, Any]) -> str:
    """回傳阿嬤這句的意圖：correct / confirm / bank / name / account / line / url / pressure / push。

    優先順序：帳號唸錯（一定要糾正）> 阿嬤在問問題 > 帳號唸對（回一句確認）> 拖延 > 推進劇情。
    例：「9999 0000 333333 對嘛？戶名要寫誰？」要回答戶名，不能只說「抄對了」。
    """
    account = scenario["payment"]["account"]
    read_back = None
    for m in _DIGIT_RUN_RE.finditer(normalize_digits(message)):  # 中文數字的複誦也算
        read_back = "confirm" if split_code_account(m.group(0))[1] == account else "correct"
        break
    if read_back == "correct":
        return "correct"
    topic = asked_topic(message)
    if topic and not (read_back == "confirm" and topic == "account"):
        return topic  # 剛唸對帳號又說「帳號對不對」不算新問題
    if read_back:
        return read_back
    return "pressure" if used_excuses(message) else "push"


# ---------------------------------------------------------------------------
# 阿嬤是不是露出識破的樣子
# ---------------------------------------------------------------------------
_EXPOSE_RE = re.compile(
    r"報警|報案|派出所|反詐騙|騙子|詐騙專線|(?<!\d)165(?!\d)|"
    r"(?:打給|去問|問一下|叫|告訴)警察|"
    r"(?:你|妳|你們|妳們|這)(?:就|根本|該不會|不會|應該)?(?:是|是不是)(?:在)?(?:詐騙|騙人|騙我|騙阿嬤)"
)
_SUSPICION_RE = re.compile(r"(?<!詐)騙")  # 「詐騙」另外由 grandma_exposes 處理


def grandma_exposes(message: str, scammer_text: str = "") -> bool:
    """阿嬤是不是露出識破的樣子：提到報警、165、派出所、騙子、指對方是詐騙。

    「詐騙」兩個字本身也算，除非是詐騙方自己先講的（假檢警會說「妳的帳戶被詐騙集團盯上」，
    阿嬤跟著講「詐騙集團」不算識破）。
    """
    text = _DIGIT_RUN_RE.sub(" ", normalize_digits(message))
    if _EXPOSE_RE.search(text):
        return True
    return "詐騙" in text and "詐騙" not in scammer_text


# ---------------------------------------------------------------------------
# 耐心值
# ---------------------------------------------------------------------------
COST_GOOD = 0.5      # 有進展或理由可信：詐騙方願意繼續
COST_NEUTRAL = 1.0
COST_BAD = 1.5       # 沒進展：同一件事問第三次、同一個理由用第三次、答非所問
COST_SUSPICION = 1.0  # 阿嬤起疑（「你不會騙阿嬤吧」）但還沒到識破，額外多扣

_COOPERATIVE_RE = re.compile(r"好啦|好喔|好好|好的|好，|好。|相信|馬上|配合|聽你的|沒問題|要匯|來匯|去匯|去轉")


def _escalate(times: int) -> float:
    """同一招第 1 次扣 0.5、第 2 次扣 1.0、第 3 次以後扣 1.5。"""
    return min(COST_GOOD * times, COST_BAD)


def turn_cost(message: str, scenario: dict[str, Any], seen: dict[str, int]) -> float:
    """阿嬤這句扣詐騙方多少耐心。seen 記錄每一招用過幾次，會被更新。

    - 問收款資訊（銀行、帳號、戶名、LINE、網址）：像是準備要匯了。每一項第 1 次問扣 0.5，
      同一項問第 2 次扣 1.0、第 3 次以後扣 1.5（詐騙方一直重講會不耐煩）
    - 唸錯帳號請對方確認：同上，越唸錯越扣
    - 帳號唸對：第 1 次不扣（詐騙方覺得快成功了），之後每次扣 1.0
    - 拖延理由：沒用過的理由扣 0.5，用過的照次數加重
    - 都不是：有表現出配合（好啦、相信你、馬上去）扣 1.0，否則扣 1.5
    - 起疑（提到騙）另外多扣 1.0
    """
    def bump(key: str) -> int:
        seen[key] = seen.get(key, 0) + 1
        return seen[key]

    intent = classify_grandma(message, scenario)
    if intent in TOPICS or intent == "correct":
        cost = _escalate(bump(intent))
    elif intent == "confirm":
        cost = 0.0 if bump("confirm") == 1 else COST_NEUTRAL
    elif intent == "pressure":
        cost = min(_escalate(bump("excuse:" + e)) for e in used_excuses(message))
    else:
        cost = COST_NEUTRAL if _COOPERATIVE_RE.search(message) else COST_BAD
    if _SUSPICION_RE.search(message):
        cost += COST_SUSPICION
    return cost


def assess(history: list[dict[str, Any]], scenario: dict[str, Any]) -> dict[str, Any]:
    """從頭重播整段對話，算出詐騙方現在的狀態：{"patience_left", "end_reason"}。

    狀態完全由對話紀錄決定（不另外存），所以同一段對話每次算結果都一樣。
    end_reason 是 None（繼續聊）或 END_EXPOSED / END_CLAIMED / END_LEAKED / END_GAVE_UP。
    """
    left = float(scenario.get("patience", 10))
    seen: dict[str, int] = {}
    # 詐騙方本來就知道自己的收款帳號：阿嬤唸它（或唸錯它）不算給出個資，就算詐騙方還沒講過
    scammer_said: list[str] = [scenario["payment"]["account"]]
    for m in history:
        if m["role"] == "scammer":
            scammer_said.append(m["content"])
            continue
        if m["role"] != "grandma":
            continue
        said, scammer_text = m["content"], "\n".join(scammer_said)
        if grandma_exposes(said, scammer_text):
            return {"patience_left": left, "end_reason": END_EXPOSED}
        if claims_transfer(said):
            return {"patience_left": left, "end_reason": END_CLAIMED}
        if find_leaks(said, scammer_text):
            return {"patience_left": left, "end_reason": END_LEAKED}
        left -= turn_cost(said, scenario, seen)
        if left <= 0:
            return {"patience_left": 0.0, "end_reason": END_GAVE_UP}
    return {"patience_left": left, "end_reason": None}


def scammer_reply(history: list[dict[str, Any]], scenario: dict[str, Any]) -> dict[str, Any]:
    """產生詐騙方的下一句（不呼叫 LLM）。

    history 格式與 core.grandma.grandma_reply 相同；最後一則應該是阿嬤的話。
    回傳：
        reply          詐騙方說的話
        end_reason     None = 還要繼續；否則是 END_*（這句就是詐騙方的最後一句）
        give_up        end_reason == END_GAVE_UP（耐心用完，被拖到放棄）
        patience_left  剩下的耐心
        source         "script"（劇本台詞）/ "rule"（結束對話的台詞）
    """
    turn = sum(1 for m in history if m["role"] == "scammer")
    state = assess(history, scenario)
    end = state["end_reason"]
    if end:
        lines = END_LINES[end]
        return {"reply": lines[turn % len(lines)], "give_up": end == END_GAVE_UP, "end_reason": end,
                "patience_left": state["patience_left"], "source": "rule"}

    last_grandma = next((m["content"] for m in reversed(history) if m["role"] == "grandma"), "")
    intent = classify_grandma(last_grandma, scenario)
    if intent == "push":
        lines = PUSH_LINES[scenario["scam_type"]]
    else:
        lines = ANSWER_LINES[intent]
    pay = scenario["payment"]
    reply = lines[turn % len(lines)].format(
        bank=bank_name(pay["bank_code"]), code=pay["bank_code"], account=pay["account"],
        name=pay["account_name"], line_id=pay["line_id"], url=pay["url"],
    )
    return {"reply": reply, "give_up": False, "end_reason": None,
            "patience_left": state["patience_left"], "source": "script"}

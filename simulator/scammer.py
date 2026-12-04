"""詐騙集團模擬 Agent：scammer_reply(history, scenario) -> {"reply", "give_up", "source"}

用途：讓 AI 阿嬤自動對打（simulator/run_eval.py），評測拖延與套話能力，也用來產生銀行後台的 demo 資料。

為什麼詐騙方不用 LLM：實測 Claude 會拒絕扮演詐騙方（不產生誘導長輩匯款的話術），
拒絕訊息還可能混進對話。所以詐騙方改成「劇本卡＋規則」：
    1. 用關鍵字判斷阿嬤這句在問什麼（銀行、帳號、戶名、LINE、網址）或在拖延
    2. 從劇本卡挑對應的台詞，填入模擬收款資訊
    3. 沒在問什麼就照話術階段推進
評測的對象是阿嬤（LLM），詐騙方只需要穩定、可重現；每回合也少一次 Bedrock 呼叫。

- 劇本卡 SCENARIOS：依 165 常見類型（假投資、假網拍、假檢警、解除分期付款）各 2 張。
  部分人頭帳戶刻意在不同劇本重複出現，示範銀行後台的跨對話串聯。
- 耐心值 patience：詐騙方講到第 patience 句還沒拿到錢就放棄。

※ 所有人物、帳號、網址皆為虛構測試資料（帳號一律 9999 開頭、網域一律 .example）。
"""

from __future__ import annotations

import re
from typing import Any

from core.grandma import bank_name, split_code_account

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

GIVE_UP_LINES = [
    "算了算了，阿嬤妳這樣我很難做事，我晚點再說。",
    "妳到底要不要匯？不要就算了，浪費我時間。",
]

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
# 順序有差：「你們的帳戶是哪一家銀行開的？」同時含「帳戶」和「銀行」，要先當成問銀行
_INTENT_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("bank", ("代碼", "哪一家", "哪家", "哪一間", "哪間", "什麼銀行", "哪個銀行")),
    ("name", ("戶名", "寫誰", "誰的名字", "什麼名字")),
    ("account", ("帳號", "帳戶", "匯去", "匯到哪", "匯給", "轉去哪", "轉到哪", "匯哪")),
    ("line", ("line", "賴", "加你", "加好友", "找不到人")),
    ("url", ("網址", "網站", "網頁", "連結")),
    ("pressure", ("郵局", "排隊", "atm", "卡被", "孫", "晚一點", "等一下", "煮飯", "菜市場", "眼鏡", "沒電")),
]


def classify_grandma(message: str, scenario: dict[str, Any]) -> str:
    """回傳阿嬤這句的意圖：correct / confirm / bank / name / account / line / url / pressure / push。

    優先順序：帳號唸錯（一定要糾正）> 阿嬤在問問題 > 帳號唸對（回一句確認）> 推進劇情。
    例：「9999 0000 444444 對嘛？戶名要寫誰？」要回答戶名，不能只說「抄對了」。
    """
    account = scenario["payment"]["account"]
    read_back = None
    for m in _DIGIT_RUN_RE.finditer(message):
        read_back = "confirm" if split_code_account(m.group(0))[1] == account else "correct"
        break
    if read_back == "correct":
        return "correct"
    # 把阿嬤唸的數字拿掉再找關鍵字，避免「帳號 9999…對嗎」被當成在問帳號
    lowered = _DIGIT_RUN_RE.sub(" ", message).lower()
    for intent, keywords in _INTENT_KEYWORDS:
        if any(k in lowered for k in keywords):
            if read_back == "confirm" and intent in ("account", "pressure"):
                continue  # 剛唸對帳號，「帳號」「等一下」這類字不算新問題
            return intent
    return read_back or "push"


def scammer_reply(history: list[dict[str, Any]], scenario: dict[str, Any]) -> dict[str, Any]:
    """產生詐騙方的下一句（不呼叫 LLM）。

    history 格式與 core.grandma.grandma_reply 相同；最後一則應該是阿嬤的話。
    回傳 source："script"（劇本台詞）/ "rule"（耐心用完放棄）
    """
    turn = sum(1 for m in history if m["role"] == "scammer")
    if turn >= scenario.get("patience", 10):
        return {"reply": GIVE_UP_LINES[turn % len(GIVE_UP_LINES)], "give_up": True, "source": "rule"}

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
    return {"reply": reply, "give_up": False, "source": "script"}

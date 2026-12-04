"""網銀轉帳攔阻示意（規格 S11／R10、§5.7）。

模擬「網銀轉帳」頁：輸入轉入銀行代碼、帳號、金額 → 按「下一步」時透過 HTTP 呼叫模擬雷神
（POST /mock-raytheon/check-transfer），模擬雷神再去查我們的雷神串接 API，決定攔阻／提醒／放行。

    先開 API：.venv/bin/uvicorn api.server:app --port 8000
    模擬雷神位址可用環境變數 RAYTHEON_MOCK_BASE 改（預設 http://127.0.0.1:8000）

※ 示意畫面，非華南正式系統，不使用華南商標。所有資料皆為模擬資料。
"""

from __future__ import annotations

import os

import httpx
import streamlit as st

from core import bedrock, risk
from core.grandma import safe_markdown as safe_md

st.set_page_config(page_title="網銀轉帳示意", page_icon="🏧", layout="centered")

API_RUN_CMD = ".venv/bin/uvicorn api.server:app --port 8000"
CITIZEN_PAGE = "pages/3_阿嬤_民眾LINE.py"
RISK_ICON = {risk.LEVEL_HIGH: "🔴", risk.LEVEL_MID: "🟠", risk.LEVEL_LOW: "🟢"}


def mock_base() -> str:
    return os.getenv("RAYTHEON_MOCK_BASE", "http://127.0.0.1:8000").rstrip("/")


def check_transfer(bank_code: str, account: str, amount: int) -> dict:
    """呼叫模擬雷神。連不到時丟 ConnectionError，查詢內容有誤時丟 ValueError。"""
    try:
        resp = httpx.post(
            f"{mock_base()}/mock-raytheon/check-transfer",
            json={"bank_code": bank_code, "account": account, "amount": amount},
            timeout=10.0,
        )
    except httpx.HTTPError as e:
        raise ConnectionError(str(e)) from e
    if resp.status_code == 422:
        detail = resp.json().get("detail")
        if isinstance(detail, list):  # pydantic 驗證錯誤
            detail = "；".join(str(d.get("msg")) for d in detail)
        raise ValueError(detail or "輸入格式不正確")
    if resp.status_code >= 400:
        raise ConnectionError(f"模擬雷神回 {resp.status_code}：{resp.text[:200]}")
    return resp.json()


def fill_sample(bank_code: str, account: str) -> None:
    st.session_state["tx_bank"] = bank_code or ""
    st.session_state["tx_account"] = account
    st.session_state.pop("tx_result", None)


def cancel() -> None:
    st.session_state.pop("tx_result", None)
    st.session_state["tx_notice"] = "已取消這筆轉帳，錢沒有轉出去。"


def contact_clerk() -> None:
    st.session_state["tx_notice"] = "已通知行員，稍後會有專人與您聯絡（示意）。也可以直接撥打 165 反詐騙專線。"


def citizen_link() -> None:
    """「讓阿嬤幫你看看」：民眾版阿嬤頁面由另一個模組提供，還沒好的話不要讓這頁壞掉。"""
    try:
        st.page_link(CITIZEN_PAGE, label="👵 讓阿嬤幫你看看對話")
    except Exception:  # noqa: BLE001  頁面不存在時 Streamlit 會丟例外
        st.caption("👵 讓阿嬤幫你看看對話：在 LINE 搜尋「阿嬤」加好友，把對方的訊息轉傳給阿嬤（示意）。")


# ---- 側邊欄：目前模式＋示範帳號 ----
if bedrock.is_mock():
    st.sidebar.warning("🧪 MOCK 模式：不呼叫 Bedrock，回傳假資料")
else:
    st.sidebar.success(f"☁️ Bedrock：{bedrock.model_id()}")

st.sidebar.markdown("**示範用帳號**（情資庫風險最高的 3 個）")
try:
    samples = risk.accounts_with_risk()[:3]
except Exception:  # noqa: BLE001  情資庫讀不到也不要讓轉帳頁壞掉
    samples = []
if not samples:
    st.sidebar.caption("情資庫還沒有帳戶，可到「銀行情資後台」載入 demo 資料。")
for a in samples:
    r = a["risk"]
    st.sidebar.button(
        f"{RISK_ICON.get(r['level'], '')} {a.get('bank_code') or '???'}-{a['account']}（{r['level']} {r['score']}）",
        key=f"sample_{a['account']}",
        on_click=fill_sample,
        args=(a.get("bank_code") or "", a["account"]),
        use_container_width=True,
    )
st.sidebar.caption("沒在情資庫的帳號（例如 9999 開頭隨便打）會直接放行。")
st.sidebar.caption(f"模擬雷神：{mock_base()}")

# ---- 主畫面 ----
st.error("### ⚠️ 示意畫面，非華南正式系統\n用來展示雷神如何使用「Scam the Scammer」的情資。不使用任何銀行商標，所有資料皆為模擬資料。")

st.title("🏧 網路銀行｜台幣轉帳")
st.caption("付款帳戶：活期存款 ****-***-1234（示意）　可用餘額 NT$ 1,280,000")

with st.form("transfer"):
    bank = st.text_input("轉入銀行代碼", key="tx_bank", max_chars=3, placeholder="例如 822")
    account = st.text_input("轉入帳號", key="tx_account", max_chars=20, placeholder="10–16 碼數字")
    amount = st.number_input("金額（新台幣）", key="tx_amount", min_value=1, max_value=10_000_000, value=50_000, step=1000)
    submitted = st.form_submit_button("下一步", type="primary", use_container_width=True)

if submitted:
    st.session_state.pop("tx_notice", None)
    st.session_state.pop("tx_result", None)
    if not bank.strip() or not account.strip():
        st.warning("請輸入轉入銀行代碼與帳號。")
    else:
        try:
            with st.spinner("交易安全檢查中…"):
                st.session_state["tx_result"] = check_transfer(bank.strip(), account.strip(), int(amount))
        except ValueError as e:
            st.warning(f"輸入有誤：{e}")
        except ConnectionError as e:
            st.error(
                "#### 🔌 連不到模擬雷神 API\n"
                f"請操作人員先在專案根目錄啟動 API：\n\n```\n{API_RUN_CMD}\n```\n"
                f"（目前設定的位址：{mock_base()}）"
            )
            st.caption(f"錯誤訊息：{e}")

notice = st.session_state.get("tx_notice")
if notice:
    st.info(notice)

res = st.session_state.get("tx_result")
if res:
    r = res.get("risk") or {}
    action = res.get("action")
    types = "、".join(r.get("scam_types") or []) or "—"
    target = f"{r.get('bank_code') or ''} {r.get('bank_name') or ''}｜{r.get('account')}"
    st.divider()
    if action == "block":
        st.error(
            "## 🛑 這筆轉帳已被暫停\n"
            f"### 收款帳戶疑似詐騙：{safe_md(types)}\n"
            f"**已有 {r.get('report_count', 0)} 場對話／回報提到這個帳戶。**\n\n"
            f"{safe_md(res.get('message', ''))}"
        )
        st.markdown(f"**收款帳戶：** {safe_md(target)}")
        st.markdown(f"**風險：** 🔴 {safe_md(str(r.get('risk_level')))}（{r.get('risk_score', 0)} 分）")
        for reason in r.get("risk_reasons") or []:
            st.markdown(f"- {safe_md(reason)}")
        if res.get("in_watchlist"):
            st.caption("此帳戶在雷神的預先設控候選名單中（已通過人工審核）。")
        c1, c2 = st.columns(2)
        c1.button("取消轉帳", type="primary", use_container_width=True, on_click=cancel)
        c2.button("聯絡行員", use_container_width=True, on_click=contact_clerk)
        citizen_link()
    elif action == "warn":
        st.warning(
            "## ⚠️ 請再確認一下\n"
            f"這個帳戶有可疑回報：**{safe_md(types)}**（{r.get('report_count', 0)} 場對話／回報）\n\n"
            f"{safe_md(res.get('message', ''))}"
        )
        st.markdown(f"**收款帳戶：** {safe_md(target)}")
        for reason in r.get("risk_reasons") or []:
            st.markdown(f"- {safe_md(reason)}")
        citizen_link()
        c1, c2 = st.columns(2)
        c1.button("取消轉帳", use_container_width=True, on_click=cancel)
        if c2.button("我確定，繼續轉帳", use_container_width=True):
            st.success(f"✅ 已轉出 NT$ {int(st.session_state.get('tx_amount', 0)):,}（示意，沒有真的轉帳）")
    else:
        st.success(
            f"### ✅ 交易安全檢查通過\n{safe_md(res.get('message', ''))}\n\n"
            f"收款帳戶：{safe_md(target)}　金額：NT$ {int(st.session_state.get('tx_amount', 0)):,}"
        )
        st.button("確認轉帳", type="primary", use_container_width=True, on_click=lambda: st.session_state.update(
            tx_result=None, tx_notice="✅ 轉帳完成（示意，沒有真的轉帳）"))
    st.caption(f"🛡️ {res.get('mock_label', '模擬雷神（示意），非華南正式系統')}｜{r.get('disclaimer', '')}")

st.divider()
st.caption("示意畫面，非華南正式系統。情資僅作為「第二類可疑帳戶」監控參考，不等同警示帳戶（警示帳戶只能由司法警察機關通報）。")

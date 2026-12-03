"""首頁：貼上可疑訊息 → AI 詐騙判斷 → 「交給阿嬤處理」。

執行：streamlit run app.py
"""

from __future__ import annotations

import json
from pathlib import Path

import streamlit as st

from core import bedrock, store
from core.judge import judge_message

st.set_page_config(page_title="Scam the Scammer", page_icon="👵", layout="centered")

SAMPLES_PATH = Path(__file__).parent / "data" / "sample_messages.json"
GRANDMA_PAGE = "pages/1_阿嬤對話.py"


@st.cache_data
def load_samples() -> list[dict[str, str]]:
    try:
        return json.loads(SAMPLES_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def fill_sample(text: str) -> None:
    # 按鈕 callback 在重新執行前觸發，這時可以安全地改 text_area 的值
    st.session_state["msg_input"] = text
    st.session_state.pop("judge", None)


def hand_to_grandma(text: str, result: dict) -> None:
    conv = store.new_conversation(first_message=text, judge=result)
    st.session_state["conv"] = conv
    st.switch_page(GRANDMA_PAGE)


# ---- 側邊欄：目前模式 ----
if bedrock.is_mock():
    st.sidebar.warning("🧪 MOCK 模式：不呼叫 Bedrock，回傳假資料")
else:
    st.sidebar.success(f"☁️ Bedrock：{bedrock.model_id()}")

# ---- 主畫面 ----
st.title("👵 Scam the Scammer")
st.caption("轉貼可疑訊息 → AI 判斷是否詐騙 → 交給 AI 阿嬤跟詐騙集團周旋、套出收款帳戶 → 彙整成銀行可疑帳戶情資")

samples = load_samples()
if samples:
    st.write("試試範例訊息：")
    cols = st.columns(len(samples))
    for col, s in zip(cols, samples):
        col.button(s["label"], on_click=fill_sample, args=(s["text"],), key=f"sample_{s['label']}")

text = st.text_area(
    "貼上收到的可疑訊息",
    key="msg_input",
    height=180,
    placeholder="例如：您好，我是投資老師的助理，保證獲利，加 LINE 領取飆股明牌…",
)

# 按鈕不能用 disabled=not text：Streamlit 的文字框要失去焦點才會更新值，
# 手動打字後按鈕還是停用狀態，第一下點擊會沒反應。改成按了再檢查。
if st.button("🔍 AI 判斷", type="primary"):
    if not text.strip():
        st.warning("請先貼上要判斷的訊息。")
    else:
        with st.spinner("AI 判斷中…"):
            st.session_state["judge"] = {"text": text.strip(), "result": judge_message(text)}

judged = st.session_state.get("judge")
# 輸入內容改過之後，舊的判斷結果就不再顯示
if judged and judged["text"] == text.strip():
    r = judged["result"]
    st.divider()
    if r["is_scam"]:
        st.error(f"### ⚠️ 高度疑似詐騙：{r['scam_type']}")
    else:
        st.success("### ✅ 看起來不像詐騙")
    st.metric("風險分數", f"{r['risk']} / 100")
    st.progress(r["risk"] / 100)
    st.write(f"**判斷理由：** {r['reason']}")
    source_label = {"llm": "Bedrock AI", "mock": "MOCK 假資料", "rule": "關鍵字規則（AI 備援）"}
    st.caption(f"判斷來源：{source_label.get(r.get('source'), r.get('source'))}")

    # switch_page 不能放在 on_click callback 裡，所以用按鈕回傳值判斷
    if r["is_scam"]:
        go = st.button("👵 交給阿嬤處理", type="primary")
    else:
        go = st.button("我還是覺得可疑，交給阿嬤處理")
    if go:
        hand_to_grandma(judged["text"], r)

st.divider()
st.caption(
    "本系統所有資料皆為模擬資料。彙整的情資僅作為銀行「第二類可疑帳戶」的監控參考，"
    "不等同警示帳戶（警示帳戶只能由司法警察機關通報）。"
)

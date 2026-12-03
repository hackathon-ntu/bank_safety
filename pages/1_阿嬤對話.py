"""阿嬤對話頁：左邊聊天（詐騙方由組員手動輸入），右邊即時情資欄。

對話狀態放在 st.session_state["conv"]（由首頁「交給阿嬤處理」建立），每回合同步寫入 data/intel.json。
"""

from __future__ import annotations

import re
from datetime import datetime

import streamlit as st

from core import bedrock, store
from core.grandma import bank_name, defang_url, grandma_reply, intel_completeness, merge_intel

st.set_page_config(page_title="阿嬤對話", page_icon="👵", layout="wide")

if bedrock.is_mock():
    st.sidebar.warning("🧪 MOCK 模式：不呼叫 Bedrock，回傳假資料")
else:
    st.sidebar.success(f"☁️ Bedrock：{bedrock.model_id()}")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def safe_md(text: str) -> str:
    """顯示不可信的文字：網址去武裝（避免誤點）、跳脫 Markdown / LaTeX 特殊字元、保留換行。"""
    text = re.sub(r"(?i)http", "hxxp", text)
    text = re.sub(r"(?i)www\.", "www[.]", text)
    text = re.sub(r"([\\`*_\[\]<>#|~$])", r"\\\1", text)
    return text.replace("\n", "  \n")


def code_span(value: str) -> str:
    return "`" + str(value).replace("`", "'") + "`"


def run_grandma_turn(conv: dict) -> None:
    result = grandma_reply(conv["messages"])
    conv["messages"].append(
        {"role": "grandma", "content": result["reply"], "ts": _now(), "source": result["source"]}
    )
    conv["intel"] = merge_intel(conv.get("intel"), result["intel"])
    store.save_conversation(conv)


def elapsed_text(conv: dict) -> str:
    """第一則到最後一則訊息經過的時間 = 拖住詐騙集團的時間。"""
    msgs = conv.get("messages") or []
    if len(msgs) < 2:
        return "0 秒"
    try:
        start = datetime.fromisoformat(msgs[0]["ts"])
        end = datetime.fromisoformat(msgs[-1]["ts"])
    except (KeyError, ValueError):
        return "—"
    secs = max(0, int((end - start).total_seconds()))
    return f"{secs // 60} 分 {secs % 60} 秒" if secs >= 60 else f"{secs} 秒"


# ---------------------------------------------------------------------------
# 沒有進行中的對話
# ---------------------------------------------------------------------------
conv = st.session_state.get("conv")
if conv is None:
    st.title("👵 阿嬤對話")
    st.info("目前沒有對話。可以先到首頁貼上可疑訊息，或直接在這裡開一場新對話（由你扮演詐騙方先開口）。")
    if st.button("⬅️ 回首頁貼訊息"):
        st.switch_page("app.py")
    if st.button("直接開新對話", type="primary"):
        st.session_state["conv"] = store.new_conversation()
        st.rerun()
    st.stop()

closed = conv.get("status") == store.CONV_CLOSED
st.title("👵 阿嬤 vs 🦹 詐騙集團")
st.caption(f"對話編號：{conv['id']}")

left, right = st.columns([3, 2], gap="large")

# ---------------------------------------------------------------------------
# 右邊：即時情資（先畫，阿嬤打字時右邊也看得到目前情資）
# ---------------------------------------------------------------------------
with right:
    st.subheader("🕵️ 即時情資")
    judge = conv.get("judge")
    if judge:
        st.caption(f"首頁判斷：{judge.get('scam_type')}｜風險 {judge.get('risk')} / 100")

    intel = conv.get("intel") or {}
    code = intel.get("bank_code")
    rows = [
        ("🏦 銀行代碼", f"{code}（{bank_name(code)}）" if code else None),
        ("💳 帳號", intel.get("account")),
        ("👤 戶名", intel.get("account_name")),
        ("💬 LINE ID", intel.get("line_id")),
        ("🔗 網址", defang_url(intel.get("url")) or None),
        ("🎭 話術類型", intel.get("scam_type")),
    ]
    table = "| 欄位 | 內容 |\n|---|---|\n" + "\n".join(
        f"| {label} | {code_span(v) if v else '—'} |" for label, v in rows
    )
    st.markdown(table)

    tactics = intel.get("tactics") or []
    st.markdown("**🧩 話術手法：** " + ("　".join(code_span(t) for t in tactics) if tactics else "—"))

    score = intel_completeness(intel)
    st.progress(score, text=f"情資完整度 {int(score * 100)}%")
    n_rounds = sum(1 for m in conv["messages"] if m["role"] == "scammer")
    st.markdown(f"**對話回合：** {n_rounds}　　**已拖住：** {elapsed_text(conv)}")

    last_grandma = next((m for m in reversed(conv["messages"]) if m["role"] == "grandma"), None)
    if last_grandma and last_grandma.get("source") == "fallback":
        st.warning("Bedrock 呼叫失敗，阿嬤先用預設台詞拖延。請檢查 .env 的 AWS 憑證或網路。")

    st.divider()
    if closed:
        st.success("這場對話已結束，情資已送交銀行情資後台。")
    elif st.button("📤 結束對話，送交銀行情資後台", type="primary"):
        conv["status"] = store.CONV_CLOSED
        store.save_conversation(conv)
        st.rerun()
    if st.button("🆕 開新對話"):
        st.session_state.pop("conv", None)
        st.session_state.pop("judge", None)
        st.switch_page("app.py")

# ---------------------------------------------------------------------------
# 左邊：聊天
# ---------------------------------------------------------------------------
with left:
    st.subheader("💬 對話")
    chat = st.container(height=520)
    with chat:
        for m in conv["messages"]:
            if m["role"] == "scammer":
                with st.chat_message("詐騙方", avatar="🦹"):
                    st.markdown(safe_md(m["content"]))
            else:
                with st.chat_message("阿嬤", avatar="👵"):
                    st.markdown(safe_md(m["content"]))

        # 詐騙方剛說完話 → 阿嬤回覆（從首頁進來時，會自動回應轉貼的第一則訊息）
        if conv["messages"] and conv["messages"][-1]["role"] == "scammer" and not closed:
            with st.chat_message("阿嬤", avatar="👵"):
                with st.spinner("阿嬤戴上老花眼鏡，慢慢打字中…"):
                    run_grandma_turn(conv)
            st.rerun()

    if not closed:
        with st.form("scammer_form", clear_on_submit=True):
            new_msg = st.text_area(
                "🦹 詐騙方訊息（由組員扮演詐騙集團手動輸入）",
                height=90,
                placeholder="在這裡輸入詐騙方要說的話，例如：阿嬤請匯到 822-99990000123456，戶名王小明",
            )
            sent = st.form_submit_button("送出", type="primary")
        if sent:
            if new_msg.strip():
                conv["messages"].append({"role": "scammer", "content": new_msg.strip(), "ts": _now()})
                store.save_conversation(conv)
                st.rerun()
            else:
                # 空白送出時一定要給回饋，不然使用者會以為按鍵壞了（框裡的灰字只是提示，不是內容）
                st.warning("請先在框裡輸入詐騙方的訊息再送出（灰色字只是範例提示，不會被送出）。")

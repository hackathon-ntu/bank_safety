"""阿嬤對話頁：左邊聊天（詐騙方由組員手動輸入），右邊即時情資欄。

對話狀態放在 st.session_state["conv"]（由首頁「交給阿嬤處理」建立），每回合同步寫入 data/intel.json。
在這一頁「直接開新對話」開的空對話只放在 session_state，等詐騙方送出第一則訊息才會存檔。
"""

from __future__ import annotations

import html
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


def code_span(value: str) -> str:
    return "`" + str(value).replace("`", "'") + "`"


# ---------------------------------------------------------------------------
# LINE 風格聊天室（只影響左邊聊天區的外觀）
# ---------------------------------------------------------------------------
LINE_CSS = """
<style>
.st-key-line_room {
  --line-bg: #8DABD8;
  --line-header: #2F3A4C;
  --line-green: #8DE055;
  --line-meta: #3E4F6B;
  font-family: -apple-system, "PingFang TC", "Noto Sans TC", "Microsoft JhengHei", sans-serif;
  background: var(--line-bg);
  border-radius: 14px;
  overflow: hidden;
  gap: 0 !important;
  box-shadow: 0 2px 10px rgba(47, 58, 76, .25);
}
.st-key-line_room [data-testid="stMarkdownContainer"] p { margin: 0; }
.line-header {
  display: flex; align-items: center; gap: 12px;
  background: var(--line-header); color: #fff;
  padding: 12px 16px; font-size: 16px;
}
.line-header .back { font-size: 22px; line-height: 1; opacity: .9; }
.line-header .name { font-weight: 600; flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.line-header .menu { font-size: 18px; opacity: .8; letter-spacing: 6px; }
.line-scroll {
  height: 470px; overflow-y: auto; padding: 12px 12px 22px;
  display: flex; flex-direction: column-reverse;   /* 永遠停在最新訊息 */
}
.line-date {
  align-self: center; margin: 4px 0 14px;
  background: rgba(47, 58, 76, .28); color: #fff;
  font-size: 12px; padding: 3px 12px; border-radius: 12px;
}
.line-empty { align-self: center; margin-top: 40%; color: #fff; font-size: 14px; text-align: center; }
.line-row { display: flex; align-items: flex-start; gap: 8px; margin-top: 10px; }
.line-row.cont { margin-top: 4px; }
.line-row.me { justify-content: flex-end; }
.line-avatar {
  width: 38px; height: 38px; flex: none; border-radius: 50%;
  background: #E9EEF6; display: grid; place-items: center; font-size: 21px;
}
.line-avatar.ghost { visibility: hidden; }
.line-col { display: flex; flex-direction: column; max-width: 72%; }
.line-name { color: #fff; font-size: 12px; margin: 0 0 4px 4px; }
.line-line { display: flex; align-items: flex-end; gap: 5px; }
.line-row.me .line-line { flex-direction: row-reverse; }
.line-bubble {
  position: relative; padding: 8px 12px; border-radius: 18px;
  font-size: 15px; line-height: 1.5; color: #1E1E1E;
  word-break: break-word; white-space: normal;
}
.line-row.them .line-bubble { background: #fff; }
.line-row.me .line-bubble { background: var(--line-green); }
/* 經典 LINE 的小尾巴：只有一串訊息的第一則有 */
.line-row.them:not(.cont) .line-bubble::before,
.line-row.me:not(.cont) .line-bubble::before {
  content: ""; position: absolute; top: 9px; width: 10px; height: 12px;
}
.line-row.them:not(.cont) .line-bubble::before {
  left: -6px; background: #fff; clip-path: polygon(100% 0, 0 15%, 100% 100%);
}
.line-row.me:not(.cont) .line-bubble::before {
  right: -6px; background: var(--line-green); clip-path: polygon(0 0, 100% 15%, 0 100%);
}
.line-meta { color: var(--line-meta); font-size: 10.5px; line-height: 1.3; white-space: nowrap; }
.line-row.me .line-meta { text-align: right; }
.line-typing { display: inline-flex; gap: 4px; padding: 12px 14px; }
.line-typing i {
  width: 7px; height: 7px; border-radius: 50%; background: #3B6B1F; opacity: .35;
  animation: line-dot 1.2s infinite;
}
.line-typing i:nth-child(2) { animation-delay: .2s; }
.line-typing i:nth-child(3) { animation-delay: .4s; }
@keyframes line-dot { 0%, 60%, 100% { opacity: .35; } 30% { opacity: 1; } }
@media (prefers-reduced-motion: reduce) { .line-typing i { animation: none; opacity: .7; } }

/* 底部輸入列 */
.st-key-line_room [data-testid="stForm"] {
  background: #fff; border: none; border-radius: 0; padding: 8px 10px;
}
/* 不管 Streamlit 是亮色或暗色主題，輸入列都維持 LINE 的白底深字 */
.st-key-line_room [data-testid="stForm"] [data-testid="stTextArea"] div {
  background: #F2F3F5 !important; border-color: transparent !important; border-radius: 18px;
}
.st-key-line_room [data-testid="stForm"] textarea {
  background: #F2F3F5 !important; color: #1E1E1E !important; caret-color: #06C755;
  -webkit-text-fill-color: #1E1E1E; font-size: 15px;
}
.st-key-line_room [data-testid="stForm"] textarea::placeholder { color: #8A929E; -webkit-text-fill-color: #8A929E; }
.st-key-line_room [data-testid="stForm"] [data-baseweb="textarea"]:focus-within {
  box-shadow: 0 0 0 2px #06C755 !important;
}
.st-key-line_room [data-testid="stFormSubmitButton"] button {
  background: #06C755; border: none; border-radius: 18px; color: #fff; font-weight: 600; width: 100%;
}
.st-key-line_room [data-testid="stFormSubmitButton"] button:hover { background: #05B04B; color: #fff; }
.st-key-line_room [data-testid="stFormSubmitButton"] button:focus-visible { outline: 3px solid #2F3A4C; }
.st-key-line_room [data-testid="stAlert"] { margin: 0 10px 10px; }
.line-closed { background: #fff; color: #5B6575; font-size: 13px; text-align: center; padding: 12px; }
</style>
"""

WEEKDAYS = "一二三四五六日"


def safe_html(text: str) -> str:
    """不可信文字 → HTML：先把網址去武裝（避免誤點），再跳脫 HTML，保留換行。"""
    text = re.sub(r"(?i)http", "hxxp", text)
    text = re.sub(r"(?i)www\.", "www[.]", text)
    return html.escape(text).replace("\n", "<br>")


def _parse_ts(m: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(m.get("ts", ""))
    except (TypeError, ValueError):
        return None


def line_time(m: dict) -> str:
    t = _parse_ts(m)
    if not t:
        return ""
    ampm = "上午" if t.hour < 12 else "下午"
    h = t.hour % 12 or 12
    return f"{ampm} {h}:{t.minute:02d}"


def line_room_html(conv: dict, typing: bool) -> str:
    msgs = conv.get("messages") or []
    intel = conv.get("intel") or {}
    peer = intel.get("line_id") or "詐騙方"
    parts = [
        '<div class="line-header"><span class="back" aria-hidden="true">‹</span>'
        f'<span class="name">🦹 {html.escape(peer)}</span>'
        '<span class="menu" aria-hidden="true">⋮</span></div>',
        '<div class="line-scroll" role="log" aria-label="對話紀錄"><div style="display:flex;flex-direction:column">',
    ]
    first_ts = _parse_ts(msgs[0]) if msgs else datetime.now()
    if first_ts:
        parts.append(
            f'<div class="line-date">{first_ts.month}/{first_ts.day}（{WEEKDAYS[first_ts.weekday()]}）</div>'
        )
    if not msgs:
        parts.append('<div class="line-empty">還沒有訊息<br>在下方以詐騙方身分輸入第一句</div>')

    prev_role = None
    for i, m in enumerate(msgs):
        cont = " cont" if m["role"] == prev_role else ""
        prev_role = m["role"]
        body = safe_html(m["content"])
        when = line_time(m)
        if m["role"] == "scammer":
            avatar = f'<div class="line-avatar{" ghost" if cont else ""}" aria-hidden="true">🦹</div>'
            name = "" if cont else f'<div class="line-name">{html.escape(peer)}</div>'
            parts.append(
                f'<div class="line-row them{cont}">{avatar}<div class="line-col">{name}'
                f'<div class="line-line"><div class="line-bubble">{body}</div>'
                f'<div class="line-meta">{when}</div></div></div></div>'
            )
        else:
            # 後面有詐騙方的訊息，代表對方已經讀了
            read = any(n["role"] == "scammer" for n in msgs[i + 1:])
            meta = ("已讀<br>" if read else "") + when
            parts.append(
                f'<div class="line-row me{cont}"><div class="line-col">'
                f'<div class="line-line"><div class="line-bubble">{body}</div>'
                f'<div class="line-meta">{meta}</div></div></div></div>'
            )
    if typing:
        cont = " cont" if prev_role == "grandma" else ""
        parts.append(
            f'<div class="line-row me{cont}"><div class="line-col"><div class="line-line">'
            '<div class="line-bubble line-typing" aria-label="阿嬤輸入中"><i></i><i></i><i></i></div>'
            '</div></div></div>'
        )
    parts.append("</div></div>")
    return "".join(parts)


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
        # 還沒有訊息的對話不會寫進 intel.json（store 會略過），送出第一則訊息才算一場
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
    st.markdown(LINE_CSS, unsafe_allow_html=True)
    # 詐騙方剛說完話 → 阿嬤要回覆（從首頁進來時，會自動回應轉貼的第一則訊息）
    needs_reply = bool(conv["messages"]) and conv["messages"][-1]["role"] == "scammer" and not closed

    with st.container(key="line_room"):
        st.markdown(line_room_html(conv, typing=needs_reply), unsafe_allow_html=True)
        if needs_reply:
            run_grandma_turn(conv)
            st.rerun()

        if closed:
            st.markdown('<div class="line-closed">對話已結束</div>', unsafe_allow_html=True)
        else:
            with st.form("scammer_form", clear_on_submit=True):
                c_input, c_send = st.columns([5, 1], vertical_alignment="center")
                new_msg = c_input.text_area(
                    "🦹 詐騙方訊息（由組員扮演詐騙集團手動輸入）",
                    label_visibility="collapsed",
                    height=68,
                    placeholder="以詐騙方身分輸入訊息，例如：阿嬤請匯到 822-99990000123456，戶名王小明",
                )
                sent = c_send.form_submit_button("送出", type="primary")
            if sent:
                if new_msg.strip():
                    conv["messages"].append({"role": "scammer", "content": new_msg.strip(), "ts": _now()})
                    store.save_conversation(conv)
                    st.rerun()
                else:
                    # 空白送出時一定要給回饋，不然使用者會以為按鍵壞了（框裡的灰字只是提示，不是內容）
                    st.warning("請先在框裡輸入詐騙方的訊息再送出（灰色字只是範例提示，不會被送出）。")
    st.caption("🦹 下方輸入框由組員扮演詐騙集團手動輸入；右邊綠色泡泡是 AI 阿嬤的回覆。")

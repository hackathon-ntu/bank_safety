"""臥底對話頁：左邊 LINE 風格聊天（詐騙方由組員手動輸入），右邊臥底角色與即時情資。

對話狀態放在 st.session_state["conv"]（由首頁「派臥底角色接手」建立），每回合同步寫入 data/intel.json。
conv["persona_id"] 是這場對話的臥底角色（core/personas.py），沒有就是王阿嬤。
在這一頁「直接開新對話」開的空對話只放在 session_state，等詐騙方送出第一則訊息才會存檔。

「詐騙方測試台詞」（data/scammer_test_lines.json）依詐騙類型與話術階段分組，
按一下就以詐騙方身分送出，demo 或測試時不用手打。
"""

from __future__ import annotations

import html
import json
from datetime import datetime
from pathlib import Path

import streamlit as st

from core import store
from core.grandma import bank_name, defang_url, grandma_reply, intel_completeness, merge_intel
from core.personas import DEFAULT_PERSONA, PERSONAS, get_persona
from core.phones import extract_phones, format_phone
from ui import line_ui, theme

st.set_page_config(page_title="臥底對話", layout="wide")
theme.apply()
theme.sidebar_mode()

LINE_KEY = "line_room"
SCAMMER_AVATAR = "騙"
TEST_LINES_PATH = Path(__file__).resolve().parent.parent / "data" / "scammer_test_lines.json"

# 這一頁自己的小元件：角色卡、測試台詞的階段標籤
st.markdown(
    f"""
<style>
.persona-card {{ display: flex; gap: .9rem; align-items: flex-start; padding: .2rem 0 .4rem; }}
.persona-card .mark {{
  flex: none; display: grid; place-items: center; width: 2.8rem; height: 2.8rem;
  border: 1px solid currentColor; outline: 1px solid currentColor; outline-offset: 2px;
  font-family: "Noto Serif TC", serif; font-weight: 700; font-size: 1.2rem;
}}
.persona-card .body {{ line-height: 1.65; min-width: 0; }}
.persona-card .name {{ font-family: "Noto Serif TC", serif; font-weight: 600; color: {theme.INK}; }}
.persona-card .meta {{ color: {theme.MUTED}; font-weight: 400; font-size: .9rem; }}
.persona-card .profile {{ color: {theme.MUTED}; font-size: .92rem; }}
.persona-card .scams {{ font-size: .9rem; margin-top: .25rem; }}
.persona-card .scams span {{
  display: inline-block; border: 1px solid {theme.STEEL}; padding: 0 .4rem; margin: 0 .3rem .25rem 0;
  font-size: .82rem; color: {theme.INK}; background: #fff;
}}
.stage-tag {{
  font-size: .82rem; color: {theme.MUTED}; border-left: 3px solid {theme.STEEL};
  padding-left: .45rem; margin-top: .55rem; white-space: nowrap;
}}
.stage-tag.hot {{ border-left-color: {theme.SEAL}; color: {theme.SEAL}; }}
/* 測試台詞按鈕：靠左、可換行，看起來像一則待送出的訊息 */
[class*="st-key-tl_"] button {{ justify-content: flex-start; text-align: left; padding: .35rem .7rem; min-height: 0; }}
[class*="st-key-tl_"] button p {{ text-align: left; font-size: .9rem; line-height: 1.5; white-space: normal; }}
</style>
""",
    unsafe_allow_html=True,
)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def code_span(value: str) -> str:
    return "`" + str(value).replace("`", "'") + "`"


def persona_label(pid: str) -> str:
    return get_persona(pid)["label"]


def persona_card_html(p: dict) -> str:
    color = p.get("avatar_color") or theme.INK
    scams = "".join(f"<span>{html.escape(s)}</span>" for s in p["typical_scams"])
    meta = p["label"].split("｜", 1)[-1]
    return (
        f'<div class="persona-card"><div class="mark" style="color:{html.escape(color)}" aria-hidden="true">'
        f'{html.escape(p["avatar_text"])}</div><div class="body">'
        f'<div class="name">{html.escape(p["name"])}<span class="meta">　{html.escape(meta)}</span></div>'
        f'<div class="profile">{html.escape(p["profile"])}</div>'
        f'<div class="scams">常遇到的詐騙：{scams}</div></div></div>'
    )


@st.cache_data
def load_test_lines(path: str = str(TEST_LINES_PATH)) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"stages": [], "scam_types": []}


def run_grandma_turn(conv: dict) -> None:
    result = grandma_reply(conv["messages"], persona_id=conv.get("persona_id") or DEFAULT_PERSONA)
    conv["messages"].append(
        {"role": "grandma", "content": result["reply"], "ts": _now(), "source": result["source"]}
    )
    conv["intel"] = merge_intel(conv.get("intel"), result["intel"])
    store.save_conversation(conv)


def send_scammer(text: str) -> None:
    """以詐騙方身分送出一則訊息（輸入框與測試台詞共用）。"""
    conv = st.session_state.get("conv")
    if not conv or conv.get("status") == store.CONV_CLOSED or not text.strip():
        return
    conv["messages"].append({"role": "scammer", "content": text.strip(), "ts": _now()})
    store.save_conversation(conv)


def set_persona(key: str) -> None:
    conv = st.session_state.get("conv")
    if conv is not None and st.session_state.get(key) in PERSONAS:
        conv["persona_id"] = st.session_state[key]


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
    theme.page_header(
        "臥底角色 vs 詐騙集團",
        "由專員把誘餌 LINE 帳號收到的訊息轉貼進來，臥底角色負責拖延並套出人頭帳戶、LINE ID、網址。",
    )
    st.info("目前沒有對話。可以先到首頁貼上可疑訊息，或直接在這裡開一場新對話（由你扮演詐騙方先開口）。")
    pick = st.selectbox("臥底角色", list(PERSONAS), format_func=persona_label, key="new_persona")
    st.markdown(persona_card_html(get_persona(pick)), unsafe_allow_html=True)
    c1, c2, _ = st.columns([1, 1, 3])
    if c1.button("直接開新對話", type="primary", use_container_width=True):
        # 還沒有訊息的對話不會寫進 intel.json（store 會略過），送出第一則訊息才算一場
        new_conv = store.new_conversation()
        new_conv["persona_id"] = pick
        st.session_state["conv"] = new_conv
        st.rerun()
    if c2.button("回首頁貼訊息", use_container_width=True):
        st.switch_page("app.py")
    st.stop()

if not conv.get("persona_id") or conv["persona_id"] not in PERSONAS:
    conv["persona_id"] = DEFAULT_PERSONA
persona = get_persona(conv["persona_id"])
closed = conv.get("status") == store.CONV_CLOSED
has_reply = any(m["role"] == "grandma" for m in conv["messages"])

theme.page_header(
    f"臥底對話：{persona['name']} 對 詐騙集團",
    "左邊是誘餌 LINE 帳號的對話（右側綠色泡泡是臥底角色），右邊是即時整理的情資。",
)
st.caption(f"對話編號：{conv['id']}")

left, right = st.columns([3, 2], gap="large")

# ---------------------------------------------------------------------------
# 右邊：臥底角色＋即時情資（先畫，臥底角色打字時右邊也看得到目前情資）
# ---------------------------------------------------------------------------
with right:
    theme.section("臥底角色")
    if not has_reply and not closed:
        st.selectbox(
            "臥底角色", list(PERSONAS), format_func=persona_label,
            index=list(PERSONAS).index(persona["id"]), key="persona_pick",
            on_change=set_persona, args=("persona_pick",),
            help="角色回第一句話之後就固定，同一個誘餌帳號不換人設。",
        )
    st.markdown(persona_card_html(persona), unsafe_allow_html=True)
    if has_reply:
        st.caption("角色已固定：同一個誘餌帳號全程用同一個人設，避免被識破。")

    theme.section("即時情資")
    judge = conv.get("judge")
    if judge:
        st.caption(f"首頁判斷：{judge.get('scam_type')}｜風險 {judge.get('risk')} / 100")

    intel = conv.get("intel") or {}
    code = intel.get("bank_code")
    rows = [
        ("銀行代碼", f"{code}（{bank_name(code)}）" if code else None),
        ("帳號", intel.get("account")),
        ("戶名", intel.get("account_name")),
        ("LINE ID", intel.get("line_id")),
        ("電話", "、".join(format_phone(p) for p in extract_phones(store.scammer_text(conv))) or None),
        ("網址", defang_url(intel.get("url")) or None),
        ("話術類型", intel.get("scam_type")),
    ]
    table = "| 欄位 | 內容 |\n|---|---|\n" + "\n".join(
        f"| {label} | {code_span(v) if v else '—'} |" for label, v in rows
    )
    st.markdown(table)

    tactics = intel.get("tactics") or []
    st.markdown("**話術手法：** " + ("　".join(code_span(t) for t in tactics) if tactics else "—"))

    score = intel_completeness(intel)
    st.progress(score, text=f"情資完整度 {int(score * 100)}%")
    n_rounds = sum(1 for m in conv["messages"] if m["role"] == "scammer")
    st.markdown(f"**對話回合：** {n_rounds}　　**已拖住：** {elapsed_text(conv)}")

    last_reply = next((m for m in reversed(conv["messages"]) if m["role"] == "grandma"), None)
    if last_reply and last_reply.get("source") == "fallback":
        st.warning("Bedrock 呼叫失敗，臥底角色先用預設台詞拖延。請檢查 .env 的 AWS 憑證或網路。")

    if last_reply and not closed:
        theme.section(f"複製{persona['name']}的回覆")
        st.code(last_reply["content"], language=None, wrap_lines=True)
        st.caption("按右上角複製，貼到誘餌 LINE 帳號送出")

    st.divider()
    if closed:
        st.success("這場對話已結束，情資已送交銀行情資後台。")
    elif st.button("結束對話，送交情資後台", type="primary"):
        conv["status"] = store.CONV_CLOSED
        store.save_conversation(conv)
        st.rerun()
    if st.button("開新對話"):
        st.session_state.pop("conv", None)
        st.session_state.pop("judge", None)
        st.switch_page("app.py")

# ---------------------------------------------------------------------------
# 左邊：聊天
# ---------------------------------------------------------------------------
with left:
    line_ui.inject_css(LINE_KEY)
    # 詐騙方剛說完話 → 臥底角色要回覆（從首頁進來時，會自動回應轉貼的第一則訊息）
    needs_reply = bool(conv["messages"]) and conv["messages"][-1]["role"] == "scammer" and not closed

    peer = (conv.get("intel") or {}).get("line_id") or "詐騙方"
    with st.container(key=LINE_KEY):
        st.markdown(
            line_ui.chat_html(
                conv["messages"],
                me_role="grandma",
                peer_name=peer,
                peer_avatar=SCAMMER_AVATAR,
                peer_avatar_color=theme.SEAL,
                typing="me" if needs_reply else None,
                typing_label=f"{persona['name']}輸入中",
                empty_text="還沒有訊息\n在下方以詐騙方身分輸入第一句，或從測試台詞挑一句",
            ),
            unsafe_allow_html=True,
        )
        if needs_reply:
            run_grandma_turn(conv)
            st.rerun()

        if closed:
            st.markdown(line_ui.closed_bar_html(), unsafe_allow_html=True)
        else:
            with st.form("scammer_form", clear_on_submit=True):
                c_input, c_send = st.columns([5, 1], vertical_alignment="center")
                new_msg = c_input.text_area(
                    "詐騙方訊息（由組員扮演詐騙集團手動輸入）",
                    label_visibility="collapsed",
                    height=68,
                    placeholder="以詐騙方身分輸入訊息，例如：請匯到 822-99990000123456，戶名王小明",
                )
                sent = c_send.form_submit_button("送出", type="primary")
            if sent:
                if new_msg.strip():
                    send_scammer(new_msg)
                    st.rerun()
                else:
                    # 空白送出時一定要給回饋，不然使用者會以為按鍵壞了（框裡的灰字只是提示，不是內容）
                    st.warning("請先在框裡輸入詐騙方的訊息再送出（灰色字只是範例提示，不會被送出）。")
    st.caption(f"輸入框由組員扮演詐騙集團；右側綠色泡泡是臥底角色「{persona['name']}」的回覆。")

    # ---- 詐騙方測試台詞：依詐騙類型分頁、依話術階段排列，按一下就以詐騙方身分送出 ----
    if not closed:
        data = load_test_lines()
        groups = data.get("scam_types") or []
        if groups:
            theme.section("詐騙方測試台詞")
            st.caption("依詐騙類型與話術階段整理（資料皆為虛構）。按一下台詞，就以詐騙方身分送出。")
            hot = {"給收款帳號", "給 LINE", "給網址"}  # 會吐出情資的階段，標籤用印章紅
            tabs = st.tabs([g["type"] for g in groups])
            for ti, (tab, group) in enumerate(zip(tabs, groups)):
                with tab:
                    stages = data.get("stages") or list(group["lines"])
                    for si, stage in enumerate(stages):
                        for li, line in enumerate(group["lines"].get(stage) or []):
                            c_tag, c_btn = st.columns([1, 5], vertical_alignment="top")
                            if li == 0:
                                cls = "stage-tag hot" if stage in hot else "stage-tag"
                                c_tag.markdown(f'<div class="{cls}">{html.escape(stage)}</div>',
                                               unsafe_allow_html=True)
                            c_btn.button(
                                line, key=f"tl_{ti}_{si}_{li}", use_container_width=True,
                                on_click=send_scammer, args=(line,),
                                help=f"{group['type']}・{stage}",
                            )

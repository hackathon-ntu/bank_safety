"""首頁＝反詐專員操作台：登錄詐騙線索（誘餌帳號收到的訊息、165 公開情資、民眾回報）→ AI 判斷 → 派臥底角色接手。

每個誘餌帳號固定綁一個臥底角色（core/personas.py：王阿嬤、林伯伯、陳小姐…），
專員依線索的詐騙類型挑最像「目標」的角色，詐騙方才會放心把收款資訊講出來。

民眾不會用到這一頁：民眾端是識詐 LINE bot（pages/3_阿嬤_民眾LINE.py 是它的模擬視窗）。

執行：streamlit run app.py
"""

from __future__ import annotations

import html
import json
from pathlib import Path

import streamlit as st

from core import bedrock, store
from core.judge import judge_message
from core.personas import DEFAULT_PERSONA, PERSONAS, get_persona
from ui import theme

st.set_page_config(page_title="Scam the Scammer｜專員操作台", layout="centered")
theme.apply()

SAMPLES_PATH = Path(__file__).parent / "data" / "sample_messages.json"
UNDERCOVER_PAGE = "pages/1_阿嬤對話.py"

# 誘餌帳號：一個帳號固定綁一個臥底角色（規格 R4.6，同一個帳號換人說話會被識破）
# MVP 先依角色順序產生 A、B、C…；正式版由誘餌帳號管理 S12 維護
DECOYS: dict[str, str] = {
    f"誘餌帳號 {chr(ord('A') + i)}": pid for i, pid in enumerate(PERSONAS)
}
LEAD_SOURCES = ["誘餌帳號收到的訊息", "民眾回報轉來的目標", "165 公開詐騙情資", "行內既有案件"]


def decoy_label(decoy_id: str) -> str:
    """誘餌帳號 A｜王阿嬤（72 歲・台中獨居長輩）"""
    p = get_persona(DECOYS[decoy_id])
    detail = p["label"].split("｜", 1)[-1]
    return f"{decoy_id}｜{p['name']}（{detail}）"


def judge_level(score: int) -> str:
    """AI 判斷的風險分數 → 印章等級（≥70 高、≥40 中，其餘低）。"""
    return "高" if score >= 70 else "中" if score >= 40 else "低"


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


def hand_to_undercover(text: str, result: dict) -> None:
    conv = store.new_conversation(first_message=text, judge=result)
    # 記下這條線索用哪個誘餌帳號（＝哪個臥底角色）、從哪裡來（風險評分會計算「涉及幾個誘餌帳號」）
    decoy_id = st.session_state.get("decoy_id") or next(iter(DECOYS))
    conv["decoy_id"] = decoy_id
    conv["persona_id"] = DECOYS.get(decoy_id, DEFAULT_PERSONA)
    conv["lead_source"] = st.session_state.get("lead_source") or LEAD_SOURCES[0]
    store.save_conversation(conv)
    st.session_state["conv"] = conv
    st.switch_page(UNDERCOVER_PAGE)


# ---- 側邊欄：目前模式 ----
theme.sidebar_mode()

# ---- 主畫面 ----
theme.page_header(
    "專員操作台",
    "登錄詐騙線索，交給 AI 判斷，再派臥底角色用誘餌帳號跟詐騙集團周旋、套出收款帳戶，"
    "彙整成第二類可疑帳戶情資，提供雷神使用。",
)
st.caption(
    "臥底對話：詐騙方與臥底角色的即時對話　｜　銀行情資後台：可疑帳戶審核與雷神串接　｜　"
    "民眾 LINE：民眾端識詐 bot 的模擬視窗　｜　網銀轉帳示意：轉帳當下的風險提示"
)

theme.section("一、指派誘餌帳號")
c_decoy, c_src = st.columns([3, 2])
decoy_id = c_decoy.selectbox("使用的誘餌帳號", list(DECOYS), format_func=decoy_label, key="decoy_id")
c_src.selectbox("線索來源", LEAD_SOURCES, key="lead_source")

persona = get_persona(DECOYS.get(decoy_id))
st.markdown(
    f"""
<div style="display:flex;gap:1rem;align-items:flex-start;padding:.6rem 0 .2rem;">
  <div style="flex:none;display:grid;place-items:center;width:2.8rem;height:2.8rem;border:1px solid {theme.INK};
       font-family:'Noto Serif TC',serif;font-weight:700;font-size:1.2rem;color:{theme.INK};">{html.escape(persona['avatar_text'])}</div>
  <div style="line-height:1.65;">
    <div style="font-family:'Noto Serif TC',serif;font-weight:600;">{html.escape(persona['name'])}
      <span style="color:{theme.MUTED};font-weight:400;font-size:.9rem;">　{html.escape(persona['label'].split('｜', 1)[-1])}</span></div>
    <div style="color:{theme.MUTED};font-size:.92rem;">{html.escape(persona['profile'])}</div>
    <div style="font-size:.9rem;margin-top:.2rem;">適合的線索類型：{html.escape('、'.join(persona['typical_scams']))}</div>
  </div>
</div>
""",
    unsafe_allow_html=True,
)

theme.section("二、登錄線索")
samples = load_samples()
if samples:
    st.caption("範例訊息")
    cols = st.columns(len(samples))
    for col, s in zip(cols, samples):
        col.button(s["label"], on_click=fill_sample, args=(s["text"],), key=f"sample_{s['label']}", width="stretch")

text = st.text_area(
    "貼上詐騙方傳來的第一則訊息",
    key="msg_input",
    height=180,
    placeholder="例如：您好，我是投資老師的助理，保證獲利，加 LINE 領取飆股明牌…",
)

# 按鈕不能用 disabled=not text：Streamlit 的文字框要失去焦點才會更新值，
# 手動打字後按鈕還是停用狀態，第一下點擊會沒反應。改成按了再檢查。
if st.button("AI 判斷", type="primary"):
    if not text.strip():
        st.warning("請先貼上要判斷的訊息。")
    else:
        with st.spinner("AI 判斷中…"):
            st.session_state["judge"] = {"text": text.strip(), "result": judge_message(text)}

judged = st.session_state.get("judge")
# 輸入內容改過之後，舊的判斷結果就不再顯示
if judged and judged["text"] == text.strip():
    r = judged["result"]
    theme.section("三、判斷結果")
    seal_col, verdict_col = st.columns([1, 4], vertical_alignment="center")
    with seal_col:
        st.markdown(theme.seal(judge_level(int(r["risk"])), int(r["risk"])), unsafe_allow_html=True)
    with verdict_col:
        if r["is_scam"]:
            st.error(f"高度疑似詐騙：{r['scam_type']}")
        else:
            st.success("看起來不像詐騙")
    st.metric("風險分數", f"{r['risk']} / 100")
    st.markdown(f"**判斷理由**　{r['reason']}")
    source_label = {"llm": "Bedrock AI", "mock": "模擬資料", "rule": "關鍵字規則（AI 備援）"}
    st.caption(f"判斷來源：{source_label.get(r.get('source'), r.get('source'))}")

    matches = r["is_scam"] and r.get("scam_type") and any(
        r["scam_type"] in t or t in r["scam_type"] for t in persona["typical_scams"]
    )
    if r["is_scam"] and not matches:
        better = [p["name"] for p in PERSONAS.values()
                  if r.get("scam_type") and any(r["scam_type"] in t or t in r["scam_type"] for t in p["typical_scams"])]
        if better:
            st.caption(f"這類線索較適合的角色：{'、'.join(better)}（可在上方改選誘餌帳號）")

    # switch_page 不能放在 on_click callback 裡，所以用按鈕回傳值判斷
    if r["is_scam"]:
        go = st.button("派臥底角色接手", type="primary")
    else:
        go = st.button("仍要派臥底角色接手")
    if go:
        hand_to_undercover(judged["text"], r)

st.divider()
st.caption(
    "本系統所有資料皆為模擬資料。彙整的情資僅作為銀行「第二類可疑帳戶」的監控參考，"
    "不等同警示帳戶（警示帳戶只能由司法警察機關通報）。"
)

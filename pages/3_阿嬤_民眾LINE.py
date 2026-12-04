"""民眾版阿嬤（模擬 LINE 視窗）：民眾把可疑訊息／截圖／聊天記錄檔傳給阿嬤，阿嬤回覆是不是詐騙。

這一頁只是「假的 LINE 聊天室」，用來展示；真正上線會接 LINE 官方帳號 Messaging API，
判斷邏輯都在 core/citizen.py，webhook 可以直接共用。
對話只放在 st.session_state（每個瀏覽器分頁一份），詐騙方的聯絡方式會以「民眾回報」存進情資庫。
"""

from __future__ import annotations

import uuid
from datetime import datetime

import streamlit as st

from core import bedrock, citizen
from ui import line_ui

st.set_page_config(page_title="阿嬤（民眾 LINE）", page_icon="👵", layout="centered")

if bedrock.is_mock():
    st.sidebar.warning("🧪 MOCK 模式：不呼叫 Bedrock，回傳假資料")
else:
    st.sidebar.success(f"☁️ Bedrock：{bedrock.model_id()}")

LINE_KEY = "citizen_line"
ME, GRANDMA = "citizen", "grandma"

# 展示用的假訊息：帳號 9999 開頭、LINE ID @demo_…、網域 .example、電話 0900-000-00x，全部都是假的
SAMPLES: list[tuple[str, str]] = [
    ("假投資", "您好～我是股市林老師的助理🌹 老師帶大家投資飆股，保證獲利、穩賺不賠！"
              "加老師 LINE：@demo_stock777，先匯 5 萬入金到 822-99990000777888 就能開始。"),
    ("解除分期", "您好，這裡是購物網站客服。因為系統設定錯誤，您的訂單被設成 12 期分期付款，每個月會重複扣款。"
                "請立即到 ATM 依照指示操作解除，有問題請撥 0900-000-002。"),
    ("假檢警", "這裡是台北地檢署，你的帳戶涉及洗錢案件，偵查不公開，不能告訴家人。"
              "請馬上把存款轉入法院監管帳戶 700-99990000333444，承辦檢察官專線 02-2000-0003。"),
    # 新手法：冒充健保署「退費」，要你加 LINE 再到提款機操作（不在既有的詐騙類型裡，給新型手法偵測用）
    ("健保退費①", "【健保署通知】您有一筆溢繳的健保費 3,280 元尚未退還，請加 LINE @demo_nhi_refund 由專員協助，"
                 "到提款機依指示操作即可入帳。退費查詢 https://nhi-refund.example/q"),
    ("健保退費②", "健保署您好，系統查到您去年的健保費繳了兩次，可退 2,460 元。請加官方 LINE：@demo_nhi_back，"
                 "專員會教您到提款機操作退費，今天內沒辦理就視同放棄喔。"),
    ("健保退費③", "您好，這裡是健保署退費中心，您有溢繳的健保費 1,860 元可以退。"
                 "請撥 0900-000-001 或加 LINE @demo_nhi_center，專員帶您到提款機辦理退費。"),
]

IMAGE_TYPES = ("png", "jpg", "jpeg", "webp")

# 圖文選單：三個大按鈕
RICH_MENU_CSS = """
<style>
.st-key-rich_menu button { min-height: 64px; font-size: 17px; font-weight: 600; border-radius: 12px; }
.st-key-rich_menu a { min-height: 64px; font-size: 17px; font-weight: 600; border-radius: 12px; }
</style>
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _init_state() -> None:
    if "citizen_uid" not in st.session_state:
        st.session_state["citizen_uid"] = f"web-{uuid.uuid4().hex}"
    if "citizen_chat" not in st.session_state:
        # 第一次加好友：阿嬤送出歡迎訊息
        st.session_state["citizen_chat"] = [{"role": GRANDMA, "content": citizen.WELCOME_MESSAGE, "ts": _now()}]
    st.session_state.setdefault("citizen_pending", None)


def say(role: str, content: str, kind: str = "text") -> None:
    st.session_state["citizen_chat"].append({"role": role, "content": content, "ts": _now(), "kind": kind})


def send_text(text: str) -> None:
    say(ME, text)
    st.session_state["citizen_pending"] = {"type": "text", "text": text}


def rich_menu_reply(label: str, answer: str) -> None:
    # 在 LINE 裡點圖文選單，等於民眾送出那個按鈕的文字
    say(ME, label)
    say(GRANDMA, answer)


def run_pending(pending: dict) -> None:
    uid = st.session_state["citizen_uid"]
    if pending["type"] == "image":
        result = citizen.check_image(pending["data"], pending["format"], uid)
    elif pending["type"] == "file":
        result = citizen.check_file(pending["data"], uid)
    else:
        result = citizen.check_text(pending["text"], uid)
    say(GRANDMA, result["reply"])
    st.session_state["citizen_last"] = result


_init_state()
chat = st.session_state["citizen_chat"]
pending = st.session_state["citizen_pending"]

st.title("👵 阿嬤（民眾版 LINE）")
st.caption("📱 這是模擬的 LINE 視窗（展示用）；真正上線會接 LINE 官方帳號 Messaging API。")

# ---------------------------------------------------------------------------
# 聊天室
# ---------------------------------------------------------------------------
line_ui.inject_css(LINE_KEY, height=520)
with st.container(key=LINE_KEY):
    st.markdown(
        line_ui.chat_html(
            chat,
            me_role=ME,
            peer_name="阿嬤",
            peer_avatar="👵",
            typing="peer" if pending else None,
            typing_label="阿嬤輸入中",
            empty_text="把奇怪的訊息傳給阿嬤看看",
        ),
        unsafe_allow_html=True,
    )
    if pending:
        st.session_state["citizen_pending"] = None
        run_pending(pending)
        st.rerun()

    with st.form("citizen_form", clear_on_submit=True):
        c_input, c_send = st.columns([5, 1], vertical_alignment="center")
        new_msg = c_input.text_area(
            "傳給阿嬤的訊息",
            label_visibility="collapsed",
            height=68,
            placeholder="把奇怪的訊息貼在這裡，或打字告訴阿嬤對方說了什麼",
            key="citizen_input",
        )
        sent = c_send.form_submit_button("送出", type="primary")
    if sent:
        if new_msg.strip():
            send_text(new_msg.strip())
            st.rerun()
        else:
            st.warning("請先在框裡輸入訊息再送出（灰色字只是提示）。")

# ---------------------------------------------------------------------------
# 圖文選單（rich menu）
# ---------------------------------------------------------------------------
st.markdown(RICH_MENU_CSS, unsafe_allow_html=True)
with st.container(key="rich_menu"):
    m1, m2, m3 = st.columns(3)
    if m1.button("幫我看這則訊息", width="stretch"):
        rich_menu_reply("幫我看這則訊息", citizen.HOW_TO_SEND)
        st.rerun()
    if m2.button("怎麼截圖？", width="stretch"):
        rich_menu_reply("怎麼截圖？", citizen.HOW_TO_SCREENSHOT)
        st.rerun()
    m3.link_button("📞 打給 165", "tel:165", width="stretch")
st.caption("「打給 165」在手機上會直接撥號給 165 反詐騙諮詢專線（免付費）。")

# ---------------------------------------------------------------------------
# 傳截圖或聊天記錄檔
# ---------------------------------------------------------------------------
with st.expander("📎 傳截圖或 LINE 聊天記錄檔（.txt）", expanded=False):
    with st.form("citizen_upload", clear_on_submit=True):
        up = st.file_uploader(
            "截圖（png / jpg / webp）或 LINE「傳送聊天記錄」匯出的 .txt",
            type=[*IMAGE_TYPES, "txt"],
        )
        sent_file = st.form_submit_button("傳給阿嬤")
    if sent_file:
        if up is None:
            st.warning("請先選一張截圖或一個 .txt 檔。")
        else:
            ext = up.name.rsplit(".", 1)[-1].lower() if "." in up.name else ""
            data = up.getvalue()
            if ext in IMAGE_TYPES:
                say(ME, "📷 [截圖]", kind="image")
                st.session_state["citizen_pending"] = {"type": "image", "data": data, "format": ext}
            else:
                say(ME, f"📄 [聊天記錄檔] {up.name}", kind="file")
                st.session_state["citizen_pending"] = {"type": "file", "data": data}
            st.rerun()

# ---------------------------------------------------------------------------
# 展示用範例（全部是假資料）
# ---------------------------------------------------------------------------
st.markdown("**🧪 展示用範例訊息**（假資料，點一下就會傳給阿嬤）")
cols = st.columns(3)
for i, (label, text) in enumerate(SAMPLES):
    if cols[i % 3].button(label, key=f"sample_{i}", width="stretch"):
        send_text(text)
        st.rerun()

c_reset, _ = st.columns([1, 2])
if c_reset.button("🧹 清除聊天紀錄"):
    for k in ("citizen_chat", "citizen_pending", "citizen_last"):
        st.session_state.pop(k, None)
    st.rerun()

last = st.session_state.get("citizen_last")
if last and last.get("report"):
    st.caption("🗂️ 阿嬤已把對方的帳號／聯絡方式記成「民眾回報」，送到銀行情資後台（不含你的個人資料）。")

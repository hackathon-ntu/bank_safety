"""民眾版阿嬤（模擬 LINE 視窗）：民眾把可疑訊息／截圖／聊天記錄檔傳給阿嬤，阿嬤回覆是不是詐騙。

這一頁只是「假的 LINE 聊天室」，用來展示；真正上線會接 LINE 官方帳號 Messaging API，
判斷邏輯都在 core/citizen.py，webhook 可以直接共用。
對話只放在 st.session_state（每個瀏覽器分頁一份），詐騙方的聯絡方式會以「民眾回報」存進情資庫。
"""

from __future__ import annotations

import html
import uuid
from datetime import datetime

import streamlit as st

from core import citizen
from ui import line_ui, theme

st.set_page_config(page_title="阿嬤（民眾 LINE）", layout="centered")
theme.apply()
theme.sidebar_mode()

LINE_KEY = "citizen_line"
ME, GRANDMA = "citizen", "grandma"

# 展示用情境：依「誰常被騙」分組。全部是假資料：
#   帳號 9999 開頭、LINE ID @demo_…、網域 .example、電話 0900-000-0xx
# 每組：(id, 對象, 常見手法說明, [(按鈕文字, 訊息), ...])
SAMPLE_GROUPS: list[tuple[str, str, str, list[tuple[str, str]]]] = [
    ("elder", "長輩", "假檢警、假冒親友：用公權力或親情施壓，要求不能告訴家人。", [
        ("假檢警", "這裡是台北地檢署，你的帳戶涉及洗錢案件，偵查不公開，不能告訴家人。"
                  "請馬上把存款轉入法院監管帳戶 700-99990000333444，承辦檢察官專線 0900-000-003。"),
        ("假冒親友", "阿嬤，是我啦，我換號碼了，新的 LINE 是 @demo_grandson_new。我騎車出車禍要賠對方醫藥費，"
                    "急用 8 萬，先匯到 812-99990000246810，晚點還你，先不要跟我爸媽說。"),
    ]),
    ("retiree", "退休族", "假投資：老師帶飆股、保證獲利，鎖定手上有退休金的人。", [
        ("假投資", "您好～我是股市林老師的助理，老師帶大家投資飆股，保證獲利、穩賺不賠！"
                  "加老師 LINE：@demo_stock777，先匯 5 萬入金到 822-99990000777888 就能開始。"),
    ]),
    ("office", "上班族", "解除分期、假網拍：常網購的人最常接到「重複扣款」「賣場要認證」。", [
        ("解除分期", "您好，這裡是購物網站客服。因為系統設定錯誤，您的訂單被設成 12 期分期付款，每個月會重複扣款。"
                    "請立即到 ATM 依照指示操作解除，有問題請撥 0900-000-002。"),
        ("假網拍", "您好，我是網拍平台客服。買家反映無法下單，您的賣場尚未完成金流簽署，"
                  "請點擊 https://shop-verify.example/sign 並加 LINE @demo_shop_cs，由專員協助認證。"),
    ]),
    ("student", "大學生", "假求職、人頭帳戶：高薪打工、「出租帳戶」，被騙之後自己也變成人頭。", [
        ("假求職", "【校園兼職】在家工作日領 3,000，打字員免經驗！加 LINE @demo_job_easy 報名，"
                  "錄取後要先寄存摺和提款卡給公司做薪資轉帳設定。"),
        ("人頭帳戶", "同學你好，公司在收帳戶做金流，提供帳戶一個月租金 2 萬，保證合法。"
                    "只要提供提款卡和密碼就好，加賴 @demo_rent_acct 詳談，今天內名額有限。"),
    ]),
    ("homemaker", "家庭主婦", "刷單：在家用手機按讚做任務賺佣金，先儲值才能領錢。", [
        ("刷單", "姐姐您好～在家用手機幫商家按讚刷單，一單佣金 50 元，日領現金！"
                "先儲值 2,000 到 700-99990000135790 開通任務，加 LINE @demo_task_mom 帶你做。"),
    ]),
    ("dating", "交友軟體使用者", "感情詐騙＋投資：先培養感情，再帶你進「穩賺」的平台。", [
        ("感情詐騙投資", "寶貝，認識你這幾個月我真的很想你。我叔叔在做加密貨幣平台，有內線消息保證獲利，"
                        "你先到 https://coin-love.example 註冊，入金 3 萬到 822-99990000975310，我們一起存結婚基金。"),
    ]),
    # 新手法：冒充健保署「退費」，要你加 LINE 再到提款機操作（不在既有的詐騙類型裡，給新型手法偵測用，至少要 3 則）
    ("nhi", "各年齡・新手法", "健保退費：冒充健保署說有溢繳要退，引導加 LINE 到提款機操作。", [
        ("健保退費 一", "【健保署通知】您有一筆溢繳的健保費 3,280 元尚未退還，請加 LINE @demo_nhi_refund 由專員協助，"
                      "到提款機依指示操作即可入帳。退費查詢 https://nhi-refund.example/q"),
        ("健保退費 二", "健保署您好，系統查到您去年的健保費繳了兩次，可退 2,460 元。請加官方 LINE：@demo_nhi_back，"
                      "專員會教您到提款機操作退費，今天內沒辦理就視同放棄喔。"),
        ("健保退費 三", "您好，這裡是健保署退費中心，您有溢繳的健保費 1,860 元可以退。"
                      "請撥 0900-000-001 或加 LINE @demo_nhi_center，專員帶您到提款機辦理退費。"),
    ]),
    ("normal", "對照組", "一般訊息：沒有詐騙跡象，看阿嬤會不會亂報。", [
        ("社區通知", "社區管委會通知：本週六上午 9 點進行水塔清洗，當天停水約 3 小時，請住戶提前儲水，謝謝配合。"),
    ]),
]
SAMPLES: dict[str, str] = {f"{gid}_{i}": text for gid, _, _, items in SAMPLE_GROUPS for i, (_, text) in enumerate(items)}

IMAGE_TYPES = ("png", "jpg", "jpeg", "webp")

# 圖文選單：三個大按鈕
RICH_MENU_CSS = """
<style>
.st-key-rich_menu button, .st-key-rich_menu a {
  min-height: 60px; font-size: 17px; font-weight: 600; border-radius: 4px;
}
/* 情境分組：左邊是對象（襯線字）、右邊是手法說明與按鈕，組與組之間只用細線分開 */
.st-key-samples .who { font-family: "Noto Serif TC", serif; font-weight: 600; font-size: 1rem; color: #14213D; }
.st-key-samples .how { color: #5A6578; font-size: .88rem; line-height: 1.5; margin: 0 0 .35rem; }
.st-key-samples [class*="st-key-grp_"] { border-top: 1px solid #C9D1DB; padding-top: .55rem; }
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

theme.page_header(
    "阿嬤（民眾版 LINE）",
    "民眾把可疑訊息、截圖或聊天記錄檔傳給阿嬤，阿嬤用口語回覆是不是詐騙。"
    "下面是模擬的 LINE 視窗（展示用）；真正上線會接 LINE 官方帳號 Messaging API。",
)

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
            peer_avatar="嬤",
            header_name="阿嬤",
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
    if m2.button("怎麼截圖", width="stretch"):
        rich_menu_reply("怎麼截圖", citizen.HOW_TO_SCREENSHOT)
        st.rerun()
    m3.link_button("打給 165", "tel:165", width="stretch")
st.caption("「打給 165」在手機上會直接撥號給 165 反詐騙諮詢專線（免付費）。")

# ---------------------------------------------------------------------------
# 傳截圖或聊天記錄檔
# ---------------------------------------------------------------------------
with st.expander("傳截圖或 LINE 聊天記錄檔（.txt）", expanded=False):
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
                say(ME, "[截圖]", kind="image")
                st.session_state["citizen_pending"] = {"type": "image", "data": data, "format": ext}
            else:
                say(ME, f"[聊天記錄檔] {up.name}", kind="file")
                st.session_state["citizen_pending"] = {"type": "file", "data": data}
            st.rerun()

# ---------------------------------------------------------------------------
# 展示用情境（全部是假資料）：依常被鎖定的對象分組
# ---------------------------------------------------------------------------
theme.section("展示用情境：誰最常被騙")
st.caption("不只長輩，學生、上班族、退休族都是詐騙集團的目標。點一下，範例訊息就會傳給阿嬤（全部是假資料）。")
with st.container(key="samples"):
    for gid, who, how, items in SAMPLE_GROUPS:
        with st.container(key=f"grp_{gid}"):
            c_who, c_body = st.columns([1, 3])
            c_who.markdown(f'<div class="who">{html.escape(who)}</div>', unsafe_allow_html=True)
            c_body.markdown(f'<p class="how">{html.escape(how)}</p>', unsafe_allow_html=True)
            btn_cols = c_body.columns(3)
            for i, (label, text) in enumerate(items):
                if btn_cols[i % 3].button(label, key=f"sample_{gid}_{i}", width="stretch"):
                    send_text(text)
                    st.rerun()

st.write("")
c_reset, _ = st.columns([1, 2])
if c_reset.button("清除聊天紀錄"):
    for k in ("citizen_chat", "citizen_pending", "citizen_last"):
        st.session_state.pop(k, None)
    st.rerun()

last = st.session_state.get("citizen_last")
if last and last.get("report"):
    st.caption("阿嬤已把對方的帳號、聯絡方式記成「民眾回報」，送到銀行情資後台（不含你的個人資料）。")

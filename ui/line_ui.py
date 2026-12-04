"""經典 LINE 聊天室外觀（假的 LINE 視窗，不是真的串 LINE）。

臥底阿嬤頁（pages/1）與民眾版阿嬤頁（pages/3）共用：
    inject_css(key)          把 CSS 注入頁面（只作用在 st.container(key=key) 裡面）
    chat_html(messages, ...) 產生聊天室 HTML（頁首、日期、泡泡、已讀、打字中）

messages 格式：[{"role": "...", "content": "文字", "ts": "ISO 時間", "kind": "text" | "image" | "file"}]
其中 role == me_role 的訊息畫在右邊（綠色泡泡、已讀＋時間），其他都當成對方（左邊、頭像＋名字、白色泡泡）。

所有訊息內容都當成不可信文字：先把網址去武裝（http → hxxp、www. → www[.]），再跳脫 HTML。

不用 emoji：頭像是「彩色圓形＋一個字」（例如臥底角色的「嬤」「林」、詐騙方的「騙」），
頁首、頭像、照片／檔案泡泡裡的 emoji 一律去掉（照片泡泡顯示「[截圖]」這類文字）。
"""

from __future__ import annotations

import html
import re
from datetime import datetime
from typing import Any

WEEKDAYS = "一二三四五六日"

DEFAULT_AVATAR_COLOR = "#7A8699"

# 常見 emoji 範圍（含國旗、變體選擇符、零寬連接符）；只用在頁首、頭像、照片泡泡這些「介面文字」
EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\U0001F1E6-\U0001F1FF\u2600-\u27BF\u2B00-\u2BFF\u2300-\u23FF"
    "\uFE0E\uFE0F\u200D\u20E3]"
)


def strip_emoji(text: Any) -> str:
    """去掉 emoji 並整理多餘空白。"""
    return re.sub(r"\s{2,}", " ", EMOJI_RE.sub("", str(text))).strip()


def avatar_text(avatar: Any, fallback_name: str = "") -> str:
    """頭像上的字：去掉 emoji 後取前 2 個字；空的就用名字第一個字。"""
    t = strip_emoji(avatar)[:2]
    if not t:
        t = strip_emoji(fallback_name)[:1] or "友"
    return t


def _safe_color(color: str | None) -> str:
    return color if color and re.fullmatch(r"#[0-9A-Fa-f]{3,8}", color) else DEFAULT_AVATAR_COLOR

# __KEY__ 會被換成 st.container 的 key，讓 CSS 只影響這個聊天室
_CSS_TEMPLATE = """
<style>
.st-key-__KEY__ {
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
.st-key-__KEY__ [data-testid="stMarkdownContainer"] p { margin: 0; }
.st-key-__KEY__ .line-header {
  display: flex; align-items: center; gap: 12px;
  background: var(--line-header); color: #fff;
  padding: 12px 16px; font-size: 16px;
}
.st-key-__KEY__ .line-header .back { font-size: 22px; line-height: 1; opacity: .9; }
.st-key-__KEY__ .line-header .name { font-weight: 600; flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.st-key-__KEY__ .line-header .menu { font-size: 18px; opacity: .8; letter-spacing: 6px; }
.st-key-__KEY__ .line-scroll {
  height: __HEIGHT__px; overflow-y: auto; padding: 12px 12px 22px;
  display: flex; flex-direction: column-reverse;   /* 永遠停在最新訊息 */
}
.st-key-__KEY__ .line-date {
  align-self: center; margin: 4px 0 14px;
  background: rgba(47, 58, 76, .28); color: #fff;
  font-size: 12px; padding: 3px 12px; border-radius: 12px;
}
.st-key-__KEY__ .line-empty { align-self: center; margin-top: 40%; color: #fff; font-size: 14px; text-align: center; }
.st-key-__KEY__ .line-row { display: flex; align-items: flex-start; gap: 8px; margin-top: 10px; }
.st-key-__KEY__ .line-row.cont { margin-top: 4px; }
.st-key-__KEY__ .line-row.me { justify-content: flex-end; }
.st-key-__KEY__ .line-avatar {
  width: 38px; height: 38px; flex: none; border-radius: 50%;
  background: #7A8699; color: #fff; display: grid; place-items: center;
  font-size: 16px; font-weight: 700; line-height: 1; letter-spacing: 0;
  box-shadow: inset 0 0 0 2px rgba(255, 255, 255, .55);
}
.st-key-__KEY__ .line-avatar.ghost { visibility: hidden; }
.st-key-__KEY__ .line-col { display: flex; flex-direction: column; max-width: 72%; }
.st-key-__KEY__ .line-name { color: #fff; font-size: 12px; margin: 0 0 4px 4px; }
.st-key-__KEY__ .line-line { display: flex; align-items: flex-end; gap: 5px; }
.st-key-__KEY__ .line-row.me .line-line { flex-direction: row-reverse; }
.st-key-__KEY__ .line-bubble {
  position: relative; padding: 8px 12px; border-radius: 18px;
  font-size: 15px; line-height: 1.5; color: #1E1E1E;
  word-break: break-word; white-space: normal;
}
.st-key-__KEY__ .line-row.them .line-bubble { background: #fff; }
.st-key-__KEY__ .line-row.me .line-bubble { background: var(--line-green); }
/* 經典 LINE 的小尾巴：只有一串訊息的第一則有 */
.st-key-__KEY__ .line-row.them:not(.cont) .line-bubble::before,
.st-key-__KEY__ .line-row.me:not(.cont) .line-bubble::before {
  content: ""; position: absolute; top: 9px; width: 10px; height: 12px;
}
.st-key-__KEY__ .line-row.them:not(.cont) .line-bubble::before {
  left: -6px; background: #fff; clip-path: polygon(100% 0, 0 15%, 100% 100%);
}
.st-key-__KEY__ .line-row.me:not(.cont) .line-bubble::before {
  right: -6px; background: var(--line-green); clip-path: polygon(0 0, 100% 15%, 0 100%);
}
/* 照片／檔案訊息：LINE 的圖片沒有泡泡底色，這裡用灰色方塊代替 */
.st-key-__KEY__ .line-row .line-bubble.line-photo {
  background: #E4E8EE; color: #3E4F6B; border-radius: 12px;
  min-width: 120px; min-height: 84px; display: grid; place-items: center; text-align: center;
}
.st-key-__KEY__ .line-row .line-bubble.line-photo::before { display: none; }
.st-key-__KEY__ .line-meta { color: var(--line-meta); font-size: 10.5px; line-height: 1.3; white-space: nowrap; }
.st-key-__KEY__ .line-row.me .line-meta { text-align: right; }
.st-key-__KEY__ .line-typing { display: inline-flex; gap: 4px; padding: 12px 14px; }
.st-key-__KEY__ .line-typing i {
  width: 7px; height: 7px; border-radius: 50%; background: #3B6B1F; opacity: .35;
  animation: line-dot 1.2s infinite;
}
.st-key-__KEY__ .line-typing i:nth-child(2) { animation-delay: .2s; }
.st-key-__KEY__ .line-typing i:nth-child(3) { animation-delay: .4s; }
@keyframes line-dot { 0%, 60%, 100% { opacity: .35; } 30% { opacity: 1; } }
@media (prefers-reduced-motion: reduce) { .st-key-__KEY__ .line-typing i { animation: none; opacity: .7; } }

/* 底部輸入列 */
.st-key-__KEY__ [data-testid="stForm"] {
  background: #fff; border: none; border-radius: 0; padding: 8px 10px;
}
/* 不管 Streamlit 是亮色或暗色主題，輸入列都維持 LINE 的白底深字 */
.st-key-__KEY__ [data-testid="stForm"] [data-testid="stTextArea"] div {
  background: #F2F3F5 !important; border-color: transparent !important; border-radius: 18px;
}
.st-key-__KEY__ [data-testid="stForm"] textarea {
  background: #F2F3F5 !important; color: #1E1E1E !important; caret-color: #06C755;
  -webkit-text-fill-color: #1E1E1E; font-size: 15px;
}
.st-key-__KEY__ [data-testid="stForm"] textarea::placeholder { color: #8A929E; -webkit-text-fill-color: #8A929E; }
.st-key-__KEY__ [data-testid="stForm"] [data-baseweb="textarea"]:focus-within {
  box-shadow: 0 0 0 2px #06C755 !important;
}
.st-key-__KEY__ [data-testid="stFormSubmitButton"] button {
  background: #06C755; border: none; border-radius: 18px; color: #fff; font-weight: 600; width: 100%;
}
.st-key-__KEY__ [data-testid="stFormSubmitButton"] button:hover { background: #05B04B; color: #fff; }
.st-key-__KEY__ [data-testid="stFormSubmitButton"] button:focus-visible { outline: 3px solid #2F3A4C; }
.st-key-__KEY__ [data-testid="stAlert"] { margin: 0 10px 10px; }
.st-key-__KEY__ .line-closed { background: #fff; color: #5B6575; font-size: 13px; text-align: center; padding: 12px; }
</style>
"""


def line_css(key: str, height: int = 470) -> str:
    """回傳只作用在 st.container(key=key) 裡面的 LINE 聊天室 CSS。"""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
        raise ValueError(f"container key 只能用英數字、底線、連字號：{key!r}")
    return _CSS_TEMPLATE.replace("__KEY__", key).replace("__HEIGHT__", str(int(height)))


def inject_css(key: str, height: int = 470) -> None:
    """把 CSS 注入目前的 Streamlit 頁面。"""
    import streamlit as st

    st.markdown(line_css(key, height), unsafe_allow_html=True)


def safe_html(text: Any) -> str:
    """不可信文字 → HTML：先把網址去武裝（避免誤點），再跳脫 HTML，保留換行。"""
    text = re.sub(r"(?i)http", "hxxp", str(text))
    text = re.sub(r"(?i)www\.", "www[.]", text)
    return html.escape(text).replace("\n", "<br>")


def parse_ts(m: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(m.get("ts", ""))
    except (TypeError, ValueError):
        return None


def line_time(m: dict) -> str:
    """LINE 的時間格式：上午 9:05、下午 3:20。"""
    t = parse_ts(m)
    if not t:
        return ""
    ampm = "上午" if t.hour < 12 else "下午"
    h = t.hour % 12 or 12
    return f"{ampm} {h}:{t.minute:02d}"


def closed_bar_html(text: str = "對話已結束") -> str:
    return f'<div class="line-closed">{html.escape(text)}</div>'


def _typing_bubble(label: str) -> str:
    return (f'<div class="line-bubble line-typing" aria-label="{html.escape(label)}">'
            '<i></i><i></i><i></i></div>')


def chat_html(
    messages: list[dict[str, Any]],
    *,
    me_role: str,
    peer_name: str,
    peer_avatar: str = "友",
    peer_avatar_color: str | None = None,
    header_name: str | None = None,
    typing: str | None = None,
    typing_label: str = "對方輸入中",
    empty_text: str = "還沒有訊息",
) -> str:
    """產生 LINE 聊天室 HTML。

    me_role：哪個 role 是「我」（右邊綠色泡泡）；其他 role 都畫成對方 peer_name（左邊）。
    peer_avatar：頭像上的字（1～2 個字，例如「騙」「嬤」；emoji 會被去掉）。
    peer_avatar_color：頭像圓形的底色（#RRGGBB）。
    header_name：頁首顯示的名字（預設 = peer_name）。
    typing："me" / "peer" 時在最後畫「輸入中」的三個點；None 不畫。
    empty_text：沒有訊息時中間顯示的提示（可用 \\n 換行）。
    """
    msgs = messages or []
    if header_name is None:
        header_name = peer_name
    header_name = strip_emoji(header_name) or strip_emoji(peer_name)
    peer_name = strip_emoji(peer_name)
    parts = [
        '<div class="line-header"><span class="back" aria-hidden="true">‹</span>'
        f'<span class="name">{html.escape(header_name)}</span>'
        '<span class="menu" aria-hidden="true">⋮</span></div>',
        '<div class="line-scroll" role="log" aria-label="對話紀錄"><div style="display:flex;flex-direction:column">',
    ]
    first_ts = parse_ts(msgs[0]) if msgs else datetime.now()
    if first_ts:
        parts.append(
            f'<div class="line-date">{first_ts.month}/{first_ts.day}（{WEEKDAYS[first_ts.weekday()]}）</div>'
        )
    if not msgs and not typing:
        parts.append(f'<div class="line-empty">{safe_html(empty_text)}</div>')

    avatar_html = html.escape(avatar_text(peer_avatar, peer_name))
    avatar_style = f' style="background:{_safe_color(peer_avatar_color)}"'
    prev_side = None
    for i, m in enumerate(msgs):
        side = "me" if m.get("role") == me_role else "them"
        cont = " cont" if side == prev_side else ""
        prev_side = side
        photo = " line-photo" if m.get("kind") in ("image", "file") else ""
        content = m.get("content", "")
        if photo:  # 照片／檔案泡泡：只留文字標示，例如「[截圖]」
            content = strip_emoji(content) or ("[截圖]" if m.get("kind") == "image" else "[檔案]")
        body = safe_html(content)
        when = line_time(m)
        if side == "them":
            avatar = f'<div class="line-avatar{" ghost" if cont else ""}" aria-hidden="true"{avatar_style}>{avatar_html}</div>'
            name = "" if cont else f'<div class="line-name">{html.escape(peer_name)}</div>'
            parts.append(
                f'<div class="line-row them{cont}">{avatar}<div class="line-col">{name}'
                f'<div class="line-line"><div class="line-bubble{photo}">{body}</div>'
                f'<div class="line-meta">{when}</div></div></div></div>'
            )
        else:
            # 後面有對方的訊息，代表對方已經讀了
            read = any(n.get("role") != me_role for n in msgs[i + 1:]) or typing == "peer"
            meta = ("已讀<br>" if read else "") + when
            parts.append(
                f'<div class="line-row me{cont}"><div class="line-col">'
                f'<div class="line-line"><div class="line-bubble{photo}">{body}</div>'
                f'<div class="line-meta">{meta}</div></div></div></div>'
            )
    if typing == "me":
        cont = " cont" if prev_side == "me" else ""
        parts.append(
            f'<div class="line-row me{cont}"><div class="line-col"><div class="line-line">'
            f'{_typing_bubble(typing_label)}</div></div></div>'
        )
    elif typing == "peer":
        cont = " cont" if prev_side == "them" else ""
        avatar = f'<div class="line-avatar{" ghost" if cont else ""}" aria-hidden="true"{avatar_style}>{avatar_html}</div>'
        name = "" if cont else f'<div class="line-name">{html.escape(peer_name)}</div>'
        parts.append(
            f'<div class="line-row them{cont}">{avatar}<div class="line-col">{name}<div class="line-line">'
            f'{_typing_bubble(typing_label)}</div></div></div>'
        )
    parts.append("</div></div>")
    return "".join(parts)

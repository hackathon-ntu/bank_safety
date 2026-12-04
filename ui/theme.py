"""共用視覺主題：華南反詐小組的內部卷宗。

設計方向
- 題材：銀行內部的反詐情資系統，不是消費者 App。視覺語言取自「公文卷宗」與「審核印章」。
- 色彩（.streamlit/config.toml 也有同一組）
    INK    #14213D  墨藍：主文字、標題、側邊欄底色
    PAPER  #F4F6F8  紙灰：頁面底色
    SEAL   #B3261E  印章紅：高風險、攔阻、需要立刻處理
    AMBER  #B7791F  琥珀：中風險、提醒
    JADE   #2F7D5B  玉綠：低風險、放行
    STEEL  #C9D1DB  鋼灰：分隔線、框線
- 字體：標題 Noto Serif TC（公文感），內文 Noto Sans TC，帳號等數字用等寬數字（tabular-nums）。
- 唯一的視覺重點：風險等級用方形「印章」呈現（高／中／低）。其餘保持安靜：不用 emoji、不用彩色卡片堆疊、
  不用全大寫小標，區塊只用細線與留白分隔。
- 對話視窗（LINE 模擬）維持 LINE 原本的樣子，不套這組主題，見 ui/line_ui.py。

用法（每一頁 set_page_config 之後）：
    from ui import theme
    theme.apply()
    theme.page_header("銀行情資後台", "第二類可疑帳戶監控情資…")
    theme.sidebar_mode()
    st.markdown(theme.seal("高", 86), unsafe_allow_html=True)
"""

from __future__ import annotations

import html

import streamlit as st

INK = "#14213D"
PAPER = "#F4F6F8"
SEAL = "#B3261E"
AMBER = "#B7791F"
JADE = "#2F7D5B"
STEEL = "#C9D1DB"
MUTED = "#5A6578"

LEVEL_COLOR = {"高": SEAL, "中": AMBER, "低": JADE}

_CSS = f"""
<style>
/* 標題：公文感的襯線字，左側一條墨藍細線當作卷宗標籤 */
h1 {{ letter-spacing: .02em; border-left: 6px solid {INK}; padding-left: .55rem !important; }}
h2, h3 {{ letter-spacing: .02em; }}
/* 數字一律等寬，帳號欄位才對得齊 */
[data-testid="stDataFrame"], [data-testid="stMetricValue"], .tabular {{ font-variant-numeric: tabular-nums; }}
/* 指標：去掉預設的大小差，改成卷宗上的「欄位：數值」 */
[data-testid="stMetric"] {{ border-top: 2px solid {INK}; padding-top: .35rem; }}
[data-testid="stMetricLabel"] p {{ color: {MUTED}; font-size: .85rem; }}
/* 分頁：底線式 */
[data-testid="stTabs"] [role="tab"] p {{ font-size: .95rem; }}
/* 主要按鈕：墨藍實心；危險動作另外用 .seal-btn 包 */
.stButton > button[kind="primary"], [data-testid="stFormSubmitButton"] > button[kind="primary"] {{
  background: {INK}; border-color: {INK};
}}
/* 頁首副標 */
.page-sub {{ color: {MUTED}; font-size: .95rem; margin: -.4rem 0 1.1rem; max-width: 72ch; line-height: 1.6; }}
/* 印章：方形、雙框線，像蓋在卷宗上的審核章 */
.seal {{
  display: inline-flex; align-items: center; gap: .45rem; vertical-align: middle;
}}
.seal .stamp {{
  display: inline-grid; place-items: center; width: 2.1rem; height: 2.1rem;
  border: 2px solid currentColor; outline: 1px solid currentColor; outline-offset: 2px;
  font-family: "Noto Serif TC", serif; font-weight: 700; font-size: 1.05rem; line-height: 1;
}}
.seal .score {{ font-variant-numeric: tabular-nums; font-weight: 600; }}
.seal.sm .stamp {{ width: 1.5rem; height: 1.5rem; font-size: .8rem; outline-offset: 1px; }}
/* 狀態列：側邊欄最上面的模式提示 */
.mode-chip {{
  display: block; border: 1px solid rgba(233,237,243,.35); padding: .45rem .6rem; font-size: .85rem;
  line-height: 1.5; color: #E9EDF3;
}}
.mode-chip b {{ color: #fff; }}
/* 示意標籤：示意畫面一律加這條 */
.demo-band {{
  border: 1px dashed {SEAL}; color: {SEAL}; padding: .4rem .7rem; font-size: .88rem; margin-bottom: 1rem;
}}
/* 小節標題：細線＋襯線字，取代 emoji 小標 */
.section-title {{
  font-family: "Noto Serif TC", serif; font-weight: 600; font-size: 1.05rem; color: {INK};
  border-bottom: 1px solid {STEEL}; padding-bottom: .25rem; margin: 1.2rem 0 .6rem;
}}
@media (prefers-reduced-motion: reduce) {{ * {{ transition: none !important; animation: none !important; }} }}
</style>
"""


def apply() -> None:
    """每頁呼叫一次：注入共用 CSS。"""
    st.markdown(_CSS, unsafe_allow_html=True)


def page_header(title: str, subtitle: str | None = None) -> None:
    st.title(title)
    if subtitle:
        st.markdown(f'<p class="page-sub">{html.escape(subtitle)}</p>', unsafe_allow_html=True)


def section(title: str) -> None:
    """小節標題（細線＋襯線字）。"""
    st.markdown(f'<div class="section-title">{html.escape(title)}</div>', unsafe_allow_html=True)


def seal(level: str | None, score: int | None = None, *, small: bool = False) -> str:
    """風險印章 HTML。level 是 高／中／低；其他值（例如「無資料」）用鋼灰。"""
    level = level or "—"
    color = LEVEL_COLOR.get(level, MUTED)
    stamp = html.escape(level if len(level) == 1 else level[:1])
    score_html = f'<span class="score">{int(score)}</span>' if score is not None else ""
    size = " sm" if small else ""
    return (f'<span class="seal{size}" style="color:{color}" aria-label="風險{html.escape(level)}">'
            f'<span class="stamp">{stamp}</span>{score_html}</span>')


def level_text(level: str | None, score: int | None = None) -> str:
    """表格裡用的純文字風險標示（表格不能放 HTML），例如「高 86」。"""
    if not level:
        return "—"
    return f"{level} {int(score)}" if score is not None else level


def demo_band(text: str = "示意畫面，非華南正式系統") -> None:
    st.markdown(f'<div class="demo-band">{html.escape(text)}</div>', unsafe_allow_html=True)


def sidebar_mode() -> None:
    """側邊欄最上面顯示目前是 MOCK 還是 Bedrock（取代原本的 emoji 提示）。"""
    from core import bedrock

    if bedrock.is_mock():
        # 模擬模式用 Streamlit 原生的警告框，比較醒目（tests/test_ui.py 也檢查這個）
        st.sidebar.warning("MOCK 模式：不呼叫 Bedrock，回覆為預設內容")
        return
    body = f"<b>Bedrock 連線中</b><br>{html.escape(bedrock.model_id())}"
    st.sidebar.markdown(f'<span class="mode-chip">{body}</span>', unsafe_allow_html=True)

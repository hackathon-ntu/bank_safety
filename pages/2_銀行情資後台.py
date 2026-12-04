"""銀行情資後台：把臥底角色套出來的收款帳戶、LINE ID、網址彙整成「第二類可疑帳戶」監控情資。

- 可疑帳戶依風險分數排序（core/risk.py：臥底對話、誘餌帳號數、民眾回報、關聯已監控實體、時間權重）
- 情資來源：臥底角色與詐騙方的對話（高可信）＋ 民眾回報（識詐 LINE bot，低權重，可「轉成誘餌目標」）
- 其他分頁：LINE ID／網址／電話、民眾回報、新型手法（core/patterns.py）、雷神串接（API 與轉帳查詢紀錄）
- 點選帳戶可看關聯情資與對話證據，並由審核人員決定：列入第二類監控／排除誤報／改回待審核
- 網址一律去活化（hxxp、[.]）顯示，不做成可點的連結
- 已排除（誤報）的帳戶又被另一場對話回報時，會自動回到待審核並註記「重新開啟」
- 視覺：共用 ui/theme.py（風險用印章「高／中／低」，不用 emoji）
- 資料管理（載入 demo／清空／下載）：有設環境變數 ADMIN_PASSWORD 時要先輸入管理密碼

※ 第二類可疑帳戶監控情資 ≠ 警示帳戶（警示帳戶只能由司法警察機關通報）。所有資料皆為模擬資料。
"""

from __future__ import annotations

import hmac
import html
import json
import os
import re

import streamlit as st

from core import bedrock, patterns, risk, store
from core.grandma import code_span, defang_url
from core.grandma import safe_markdown as safe_md
from core.personas import get_persona
from core.phones import format_phone
from ui import theme

st.set_page_config(page_title="銀行情資後台", layout="wide")
theme.apply()
theme.sidebar_mode()

ORIGIN_LABEL = {store.ORIGIN_SIMULATOR: "模擬對打", store.ORIGIN_MANUAL: "臥底對話"}
INPUT_LABEL = {"text": "文字", "image": "截圖", "file": "檔案"}
API_DOCS_URL = "http://localhost:8000/docs"
API_RUN_CMD = ".venv/bin/uvicorn api.server:app --port 8000"


def short_time(ts: str | None) -> str:
    """2026-12-03T14:05:09 → 12-03 14:05"""
    return ts[5:16].replace("T", " ") if ts else "—"


def risk_label(acc: dict) -> str:
    """表格用的純文字風險：高 86"""
    r = acc.get("risk") or {}
    return theme.level_text(r.get("level"), r.get("score", 0))


def risk_seal(acc: dict, *, small: bool = False) -> str:
    r = acc.get("risk") or {}
    return theme.seal(r.get("level"), r.get("score", 0), small=small)


def scammer_turns(conv: dict) -> int:
    return sum(1 for m in conv.get("messages") or [] if m.get("role") == "scammer")


def reopened_note(acc: dict) -> str:
    """曾被排除、後來又被另一場對話回報而重新開啟的帳戶 → 給審核人員看的備註；沒有就回傳空字串。"""
    if not acc.get("reopened_at"):
        return ""
    return f"曾排除（誤報），{short_time(acc['reopened_at'])} 因再次被回報重新開啟"


def admin_password() -> str:
    """管理密碼（環境變數 ADMIN_PASSWORD，可寫在 .env）。空字串＝沒設，不需要密碼。"""
    return os.getenv("ADMIN_PASSWORD", "").strip()


def password_ok(entered: str) -> bool:
    # compare_digest：比對時間不隨「猜對幾個字」變化；先轉 bytes 才能比中文等非 ASCII 字元
    return hmac.compare_digest(entered.strip().encode("utf-8"), admin_password().encode("utf-8"))


theme.page_header("銀行情資後台")
st.caption(
    "第二類可疑帳戶監控情資：由臥底角色與詐騙方的對話、以及民眾回報（低權重）自動彙整，依風險分數排序，需經人工審核。"
    "**這不是警示帳戶**（警示帳戶只能由司法警察機關通報）。所有資料皆為模擬資料。"
)

# 上一輪按鈕的結果（按完會 rerun，訊息存在 session_state 再顯示一次）
flash = st.session_state.pop("backend_flash", None)
if flash:
    st.success(flash)
    # 動作做完就把「確認」勾選框取消，避免下一次誤按
    for key in ("confirm_demo", "confirm_reset"):
        st.session_state.pop(key, None)

db = store.load()
# 情資檔還不存在時 store.load() 只回傳舊版區塊；補上 MVP 新增的區塊，下面一律從 db 讀
for _k, _v in (("phones", {}), ("reports", {}), ("patterns", {}), ("transfer_checks", [])):
    db.setdefault(_k, _v)
conversations: dict = db["conversations"]
# 依風險分數排序（同分再看被回報場數、最後出現時間）
accounts = risk.accounts_with_risk(db)

# ---------------------------------------------------------------------------
# KPI
# ---------------------------------------------------------------------------
active_accounts = [a for a in accounts if a.get("status") != store.STATUS_DISMISSED]
turns = [scammer_turns(c) for c in conversations.values() if scammer_turns(c) > 0]
k1, k2, k3, k4, k5 = st.columns(5)
k1.metric("可疑帳戶", len(active_accounts), help="不含已排除（誤報）的帳戶")
k2.metric("跨對話重複出現", sum(1 for a in active_accounts if a.get("count", 0) >= 2),
          help="同一個帳戶被 2 場以上對話回報：很可能是集團正在使用的人頭帳戶")
k3.metric("已列入第二類監控", sum(1 for a in accounts if a.get("status") == store.STATUS_MONITORED))
k4.metric("對話場數", len(conversations))
k5.metric("平均拖延回合", f"{sum(turns) / len(turns):.1f}" if turns else "—",
          help="每場對話詐騙方平均講了幾句（含第一則訊息）")

if not conversations:
    st.info("目前還沒有情資。可以到「臥底對話」頁派臥底角色接手，或在下方「資料管理」載入 demo 資料。")

tab_acc, tab_line, tab_url, tab_phone, tab_report, tab_pattern, tab_ray = st.tabs(
    ["可疑帳戶", "LINE ID", "網址", "電話", "民眾回報", "新型手法", "雷神串接"]
)

# ---------------------------------------------------------------------------
# 可疑帳戶
# ---------------------------------------------------------------------------
with tab_acc:
    status_filter = st.radio("審核狀態", ["全部", *store.ACCOUNT_STATUSES], horizontal=True, key="status_filter")
    shown = [a for a in accounts if status_filter == "全部" or a.get("status") == status_filter]

    if not shown:
        st.caption("沒有符合條件的帳戶。")
    else:
        st.dataframe(
            [
                {
                    "狀態": a.get("status"),
                    "風險": risk_label(a),
                    "備註": reopened_note(a) or "—",
                    "被回報次數": a.get("count", 0),
                    "民眾回報": len(a.get("report_ids") or []),
                    "銀行": f"{a['bank_code']} {a.get('bank_name', '')}" if a.get("bank_code") else "—",
                    "帳號": a["account"],
                    "戶名": "、".join(a.get("account_names") or []) or "—",
                    "詐騙類型": "、".join(a.get("scam_types") or []) or "—",
                    "LINE ID": "、".join(a.get("line_ids") or []) or "—",
                    "網址": "、".join(defang_url(u) for u in a.get("urls") or []) or "—",
                    "電話": "、".join(format_phone(p) for p in a.get("phones") or []) or "—",
                    "雷神": a.get("raytheon_status") or "—",
                    "最後出現": short_time(a.get("last_seen")),
                }
                for a in shown
            ],
            hide_index=True,
            width="stretch",
            column_config={
                "被回報次數": st.column_config.NumberColumn(format="%d 場"),
                "民眾回報": st.column_config.NumberColumn(format="%d 筆"),
            },
        )

        theme.section("帳戶明細與審核")
        by_account = {a["account"]: a for a in shown}
        selected = st.selectbox(
            "選擇帳戶",
            list(by_account),
            format_func=lambda k: (
                f"{k}（{by_account[k].get('bank_name') or '銀行未知'}）・風險 {risk_label(by_account[k])}"
                f"・被 {by_account[k].get('count', 0)} 場對話回報・{by_account[k].get('status')}"
                + ("・重新開啟" if by_account[k].get("reopened_at") else "")
            ),
            key="selected_account",
        )
        acc = by_account[selected]

        # 明細抬頭：帳號＋風險印章（整頁唯一的視覺重點）
        st.markdown(
            f'<div style="display:flex;align-items:center;gap:1rem;margin:.4rem 0 .8rem;">{risk_seal(acc)}'
            f'<span class="tabular" style="font-family:\'Noto Serif TC\',serif;font-size:1.25rem;font-weight:600;">'
            f'{html.escape(selected)}</span>'
            f'<span style="color:{theme.MUTED};">{html.escape(acc.get("bank_name") or "銀行未知")}・{html.escape(str(acc.get("status")))}</span></div>',
            unsafe_allow_html=True,
        )

        info, actions = st.columns([3, 1], gap="large")
        with info:
            bank = f"{acc['bank_code']}（{acc.get('bank_name', '')}）" if acc.get("bank_code") else "—"
            rows = [
                ("銀行", bank),
                # 表格裡的情資欄位一律用 code_span(…, table=True)：戶名、詐騙類型可能含「|」或換行，會打亂表格
                ("帳號", code_span(acc["account"], table=True)),
                ("風險", f"{risk_label(acc)}｜" + "；".join(safe_md(r) for r in acc["risk"]["reasons"])),
                ("戶名", "、".join(code_span(n, table=True) for n in acc.get("account_names") or []) or "—"),
                ("詐騙類型", "、".join(code_span(t, table=True) for t in acc.get("scam_types") or []) or "—"),
                ("話術手法", "、".join(code_span(t, table=True) for t in acc.get("tactics") or []) or "—"),
                ("電話", "、".join(code_span(format_phone(p), table=True) for p in acc.get("phones") or []) or "—"),
                ("民眾回報", f"{len(acc.get('report_ids') or [])} 筆（{acc['risk']['public_reporters']} 位民眾）"),
                ("雷神", (
                    f"{acc['raytheon_status']}"
                    + (f"｜{safe_md(acc['raytheon_note'])}" if acc.get("raytheon_note") else "")
                    + (f"（{short_time(acc.get('raytheon_updated_at'))} 回傳）" if acc.get("raytheon_updated_at") else "")
                ) if acc.get("raytheon_status") else "—"),
                ("首次／最後出現", f"{short_time(acc.get('first_seen'))} ／ {short_time(acc.get('last_seen'))}"),
                ("審核狀態", f"{acc.get('status')}"
                 + (f"（{short_time(acc.get('status_updated_at'))} 更新）" if acc.get("status_updated_at") else "")),
            ]
            if acc.get("reopened_at"):
                rows.append((
                    "重新開啟",
                    f"曾於 {short_time(acc.get('dismissed_at'))} 排除（誤報），"
                    f"{short_time(acc['reopened_at'])} 因對話 {code_span(acc.get('reopened_by') or '—', table=True)} 再次回報，自動改回待審核",
                ))
            st.markdown("| 欄位 | 內容 |\n|---|---|\n" + "\n".join(f"| {k} | {v} |" for k, v in rows))

            # 關聯情資：同一個 LINE ID／網址還連到哪些帳戶 → 串出同一個集團
            links = []
            for lid in acc.get("line_ids") or []:
                others = [x for x in db["line_ids"].get(lid.lower(), {}).get("accounts", []) if x and x != selected]
                links.append(f"- LINE {code_span(lid)}" + (f"　→ 也關聯到帳戶 {'、'.join(code_span(o) for o in others)}" if others else ""))
            for url in acc.get("urls") or []:
                others = [x for x in db["urls"].get(url.lower(), {}).get("accounts", []) if x and x != selected]
                links.append(f"- 網址 {code_span(defang_url(url))}" + (f"　→ 也關聯到帳戶 {'、'.join(code_span(o) for o in others)}" if others else ""))
            for phone in acc.get("phones") or []:
                others = [x for x in db["phones"].get(phone, {}).get("accounts", []) if x and x != selected]
                links.append(f"- 電話 {code_span(format_phone(phone))}" + (f"　→ 也關聯到帳戶 {'、'.join(code_span(o) for o in others)}" if others else ""))
            theme.section("關聯情資")
            st.markdown("\n".join(links) if links else "—")

        with actions:
            theme.section("審核動作")
            status = acc.get("status")
            new_status = None
            if status != store.STATUS_MONITORED and st.button("列入第二類監控", type="primary", width="stretch"):
                new_status = store.STATUS_MONITORED
            if status != store.STATUS_DISMISSED and st.button("排除（誤報）", width="stretch"):
                new_status = store.STATUS_DISMISSED
            if status != store.STATUS_PENDING and st.button("改回待審核", width="stretch"):
                new_status = store.STATUS_PENDING
            if new_status:
                store.set_account_status(selected, new_status)
                st.session_state["backend_flash"] = f"帳戶 {selected} 已更新為「{new_status}」。"
                st.rerun()
            st.caption("列入監控＝銀行內部加強監控與審查，不是凍結帳戶，也不是警示帳戶。")

        # 對話證據：每一場回報過這個帳戶的對話
        conv_ids = acc.get("conversation_ids") or []
        theme.section(f"對話證據（{len(conv_ids)} 場）")
        st.caption("提到此帳號的訊息會加粗並標上「提及此帳號」。")
        for i, cid in enumerate(conv_ids):
            conv = conversations.get(cid)
            if conv is None:
                st.caption(f"找不到對話 {cid}（可能已被清除）")
                continue
            judge = conv.get("judge") or {}
            persona = get_persona(conv.get("persona_id"))
            title = (
                f"{ORIGIN_LABEL.get(conv.get('origin'), ORIGIN_LABEL[store.ORIGIN_MANUAL])}｜"
                f"{short_time(conv.get('created_at'))}｜{persona['name']}｜{judge.get('scam_type') or '類型未知'}｜"
                f"{scammer_turns(conv)} 回合｜{conv.get('status')}｜{cid}"
            )
            with st.expander(title, expanded=(i == 0)):
                for m in conv.get("messages") or []:
                    content = m.get("content", "")
                    mentions = selected in re.sub(r"\D", "", content)
                    text = safe_md(content)
                    if mentions:
                        text = f"**提及此帳號**　**{text}**"
                    if m.get("role") == "scammer":
                        with st.chat_message("詐騙方", avatar=":material/report:"):
                            st.markdown(text)
                    else:
                        with st.chat_message(persona["name"], avatar=":material/person:"):
                            st.markdown(text)

        # 民眾回報：可信度較低，和臥底對話證據分開列
        rep_ids = acc.get("report_ids") or []
        if rep_ids:
            theme.section(f"民眾回報（{len(rep_ids)} 筆）")
            st.caption("來源：識詐 LINE bot，個資已去識別化，權重較低。")
            for rid in rep_ids:
                r = db["reports"].get(rid)
                if r is None:
                    st.caption(f"找不到民眾回報 {rid}")
                    continue
                rj = r.get("judge") or {}
                with st.expander(
                    f"民眾回報｜{short_time(r.get('created_at'))}｜{rj.get('scam_type') or '類型未知'}"
                    f"｜風險 {rj.get('risk', '—')}｜{rid}"
                ):
                    st.markdown(safe_md(r.get("redacted_text") or "（沒有文字）"))
                    if rj.get("reason"):
                        st.caption("判斷理由：" + rj["reason"])

# ---------------------------------------------------------------------------
# LINE ID／網址
# ---------------------------------------------------------------------------
def related_accounts(entity: dict) -> str:
    return "、".join(a for a in entity.get("accounts") or [] if a) or "—"


with tab_line:
    line_ids = store.list_line_ids()
    if not line_ids:
        st.caption("還沒有 LINE ID 情資。")
    else:
        st.dataframe(
            [
                {"LINE ID": e["line_id"], "被回報次數": e.get("count", 0), "關聯帳戶": related_accounts(e),
                 "首次出現": short_time(e.get("first_seen")), "最後出現": short_time(e.get("last_seen"))}
                for e in line_ids
            ],
            hide_index=True,
            width="stretch",
            column_config={"被回報次數": st.column_config.NumberColumn(format="%d 場")},
        )

with tab_url:
    urls = store.list_urls()
    if not urls:
        st.caption("還沒有網址情資。")
    else:
        st.caption("網址已去活化（hxxp、[.]），避免誤點。")
        st.dataframe(
            [
                {"網址": defang_url(e["url"]), "被回報次數": e.get("count", 0), "關聯帳戶": related_accounts(e),
                 "首次出現": short_time(e.get("first_seen")), "最後出現": short_time(e.get("last_seen"))}
                for e in urls
            ],
            hide_index=True,
            width="stretch",
            column_config={"被回報次數": st.column_config.NumberColumn(format="%d 場")},
        )

with tab_phone:
    phones = sorted(db["phones"].values(), key=lambda e: (e.get("count", 0), e.get("last_seen", "")), reverse=True)
    if not phones:
        st.caption("還沒有電話情資。")
    else:
        st.dataframe(
            [
                {"電話": format_phone(e["phone"]), "被回報次數": e.get("count", 0),
                 "民眾回報": len(e.get("report_ids") or []), "關聯帳戶": related_accounts(e),
                 "首次出現": short_time(e.get("first_seen")), "最後出現": short_time(e.get("last_seen"))}
                for e in phones
            ],
            hide_index=True,
            width="stretch",
            column_config={
                "被回報次數": st.column_config.NumberColumn(format="%d 場"),
                "民眾回報": st.column_config.NumberColumn(format="%d 筆"),
            },
        )

# ---------------------------------------------------------------------------
# 民眾回報（識詐 LINE bot）
# ---------------------------------------------------------------------------
def intel_summary(intel: dict) -> str:
    parts = []
    if intel.get("account"):
        parts.append(f"帳號 {intel.get('bank_code') or '?'}-{intel['account']}")
    if intel.get("line_id"):
        parts.append(f"LINE {intel['line_id']}")
    if intel.get("url"):
        parts.append(f"網址 {defang_url(intel['url'])}")
    return "、".join(parts)


with tab_report:
    reports = sorted(db["reports"].values(), key=lambda r: r.get("created_at", ""), reverse=True)
    if not reports:
        st.caption("還沒有民眾回報。民眾把可疑訊息傳給識詐 LINE bot 後，會出現在這裡。")
    else:
        st.caption(
            f"共 {len(reports)} 筆、{len({r.get('user_hash') for r in reports})} 位民眾。"
            "民眾回報可能被惡意灌單，風險分數權重較低；專員可把其中的詐騙 LINE ID「轉成誘餌目標」，讓臥底角色去印證。"
        )
        for r in reports:
            rj = r.get("judge") or {}
            intel = r.get("intel") or {}
            phones_txt = "、".join(format_phone(p) for p in r.get("phones") or [])
            summary = "、".join(x for x in (intel_summary(intel), f"電話 {phones_txt}" if phones_txt else "") if x)
            with st.container(border=True):
                left, right = st.columns([4, 1])
                with left:
                    st.markdown(
                        f"**{short_time(r.get('created_at'))}**｜{INPUT_LABEL.get(r.get('input_type'), r.get('input_type'))}"
                        f"｜{safe_md(rj.get('scam_type') or '類型未知')}｜風險 {rj.get('risk', '—')}"
                        f"｜{code_span(r['id'])}"
                    )
                    st.markdown("情資：" + (code_span(summary) if summary else "—"))
                    with st.expander("去識別化後的原文"):
                        st.markdown(safe_md(r.get("redacted_text") or "（沒有文字）"))
                with right:
                    if r.get("promoted"):
                        st.markdown(f"已轉成誘餌目標  \n{short_time(r.get('promoted_at'))}")
                    elif st.button("轉成誘餌目標", key=f"promote_{r['id']}", width="stretch"):
                        store.mark_report_promoted(r["id"])
                        target = intel.get("line_id") or "這筆回報"
                        st.session_state["backend_flash"] = f"已把 {target} 轉成誘餌目標，交給臥底專員。"
                        st.rerun()

# ---------------------------------------------------------------------------
# 新型手法
# ---------------------------------------------------------------------------
with tab_pattern:
    cands = patterns.candidates(db)
    st.caption(
        f"候選新手法 {len(cands)} 筆：看起來是詐騙、但固定詐騙類型（「其他詐騙」或未知類型）涵蓋不到的對話與民眾回報。"
        "相似的候選累積 3 筆以上會產生一張「新型手法卡」，由分析師確認或駁回。"
    )
    if st.button("分析新型手法", type="primary", disabled=len(cands) < 3):
        with st.spinner("分析中…（呼叫 Bedrock 聚類）"):
            new_cards = patterns.analyze_and_save()
        st.session_state["backend_flash"] = (
            f"分析完成：產生 {len(new_cards)} 張新型手法卡。" if new_cards else "分析完成：目前沒有累積 3 筆以上的相似手法。"
        )
        st.rerun()
    if len(cands) < 3:
        st.caption("候選不足 3 筆，暫時無法分析。")

    cards = sorted(db["patterns"].values(),
                   key=lambda p: (len(p.get("member_ids") or []), p.get("last_seen", "")), reverse=True)
    if not cards:
        st.caption("還沒有新型手法卡。")
    for card in cards:
        status = card.get("status")
        with st.container(border=True):
            st.markdown(
                f"#### {safe_md(card.get('name') or '未命名')}　"
                f"<small>{status}｜{len(card.get('member_ids') or [])} 筆案例｜"
                f"{short_time(card.get('first_seen'))} ～ {short_time(card.get('last_seen'))}</small>",
                unsafe_allow_html=True,
            )
            st.markdown(safe_md(card.get("summary") or ""))
            n_conv = len(card.get("conversation_ids") or [])
            n_rep = len(card.get("report_ids") or [])
            rows = [
                ("關鍵字", "、".join(code_span(k, table=True) for k in card.get("keywords") or []) or "—"),
                ("案例", f"{len(card.get('member_ids') or [])} 筆（臥底對話 {n_conv}、民眾回報 {n_rep}）"),
                ("關聯帳戶", "、".join(code_span(a, table=True) for a in card.get("accounts") or []) or "—"),
                ("LINE ID", "、".join(code_span(x, table=True) for x in card.get("line_ids") or []) or "—"),
                ("電話", "、".join(code_span(format_phone(x), table=True) for x in card.get("phones") or []) or "—"),
                ("給雷神的規則建議", safe_md(card.get("suggested_rule") or "—")),
            ]
            st.markdown("| 欄位 | 內容 |\n|---|---|\n" + "\n".join(f"| {k} | {v} |" for k, v in rows))
            if card.get("excerpts"):
                with st.expander("代表性片段"):
                    for ex in card["excerpts"]:
                        st.markdown("> " + safe_md(ex))
            if status == store.PATTERN_CANDIDATE:
                b1, b2, _ = st.columns([1, 1, 3])
                new_status = None
                if b1.button("確認為新手法", key=f"pat_ok_{card['id']}", width="stretch"):
                    new_status = store.PATTERN_CONFIRMED
                if b2.button("駁回", key=f"pat_no_{card['id']}", width="stretch"):
                    new_status = store.PATTERN_REJECTED
                if new_status:
                    store.set_pattern_status(card["id"], new_status)
                    st.session_state["backend_flash"] = f"新型手法「{card.get('name')}」已更新為「{new_status}」。"
                    st.rerun()
            else:
                st.caption(f"{short_time(card.get('status_updated_at'))} {status}")

# ---------------------------------------------------------------------------
# 雷神串接
# ---------------------------------------------------------------------------
with tab_ray:
    st.markdown(
        "華南銀行「雷神」透過 API 讀取這份情資：轉帳當下查詢收款帳戶風險、增量拉取情資、批次匯出名單，"
        "並把設控結果回傳到這裡。"
    )
    st.caption("API 文件（Swagger，可直接試打）：")
    st.code(API_DOCS_URL, language="text")
    st.caption("啟動 API：")
    st.code(API_RUN_CMD, language="bash")

    theme.section("雷神回傳的設控結果")
    ray_accs = [a for a in accounts if a.get("raytheon_status")]
    if not ray_accs:
        st.caption("雷神還沒有回傳任何設控結果。")
    else:
        st.dataframe(
            [
                {"帳號": a["account"], "銀行": f"{a['bank_code']} {a.get('bank_name', '')}" if a.get("bank_code") else "—",
                 "風險": risk_label(a), "雷神": a["raytheon_status"], "備註": a.get("raytheon_note") or "—",
                 "回傳時間": short_time(a.get("raytheon_updated_at"))}
                for a in ray_accs
            ],
            hide_index=True,
            width="stretch",
        )

    theme.section("最近的轉帳查詢（模擬雷神）")
    checks = list(reversed(db["transfer_checks"]))
    if not checks:
        st.caption("還沒有轉帳查詢紀錄。")
    else:
        st.dataframe(
            [
                {"時間": short_time(c.get("ts")), "收款銀行": c.get("bank_code") or "—", "收款帳號": c.get("account") or "—",
                 "金額": c.get("amount"), "風險": c.get("risk_level") or "—", "處置": c.get("action") or "—",
                 "客戶選擇": c.get("customer_choice") or "—"}
                for c in checks[:50]
            ],
            hide_index=True,
            width="stretch",
        )

# ---------------------------------------------------------------------------
# 資料管理（demo 用）
# ---------------------------------------------------------------------------
st.divider()
with st.expander("資料管理（demo 前準備）"):
    st.caption(f"目前的情資檔：{store.data_path()}")

    # 有設 ADMIN_PASSWORD 才需要解鎖；沒設時維持原樣（.streamlit/config.toml 預設只綁本機）
    locked = bool(admin_password()) and not st.session_state.get("admin_unlocked")
    if locked:
        st.info("載入 demo、清空、下載情資檔需要管理密碼。")
        with st.form("admin_unlock", clear_on_submit=True):
            entered = st.text_input("管理密碼", type="password", key="admin_password_input")
            unlock = st.form_submit_button("解鎖")
        if unlock:
            if password_ok(entered):
                st.session_state["admin_unlocked"] = True
                st.rerun()
            else:
                st.error("密碼錯誤。")
    else:
        # 上鎖時這一段完全不執行：按鈕不會出現，下載用的 JSON 也不會送到瀏覽器
        c1, c2, c3 = st.columns(3)
        with c1:
            st.markdown("**載入 demo 資料**")
            if store.DEMO_PATH.exists():
                ok_demo = st.checkbox("用 demo 資料覆蓋目前情資", key="confirm_demo")
                if st.button("載入 demo 資料", disabled=not ok_demo):
                    try:
                        store.import_from(store.DEMO_PATH)
                    except ValueError as e:
                        st.error(str(e))
                    else:
                        st.session_state["backend_flash"] = "已載入 demo 資料。"
                        st.rerun()
            else:
                st.caption("還沒有 demo 資料，先執行：")
                st.code("MOCK_LLM=0 python -m simulator.run_eval --save --fresh --intel-path data/demo_intel.json", language="bash")
        with c2:
            st.markdown("**清空所有情資**")
            ok_reset = st.checkbox("我確定要清空（無法復原）", key="confirm_reset")
            if st.button("清空", disabled=not ok_reset):
                store.reset()
                st.session_state["backend_flash"] = "情資已清空。"
                st.rerun()
        with c3:
            st.markdown("**下載情資檔**")
            st.download_button(
                "下載 intel.json",
                data=json.dumps(db, ensure_ascii=False, indent=2),
                file_name="intel.json",
                mime="application/json",
            )
        if admin_password() and st.button("重新上鎖"):
            st.session_state.pop("admin_unlocked", None)
            st.rerun()

"""銀行情資後台：把阿嬤套出來的收款帳戶、LINE ID、網址彙整成「第二類可疑帳戶」監控情資。

- 可疑帳戶依「被幾場對話回報過」排序；同一個帳戶出現在不同對話（跨對話串聯）是重點
- 點選帳戶可看關聯情資與對話證據，並由審核人員決定：列入第二類監控／排除誤報／改回待審核
- 網址一律去活化（hxxp、[.]）顯示，不做成可點的連結
- 已排除（誤報）的帳戶又被另一場對話回報時，會自動回到待審核並標上 ♻️
- 資料管理（載入 demo／清空／下載）：有設環境變數 ADMIN_PASSWORD 時要先輸入管理密碼

※ 第二類可疑帳戶監控情資 ≠ 警示帳戶（警示帳戶只能由司法警察機關通報）。所有資料皆為模擬資料。
"""

from __future__ import annotations

import hmac
import json
import os
import re

import streamlit as st

from core import bedrock, store
from core.grandma import code_span, defang_url
from core.grandma import safe_markdown as safe_md

st.set_page_config(page_title="銀行情資後台", page_icon="🏦", layout="wide")

if bedrock.is_mock():
    st.sidebar.warning("🧪 MOCK 模式：不呼叫 Bedrock，回傳假資料")
else:
    st.sidebar.success(f"☁️ Bedrock：{bedrock.model_id()}")

STATUS_ICON = {store.STATUS_PENDING: "🟡", store.STATUS_MONITORED: "🔴", store.STATUS_DISMISSED: "⚪"}
ORIGIN_LABEL = {store.ORIGIN_SIMULATOR: "🤖 模擬對打", store.ORIGIN_MANUAL: "🧑 真人輸入"}


def short_time(ts: str | None) -> str:
    """2026-12-03T14:05:09 → 12-03 14:05"""
    return ts[5:16].replace("T", " ") if ts else "—"


def scammer_turns(conv: dict) -> int:
    return sum(1 for m in conv.get("messages") or [] if m.get("role") == "scammer")


def reopened_note(acc: dict) -> str:
    """曾被排除、後來又被另一場對話回報而重新開啟的帳戶 → 給審核人員看的備註；沒有就回傳空字串。"""
    if not acc.get("reopened_at"):
        return ""
    return f"♻️ 曾排除（誤報），{short_time(acc['reopened_at'])} 因再次被回報重新開啟"


def admin_password() -> str:
    """管理密碼（環境變數 ADMIN_PASSWORD，可寫在 .env）。空字串＝沒設，不需要密碼。"""
    return os.getenv("ADMIN_PASSWORD", "").strip()


def password_ok(entered: str) -> bool:
    # compare_digest：比對時間不隨「猜對幾個字」變化；先轉 bytes 才能比中文等非 ASCII 字元
    return hmac.compare_digest(entered.strip().encode("utf-8"), admin_password().encode("utf-8"))


st.title("🏦 銀行情資後台")
st.caption(
    "第二類可疑帳戶監控情資：由 AI 阿嬤與詐騙方的對話自動彙整，需經人工審核。"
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
conversations: dict = db["conversations"]
accounts = store.list_accounts()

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
    st.info("目前還沒有情資。可以到「阿嬤對話」頁和阿嬤對話，或在下方「資料管理」載入 demo 資料。")

tab_acc, tab_line, tab_url = st.tabs(["💳 可疑帳戶", "💬 LINE ID", "🔗 網址"])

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
                    "狀態": f"{STATUS_ICON.get(a.get('status'), '')} {a.get('status')}",
                    "備註": reopened_note(a) or "—",
                    "被回報次數": a.get("count", 0),
                    "銀行": f"{a['bank_code']} {a.get('bank_name', '')}" if a.get("bank_code") else "—",
                    "帳號": a["account"],
                    "戶名": "、".join(a.get("account_names") or []) or "—",
                    "詐騙類型": "、".join(a.get("scam_types") or []) or "—",
                    "LINE ID": "、".join(a.get("line_ids") or []) or "—",
                    "網址": "、".join(defang_url(u) for u in a.get("urls") or []) or "—",
                    "最後出現": short_time(a.get("last_seen")),
                }
                for a in shown
            ],
            hide_index=True,
            width="stretch",
            column_config={"被回報次數": st.column_config.NumberColumn(format="%d 場")},
        )

        st.subheader("🔎 帳戶明細與審核")
        by_account = {a["account"]: a for a in shown}
        selected = st.selectbox(
            "選擇帳戶",
            list(by_account),
            format_func=lambda k: (
                f"{STATUS_ICON.get(by_account[k].get('status'), '')} {k}"
                f"（{by_account[k].get('bank_name') or '銀行未知'}）· 被 {by_account[k].get('count', 0)} 場對話回報"
                + ("　♻️ 重新開啟" if by_account[k].get("reopened_at") else "")
            ),
            key="selected_account",
        )
        acc = by_account[selected]

        info, actions = st.columns([3, 1], gap="large")
        with info:
            bank = f"{acc['bank_code']}（{acc.get('bank_name', '')}）" if acc.get("bank_code") else "—"
            rows = [
                ("🏦 銀行", bank),
                # 表格裡的情資欄位一律用 code_span(…, table=True)：戶名、詐騙類型可能含「|」或換行，會打亂表格
                ("💳 帳號", code_span(acc["account"], table=True)),
                ("👤 戶名", "、".join(code_span(n, table=True) for n in acc.get("account_names") or []) or "—"),
                ("🎭 詐騙類型", "、".join(code_span(t, table=True) for t in acc.get("scam_types") or []) or "—"),
                ("🧩 話術手法", "、".join(code_span(t, table=True) for t in acc.get("tactics") or []) or "—"),
                ("📅 首次／最後出現", f"{short_time(acc.get('first_seen'))} ／ {short_time(acc.get('last_seen'))}"),
                ("📋 審核狀態", f"{STATUS_ICON.get(acc.get('status'), '')} {acc.get('status')}"
                 + (f"（{short_time(acc.get('status_updated_at'))} 更新）" if acc.get("status_updated_at") else "")),
            ]
            if acc.get("reopened_at"):
                rows.append((
                    "♻️ 重新開啟",
                    f"曾於 {short_time(acc.get('dismissed_at'))} 排除（誤報），"
                    f"{short_time(acc['reopened_at'])} 因對話 {code_span(acc.get('reopened_by') or '—', table=True)} 再次回報，自動改回待審核",
                ))
            st.markdown("| 欄位 | 內容 |\n|---|---|\n" + "\n".join(f"| {k} | {v} |" for k, v in rows))

            # 關聯情資：同一個 LINE ID／網址還連到哪些帳戶 → 串出同一個集團
            links = []
            for lid in acc.get("line_ids") or []:
                others = [x for x in db["line_ids"].get(lid.lower(), {}).get("accounts", []) if x and x != selected]
                links.append(f"- 💬 LINE {code_span(lid)}" + (f"　↔ 也關聯到帳戶 {'、'.join(code_span(o) for o in others)}" if others else ""))
            for url in acc.get("urls") or []:
                others = [x for x in db["urls"].get(url.lower(), {}).get("accounts", []) if x and x != selected]
                links.append(f"- 🔗 {code_span(defang_url(url))}" + (f"　↔ 也關聯到帳戶 {'、'.join(code_span(o) for o in others)}" if others else ""))
            st.markdown("**🕸️ 關聯情資**")
            st.markdown("\n".join(links) if links else "—")

        with actions:
            st.markdown("**審核動作**")
            status = acc.get("status")
            new_status = None
            if status != store.STATUS_MONITORED and st.button("🚨 列入第二類監控", type="primary", width="stretch"):
                new_status = store.STATUS_MONITORED
            if status != store.STATUS_DISMISSED and st.button("✅ 排除（誤報）", width="stretch"):
                new_status = store.STATUS_DISMISSED
            if status != store.STATUS_PENDING and st.button("↩️ 改回待審核", width="stretch"):
                new_status = store.STATUS_PENDING
            if new_status:
                store.set_account_status(selected, new_status)
                st.session_state["backend_flash"] = f"帳戶 {selected} 已更新為「{new_status}」。"
                st.rerun()
            st.caption("列入監控＝銀行內部加強監控與審查，不是凍結帳戶，也不是警示帳戶。")

        # 對話證據：每一場回報過這個帳戶的對話
        conv_ids = acc.get("conversation_ids") or []
        st.markdown(f"**📂 對話證據（{len(conv_ids)} 場）**　提到此帳號的訊息會標上 📌")
        for i, cid in enumerate(conv_ids):
            conv = conversations.get(cid)
            if conv is None:
                st.caption(f"找不到對話 {cid}（可能已被清除）")
                continue
            judge = conv.get("judge") or {}
            title = (
                f"{ORIGIN_LABEL.get(conv.get('origin'), ORIGIN_LABEL[store.ORIGIN_MANUAL])}｜"
                f"{short_time(conv.get('created_at'))}｜{judge.get('scam_type') or '類型未知'}｜"
                f"{scammer_turns(conv)} 回合｜{conv.get('status')}｜{cid}"
            )
            with st.expander(title, expanded=(i == 0)):
                for m in conv.get("messages") or []:
                    content = m.get("content", "")
                    mentions = selected in re.sub(r"\D", "", content)
                    text = safe_md(content)
                    if mentions:
                        text = f"📌 **{text}**"
                    if m.get("role") == "scammer":
                        with st.chat_message("詐騙方", avatar="🦹"):
                            st.markdown(text)
                    else:
                        with st.chat_message("阿嬤", avatar="👵"):
                            st.markdown(text)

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

# ---------------------------------------------------------------------------
# 資料管理（demo 用）
# ---------------------------------------------------------------------------
st.divider()
with st.expander("🛠️ 資料管理（demo 前準備）"):
    st.caption(f"目前的情資檔：{store.data_path()}")

    # 有設 ADMIN_PASSWORD 才需要解鎖；沒設時維持原樣（.streamlit/config.toml 預設只綁本機）
    locked = bool(admin_password()) and not st.session_state.get("admin_unlocked")
    if locked:
        st.info("🔒 載入 demo、清空、下載情資檔需要管理密碼。")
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
            st.markdown("**📥 載入 demo 資料**")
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
            st.markdown("**🗑️ 清空所有情資**")
            ok_reset = st.checkbox("我確定要清空（無法復原）", key="confirm_reset")
            if st.button("清空", disabled=not ok_reset):
                store.reset()
                st.session_state["backend_flash"] = "情資已清空。"
                st.rerun()
        with c3:
            st.markdown("**💾 下載情資檔**")
            st.download_button(
                "下載 intel.json",
                data=json.dumps(db, ensure_ascii=False, indent=2),
                file_name="intel.json",
                mime="application/json",
            )
        if admin_password() and st.button("🔒 重新上鎖"):
            st.session_state.pop("admin_unlocked", None)
            st.rerun()

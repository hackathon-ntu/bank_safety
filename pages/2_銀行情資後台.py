"""銀行情資後台（下一階段實作）。

TODO（負責人：＿＿＿）
- [ ] 可疑帳戶列表：store.list_accounts()，已依出現次數 count 由多到少排序
      欄位：account, bank_code, bank_name, account_names, count, conversation_ids,
            first_seen, last_seen, scam_types, tactics, line_ids, urls, status
- [ ] 對話證據：點帳戶 → 用 conversation_ids 逐一 store.get_conversation(id) 顯示對話紀錄
- [ ] 按鈕「列入第二類監控」：store.set_account_status(account, store.STATUS_MONITORED)
      （另有 store.STATUS_DISMISSED 可做「排除誤報」）
- [ ] LINE ID / 網址列表：store.list_line_ids()、store.list_urls()
- [ ] 網址一律用 core.grandma.defang_url() 顯示，不要做成可點的連結
- [ ] 頁面註明：第二類可疑帳戶監控情資 ≠ 警示帳戶（警示帳戶只能由司法警察機關通報）
"""

import streamlit as st

st.set_page_config(page_title="銀行情資後台", page_icon="🏦", layout="wide")
st.title("🏦 銀行情資後台")
st.info("🚧 下一階段實作。情資已經在每回合對話時寫入 data/intel.json，可以先用 core/store.py 的查詢函式讀取。")

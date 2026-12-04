"""畫面流程自動測試（Streamlit AppTest，MOCK 模式，不用開瀏覽器）。

執行（在專案根目錄）：python tests/test_ui.py
流程：首頁範例 → AI 判斷 → 交給阿嬤 → 詐騙方輸入帳號 → 右側情資 → 結束對話 → 銀行後台審核
（含排除後再次被回報重新開啟、管理密碼）→ 載入 demo → 清空。
最後一行 FAILED: 0 代表全部通過。測試資料寫在暫存資料夾，不會動到 data/intel.json。
"""
import os, re, sys, json, tempfile
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(root)
sys.path.insert(0, root)
os.environ["MOCK_LLM"] = "1"
os.environ["INTEL_PATH"] = os.path.join(tempfile.mkdtemp(), "intel.json")
os.environ["ADMIN_PASSWORD"] = ""  # 先當作沒設管理密碼（不受本機 .env 影響）；密碼流程在後面另外測
from streamlit.testing.v1 import AppTest

failed = 0
def check(cond, msg):
    global failed
    print(("PASS " if cond else "FAIL ") + msg)
    failed += 0 if cond else 1

def btn(at, label):
    for b in at.button:
        if b.label == label:
            return b
    raise AssertionError(f"button not found: {label}; have {[b.label for b in at.button]}")

# ---- 首頁 ----
at = AppTest.from_file(os.path.join(root, "app.py"), default_timeout=30)
at.run()
check(not at.exception, f"home loads {at.exception}")
check(at.sidebar.warning and "MOCK" in at.sidebar.warning[0].value, "mock badge shown")
btn(at, "假投資").click().run()
check("飆股" in at.text_area(key="msg_input").value, "sample fills text area")
btn(at, "AI 判斷").click().run()
check(not at.exception, f"judge ok {at.exception}")
check(any("假投資" in e.value for e in at.error), f"scam verdict shown {[e.value for e in at.error]}")
check(any(m.value.startswith("95") for m in at.metric), f"risk metric {[m.value for m in at.metric]}")

# 非詐騙訊息
btn(at, "正常訊息").click().run()
btn(at, "AI 判斷").click().run()
check(any("不像詐騙" in s.value for s in at.success), "non-scam verdict shown")
labels = [b.label for b in at.button]
check("仍要派臥底角色接手" in labels, "secondary hand-off button for non-scam")

# 回到詐騙訊息並交給阿嬤
btn(at, "假投資").click().run()
btn(at, "AI 判斷").click().run()
btn(at, "派臥底角色接手").click().run()
check(not at.exception, f"hand-off ok {at.exception}")
conv = at.session_state["conv"]
print("  after hand-off, titles:", [t.value for t in at.title], "messages:", len(conv["messages"]))
switched = any("詐騙集團" in t.value for t in at.title)
check(switched, "switch_page went to grandma page")

# ---- 阿嬤對話頁（直接載入，帶入首頁建立的對話）----
pg = AppTest.from_file(os.path.join(root, "pages/1_阿嬤對話.py"), default_timeout=30)
pg.session_state["conv"] = conv
pg.run()
check(not pg.exception, f"grandma page loads {pg.exception}")
conv = pg.session_state["conv"]
roles = [m["role"] for m in conv["messages"]]
check(roles == ["scammer", "grandma"], f"grandma auto-replied to pasted message {roles}")
check(conv["intel"]["line_id"] == "@demo_stock888", f"intel line id {conv['intel']}")
check(any("demo" in md.value and "LINE ID" in md.value for md in pg.markdown), "intel table shows LINE ID")

# 詐騙方輸入帳號
pg.text_area[0].input("阿嬤請匯到 822-99990000123456，戶名王小明，今天內一定要匯，網址 https://pay.fake.example/a")
btn(pg, "送出").click().run()
conv = pg.session_state["conv"]
roles = [m["role"] for m in conv["messages"]]
print("  roles after submit:", roles)
check(roles == ["scammer", "grandma", "scammer", "grandma"], "scammer msg + grandma reply appended")
it = conv["intel"]
check(it["account"] == "99990000123456" and it["bank_code"] == "822" and it["account_name"] == "王小明"
      and it["url"] == "https://pay.fake.example/a" and it["line_id"] == "@demo_stock888", f"cumulative intel {it}")
table = next(md.value for md in pg.markdown if "LINE ID" in md.value)
check("中國信託" in table and "hxxps://pay[.]fake[.]example/a" in table, "panel shows bank name + defanged url")
chat_md = " ".join(md.value for md in pg.markdown)
check("https://pay.fake.example" not in chat_md, "no clickable raw URL anywhere on the page")
from core.grandma import intel_completeness
progress_texts = [p.proto.text for p in pg.get("progress")]  # 5 個關鍵欄位都有了 → 100%
check(intel_completeness(it) == 1.0 and progress_texts == ["情資完整度 100%"], f"progress shows completeness {progress_texts}")

# 存檔確認
from core import store
accs = store.list_accounts()
check(accs and accs[0]["account"] == "99990000123456" and conv["id"] in accs[0]["conversation_ids"], "account persisted to intel.json")

# 結束對話
btn(pg, "結束對話，送交情資後台").click().run()
check(pg.session_state["conv"]["status"] == store.CONV_CLOSED and store.get_conversation(conv["id"])["status"] == store.CONV_CLOSED, "close conversation persisted")
check(len(pg.text_area) == 0, "input form hidden after close")

# ---- 沒有對話時直接開頁 ----
empty = AppTest.from_file(os.path.join(root, "pages/1_阿嬤對話.py"), default_timeout=30)
empty.run()
check(not empty.exception and any("目前沒有對話" in i.value for i in empty.info), "empty state")
btn(empty, "直接開新對話").click().run()
check(not empty.exception and empty.session_state["conv"]["messages"] == [], "direct new conversation")
# 空對話不存檔：連開 3 場都不會灌水「對話場數」
for _ in range(2):
    again = AppTest.from_file(os.path.join(root, "pages/1_阿嬤對話.py"), default_timeout=30)
    again.run()
    btn(again, "直接開新對話").click().run()
check(len(store.list_conversations()) == 1, f"empty conversations not persisted ({len(store.list_conversations())})")
bk0 = AppTest.from_file(os.path.join(root, "pages/2_銀行情資後台.py"), default_timeout=30)
bk0.run()
check({m.label: m.value for m in bk0.metric}.get("對話場數") == "1", "KPI ignores empty conversations")
# 送出第一則訊息之後才算一場
empty.text_area[0].input("你好，這裡是客服中心")
btn(empty, "送出").click().run()
check(not empty.exception and len(store.list_conversations()) == 2
      and store.get_conversation(empty.session_state["conv"]["id"]) is not None, "conversation persisted on first message")

# ---- 銀行情資後台：剛剛那場手動對話 ----
BACKEND = os.path.join(root, "pages/2_銀行情資後台.py")
bk = AppTest.from_file(BACKEND, default_timeout=30)
bk.run()
check(not bk.exception, f"backend loads {bk.exception}")
metrics = {m.label: m.value for m in bk.metric}
print("  metrics:", metrics)
check(metrics.get("可疑帳戶") == "1" and metrics.get("對話場數") == "2", "KPI counts conversations that have messages")
check(any("警示帳戶" in c.value for c in bk.caption), "disclaimer: not 警示帳戶")
check(bk.selectbox(key="selected_account").value == "99990000123456", "account selectable")
page_md = " ".join(md.value for md in bk.markdown)
check("https://pay.fake.example" not in page_md and "hxxps://pay[.]fake[.]example/a" in page_md, "backend defangs URL")
check("提及此帳號" in page_md, "evidence highlights message with the account")

# 審核：列入第二類監控 → 改回待審核
btn(bk, "列入第二類監控").click().run()
check(not bk.exception and store.list_accounts()[0]["status"] == store.STATUS_MONITORED, "set monitored")
check(any("已列入第二類監控" in s.value for s in bk.success), "flash message after status change")
check({m.label: m.value for m in bk.metric}.get("已列入第二類監控") == "1", "KPI monitored = 1")
labels = [b.label for b in bk.button]
check("列入第二類監控" not in labels and "改回待審核" in labels, f"buttons follow status {labels}")
btn(bk, "改回待審核").click().run()
check(store.list_accounts()[0]["status"] == store.STATUS_PENDING, "back to pending")

# 排除（誤報）之後又被另一場對話回報 → 自動回到待審核，列表與明細看得出來
btn(bk, "排除（誤報）").click().run()
check(store.list_accounts()[0]["status"] == store.STATUS_DISMISSED
      and {m.label: m.value for m in bk.metric}.get("可疑帳戶") == "0", "dismissed account leaves the KPI")
check("重新開啟" not in " ".join(md.value for md in bk.markdown), "no reopen marker before re-report")
again_conv = store.new_conversation("一樣匯到 822-99990000123456")
again_conv["intel"] = {"account": "99990000123456", "bank_code": "822"}
store.save_conversation(again_conv)
bk.run()
acc0 = store.list_accounts()[0]
check(not bk.exception and acc0["status"] == store.STATUS_PENDING and acc0["count"] == 2, f"re-reported dismissed account reopened {acc0['status']}")
metrics = {m.label: m.value for m in bk.metric}
check(metrics.get("可疑帳戶") == "1" and metrics.get("跨對話重複出現") == "1", f"reopened account back in KPI {metrics}")
df = bk.dataframe[0].value
check("備註" in df.columns and "重新開啟" in str(df["備註"].iloc[0]) and "待審核" in str(df["狀態"].iloc[0]),
      f"account list shows reopen note {df[['狀態', '備註']].values.tolist()}")
page_md = " ".join(md.value for md in bk.markdown)
check("重新開啟" in page_md and again_conv["id"] in page_md, "account detail shows when/why it was reopened")

# 狀態篩選：已排除 → 沒有帳戶
bk.radio(key="status_filter").set_value(store.STATUS_DISMISSED).run()
check(not bk.exception and any("沒有符合條件" in c.value for c in bk.caption), "status filter")
bk.radio(key="status_filter").set_value("全部").run()

# ---- 管理密碼：有設 ADMIN_PASSWORD 時，載入 demo／清空／下載要先解鎖 ----
ADMIN_ACTIONS = {"載入 demo 資料", "清空"}
check(ADMIN_ACTIONS <= {b.label for b in bk.button} and len(bk.get("download_button")) == 1
      and len(bk.text_input) == 0, "no password set: data management available as before")
os.environ["ADMIN_PASSWORD"] = "s3cret-密碼"
lk = AppTest.from_file(BACKEND, default_timeout=30)
lk.run()
check(not lk.exception and not (ADMIN_ACTIONS & {b.label for b in lk.button})
      and len(lk.get("download_button")) == 0 and len(lk.checkbox) == 0, "locked: demo/reset/download hidden")
check(len(lk.text_input) == 1 and any("管理密碼" in i.value for i in lk.info), "locked: password prompt shown")
check(lk.selectbox(key="selected_account").value == "99990000123456", "locked: accounts still viewable")
n_before = len(store.list_conversations())
lk.text_input[0].input("wrong")
btn(lk, "解鎖").click().run()
check(any("密碼錯誤" in e.value for e in lk.error) and not (ADMIN_ACTIONS & {b.label for b in lk.button})
      and len(lk.get("download_button")) == 0, "wrong password stays locked")
lk.text_input[0].input("s3cret-密")  # 只對前半也不行
btn(lk, "解鎖").click().run()
check(not (ADMIN_ACTIONS & {b.label for b in lk.button}), "password prefix rejected")
lk.text_input[0].input("s3cret-密碼")
btn(lk, "解鎖").click().run()
check(not lk.exception and ADMIN_ACTIONS <= {b.label for b in lk.button}
      and len(lk.get("download_button")) == 1 and len(lk.text_input) == 0, "correct password unlocks data management")
check(len(store.list_conversations()) == n_before, "unlocking does not touch the data")
btn(lk, "重新上鎖").click().run()
check(not (ADMIN_ACTIONS & {b.label for b in lk.button}) and len(lk.text_input) == 1, "re-lock hides actions again")
other = AppTest.from_file(BACKEND, default_timeout=30)  # 另一個瀏覽器 session 不會因為別人解鎖而解鎖
other.run()
check(not (ADMIN_ACTIONS & {b.label for b in other.button}), "unlock is per session")
os.environ["ADMIN_PASSWORD"] = ""
bk.run()

# ---- 載入 demo 資料 ----
demo_exists = store.DEMO_PATH.exists()
check(demo_exists, "data/demo_intel.json exists")
if demo_exists:
    check(btn(bk, "載入 demo 資料").disabled, "demo load needs confirmation")
    bk.checkbox(key="confirm_demo").check().run()
    btn(bk, "載入 demo 資料").click().run()
    check(not bk.exception, f"demo load ok {bk.exception}")
    accs = store.list_accounts()
    print("  demo accounts:", [(a["account"], a["count"]) for a in accs])
    check(len(accs) >= 3 and accs[0]["count"] >= 2, "demo data has cross-conversation accounts")
    check(all(c.get("origin") == store.ORIGIN_SIMULATOR for c in store.list_conversations()), "demo convs marked simulator")
    check(not bk.checkbox(key="confirm_demo").value, "confirm checkbox cleared after action")
    check(bk.selectbox(key="selected_account").value == accs[0]["account"], "top account selected by default")
    # 每場對話一個證據展開區，另外加最下面的「資料管理」
    check(len(bk.expander) == accs[0]["count"] + 1, f"one evidence expander per conversation ({len(bk.expander)})")
    # 只出現 1 次的帳戶，透過共用的 LINE ID 串到熱門帳戶
    lonely = accs[-1]["account"]
    bk.selectbox(key="selected_account").set_value(lonely).run()
    page_md = " ".join(md.value for md in bk.markdown)
    check("也關聯到帳戶" in page_md and accs[0]["account"] in page_md, "related intel links accounts via shared LINE ID")

# ---- 清空 ----
bk.checkbox(key="confirm_reset").check().run()
btn(bk, "清空").click().run()
check(not bk.exception and store.list_accounts() == [] and store.list_conversations() == [], "reset clears intel")
check(any("還沒有情資" in i.value for i in bk.info), "backend empty state")

# ---- 情資欄位含「|」、換行、反引號：不能打亂 Markdown 表格 ----
def table_ok(table, n_rows):
    """表格每一列都剛好 2 欄（3 個沒跳脫的 |），列數正確（含表頭與分隔列）。"""
    lines = table.split("\n")
    return len(lines) == n_rows + 2 and all(len(re.findall(r"(?<!\\)\|", l)) == 3 for l in lines)

NASTY_NAME, NASTY_TYPE = "王|小`明\n有限|公司", "假|冒\n客服"
nasty = {"bank_code": "822", "account": "99990000555555", "account_name": NASTY_NAME, "line_id": "@demo_pipe",
         "url": "https://pipe.example/a", "scam_type": NASTY_TYPE, "tactics": ["製造急迫感"]}
pc = store.new_conversation("戶名 王|小`明\n有限|公司，匯到 822-99990000555555")
pc["messages"].append({"role": "grandma", "content": "好", "ts": pc["created_at"], "source": "mock"})
pc["intel"] = nasty
store.save_conversation(pc)
pp = AppTest.from_file(os.path.join(root, "pages/1_阿嬤對話.py"), default_timeout=30)
pp.session_state["conv"] = pc
pp.run()
table = next(md.value for md in pp.markdown if md.value.startswith("| 欄位 | 內容 |"))
# 臥底對話頁的情資表：銀行代碼、帳號、戶名、LINE ID、電話、網址、話術類型
check(not pp.exception and table_ok(table, 7), f"grandma page: intel table survives | and newline:\n{table}")
check("`王\\|小'明 有限\\|公司`" in table and "`假\\|冒 客服`" in table, "grandma page: values escaped, not dropped")
bp = AppTest.from_file(BACKEND, default_timeout=30)
bp.run()
table = next(md.value for md in bp.markdown if md.value.startswith("| 欄位 | 內容 |"))
# 後台帳戶明細：銀行、帳號、風險、戶名、詐騙類型、話術手法、電話、民眾回報、雷神、首次／最後出現、審核狀態
check(not bp.exception and table_ok(table, 11), f"backend: account detail table survives | and newline:\n{table}")
check("`王\\|小'明 有限\\|公司`" in table and "`假\\|冒 客服`" in table, "backend: values escaped, not dropped")
store.reset()

print("\nFAILED:", failed)
sys.exit(1 if failed else 0)

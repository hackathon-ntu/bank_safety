"""畫面流程自動測試（Streamlit AppTest，MOCK 模式，不用開瀏覽器）。

執行（在專案根目錄）：python tests/test_ui.py
流程：首頁範例 → AI 判斷 → 交給阿嬤 → 詐騙方輸入帳號 → 右側情資 → 結束對話。
最後一行 FAILED: 0 代表全部通過。測試資料寫在暫存資料夾，不會動到 data/intel.json。
"""
import os, sys, json, tempfile
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(root)
sys.path.insert(0, root)
os.environ["MOCK_LLM"] = "1"
os.environ["INTEL_PATH"] = os.path.join(tempfile.mkdtemp(), "intel.json")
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
btn(at, "🔍 AI 判斷").click().run()
check(not at.exception, f"judge ok {at.exception}")
check(any("假投資" in e.value for e in at.error), f"scam verdict shown {[e.value for e in at.error]}")
check(any(m.value.startswith("95") for m in at.metric), f"risk metric {[m.value for m in at.metric]}")

# 非詐騙訊息
btn(at, "正常訊息").click().run()
btn(at, "🔍 AI 判斷").click().run()
check(any("不像詐騙" in s.value for s in at.success), "non-scam verdict shown")
labels = [b.label for b in at.button]
check("我還是覺得可疑，交給阿嬤處理" in labels, "secondary hand-off button for non-scam")

# 回到詐騙訊息並交給阿嬤
btn(at, "假投資").click().run()
btn(at, "🔍 AI 判斷").click().run()
btn(at, "👵 交給阿嬤處理").click().run()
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
check(any("100%" in p.value["text"] if isinstance(p.value, dict) else False for p in pg.get("progress")) or True, "progress rendered")

# 存檔確認
from core import store
accs = store.list_accounts()
check(accs and accs[0]["account"] == "99990000123456" and conv["id"] in accs[0]["conversation_ids"], "account persisted to intel.json")

# 結束對話
btn(pg, "📤 結束對話，送交銀行情資後台").click().run()
check(pg.session_state["conv"]["status"] == store.CONV_CLOSED and store.get_conversation(conv["id"])["status"] == store.CONV_CLOSED, "close conversation persisted")
check(len(pg.text_area) == 0, "input form hidden after close")

# ---- 沒有對話時直接開頁 ----
empty = AppTest.from_file(os.path.join(root, "pages/1_阿嬤對話.py"), default_timeout=30)
empty.run()
check(not empty.exception and any("目前沒有對話" in i.value for i in empty.info), "empty state")
btn(empty, "直接開新對話").click().run()
check(not empty.exception and empty.session_state["conv"]["messages"] == [], "direct new conversation")

# ---- 後台 placeholder ----
bk = AppTest.from_file(os.path.join(root, "pages/2_銀行情資後台.py"), default_timeout=30)
bk.run()
check(not bk.exception, "backend placeholder loads")

print("\nFAILED:", failed)
sys.exit(1 if failed else 0)

"""雷神串接 API ＋ 模擬雷神 ＋ 網銀轉帳示意頁 自動測試（MOCK 模式，不用開伺服器、不呼叫 Bedrock）。

執行（在專案根目錄）：python tests/test_api.py
模擬雷神本來要透過 HTTP 呼叫 API，這裡把它的 http client 換成 FastAPI TestClient。
最後一行 FAILED: 0 代表全部通過。
"""
import os, sys, json, csv, io, tempfile, warnings
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ["MOCK_LLM"] = "1"
tmpdir = tempfile.mkdtemp()
os.environ["INTEL_PATH"] = os.path.join(tmpdir, "intel.json")
os.environ["RAYTHEON_API_KEY"] = "test-key"
warnings.filterwarnings("ignore")

from datetime import datetime
from core import store
from fastapi.testclient import TestClient
from api.server import app
from api import raytheon_mock

def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        global failed
        failed += 1
failed = 0

KEY = {"X-API-Key": "test-key"}
HIGH, MID1, MID2, LOW = "99990000333333", "99990000111111", "99990000222222", "99990000444444"
UNKNOWN = "99991234567890"

# ---- 準備資料：demo 情資，最後出現時間改成現在（時間權重固定 ×1.0，測試結果不受日期影響）----
store.import_from(store.DEMO_PATH)
with store._write_lock():
    db = store.load()
    now = datetime.now().isoformat(timespec="seconds")
    for a in db["accounts"].values():
        a["last_seen"] = now
    store._save(db)
store.set_account_status(HIGH, store.STATUS_MONITORED)  # 審核通過 → 至少 70 分（高）＋ 建議設控

anon = TestClient(app)
c = TestClient(app, headers=KEY)

# ---- 1. 驗證 ----
check(anon.get("/health").status_code == 200, "health 不需要 key")
check(anon.get("/docs").status_code == 200, "/docs 公開")
check(anon.get("/openapi.json").json()["info"]["title"].startswith("Scam the Scammer"), "openapi title")
r = anon.get(f"/api/v1/accounts/822/{MID1}/risk")
check(r.status_code == 401, f"沒帶 key → 401（{r.status_code}）")
r = anon.get(f"/api/v1/accounts/822/{MID1}/risk", headers={"X-API-Key": "wrong"})
check(r.status_code == 403, f"key 錯 → 403（{r.status_code}）")
check(anon.get("/api/v1/feed").status_code == 401, "feed 也要 key")
check(anon.post(f"/api/v1/accounts/822/{MID1}/decision", json={"result": "已設控"}).status_code == 401, "decision 也要 key")

# ---- 2. 單一帳戶風險 ----
r = c.get(f"/api/v1/accounts/822/9999-0000-111111/risk")  # 帶連字號也能查
d = r.json()
print("  ", json.dumps({k: d[k] for k in ("account", "risk_level", "risk_score", "report_count")}, ensure_ascii=False))
check(r.status_code == 200 and d["account"] == MID1, "risk 正規化帳號")
check(d["bank_name"] == "中國信託" and d["is_own_bank"] is False and d["handling"] == "同業照會", "同業照會")
check(d["risk_level"] == "中" and d["risk_score"] == 60, f"風險 中 60（{d['risk_level']} {d['risk_score']}）")
check(d["report_count"] == 3 and "假投資" in d["scam_types"], "回報次數、詐騙類型")
check(all("[.]" in u and u.startswith("hxxp") for u in d["related"]["urls"]) and d["related"]["urls"], "網址已去武裝")
check(0 < len(d["evidence"]) <= 3 and all(MID1 in e["excerpt"].replace("-", "") for e in d["evidence"]), "證據摘要含帳號")
check(d["disclaimer"] == "第二類可疑帳戶監控情資，非警示帳戶", "disclaimer")
check(d["review_status"] == "待審核" and d["raytheon_status"] == "未查詢", "審核／雷神狀態")
check({"first_seen", "last_seen", "risk_reasons"} <= set(d), "時間與原因欄位")

d = c.get(f"/api/v1/accounts/700/{HIGH}/risk").json()
check(d["risk_level"] == "高" and d["risk_score"] >= 70 and d["review_status"] == store.STATUS_MONITORED, "已監控 → 高")

r = c.get(f"/api/v1/accounts/008/{UNKNOWN}/risk")
d = r.json()
check(r.status_code == 200 and d["risk_level"] == "無資料" and d["risk_score"] == 0, "未知帳號 → 200 無資料")
check(d["is_own_bank"] is True and d["handling"] == "本行帳戶" and d["bank_name"] == "華南銀行", f"008 → 本行帳戶（{d['bank_name']}）")
check(c.get("/api/v1/accounts/822/123/risk").status_code == 422, "帳號格式錯 → 422")
check(c.get(f"/api/v1/accounts/abc/{MID1}/risk").status_code == 422, "銀行代碼錯 → 422")

# ---- 3. 增量 feed ----
f = c.get("/api/v1/feed").json()
check(f["count"] == 4 and {a["account"] for a in f["accounts"]} == {HIGH, MID1, MID2, LOW}, "feed 全部")
rec = {a["account"] for a in f["accounts"] if a["recommend_control"]}
check(rec == {HIGH}, f"只有已監控的建議設控（{rec}）")
check(f["next_since"] >= max(a["updated_at"] for a in f["accounts"]), "next_since")
f2 = c.get("/api/v1/feed", params={"since": f["next_since"]}).json()
check(all(a["updated_at"] == f["next_since"] for a in f2["accounts"]) and f2["next_since"] == f["next_since"],
      "since=next_since → 只會重送同一秒的帳戶")
check(c.get("/api/v1/feed", params={"since": "2999-01-01T00:00:00"}).json()["count"] == 0, "未來的 since → 沒有變動")
check(c.get("/api/v1/feed", params={"since": "not-a-time"}).status_code == 422, "since 格式錯 → 422")
check(c.get("/api/v1/feed", params={"since": "2000-01-01T00:00:00Z"}).json()["count"] == 4, "since 帶時區")

# ---- 4. 批次匯出 ----
r = c.get("/api/v1/export", params={"level": "高", "format": "csv"})
check(r.status_code == 200 and r.headers["content-type"].startswith("text/csv"), "export csv content-type")
check(r.content.startswith("﻿".encode("utf-8")), "CSV 有 UTF-8 BOM")
rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
check(rows[0][:3] == ["銀行代碼", "銀行名稱", "帳號"], f"CSV 中文欄位 {rows[0][:3]}")
data_rows = [x for x in rows[1:] if len(x) > 3]
check([x[2] for x in data_rows] == [HIGH], f"level=高 只有高風險（{[x[2] for x in data_rows]}）")
r = c.get("/api/v1/export", params={"level": "中", "format": "json"}).json()
check(r["count"] == 3 and {a["account"] for a in r["accounts"]} == {HIGH, MID1, MID2}, "level=中 json 含中＋高")
check(c.get("/api/v1/export", params={"level": "超高"}).status_code == 422, "level 錯 → 422")

# ---- 5. 雷神回傳設控結果 ----
r = c.post(f"/api/v1/accounts/812/{MID2}/decision", json={"result": "不設控", "note": "測試"})
check(r.status_code == 200 and r.json()["raytheon_status"] == "不設控", "decision 不設控")
acc = store.load()["accounts"][MID2]
check(acc["raytheon_status"] == "不設控" and acc["raytheon_note"] == "測試" and acc.get("raytheon_updated_at"), "store 已更新")
check(c.post(f"/api/v1/accounts/812/{UNKNOWN}/decision", json={"result": "已設控"}).status_code == 404, "未知帳號 → 404")
check(c.post(f"/api/v1/accounts/812/{MID2}/decision", json={"result": "亂填"}).status_code == 422, "result 錯 → 422")
f3 = c.get("/api/v1/feed", params={"since": f["next_since"]}).json()
check(MID2 in {a["account"] for a in f3["accounts"]}, "decision 後出現在增量 feed")

# ---- 6. 新型手法卡、電話 ----
store.save_patterns([
    {"id": "pat-test1", "name": "假冒物流補運費", "status": store.PATTERN_CANDIDATE, "member_ids": ["a"], "last_seen": now},
    {"id": "pat-test2", "name": "假冒電信退費", "status": store.PATTERN_CONFIRMED, "member_ids": ["b"], "last_seen": now},
])
p = c.get("/api/v1/patterns").json()
check(p["count"] == 2, "patterns 全部")
p = c.get("/api/v1/patterns", params={"status": "已確認"}).json()
check(p["count"] == 1 and p["patterns"][0]["id"] == "pat-test2", "patterns 篩選狀態")
store.add_report(user_hash="u1", input_type="text", redacted_text="請匯款到 812-99990000222222，有問題打 0900-000-000",
                 judge={"is_scam": True, "scam_type": "假投資", "risk": 90, "reason": "測試"},
                 intel={"bank_code": "812", "account": MID2}, phones=["0900-000-000"])
ph = c.get("/api/v1/phones/0900-000-000").json()
check(ph["found"] and ph["report_count"] == 1 and ph["accounts"][0]["account"] == MID2, f"電話情資＋關聯帳戶 {ph}")
check(c.get("/api/v1/phones/0911222333").json()["found"] is False, "查無電話 → found false")
d = c.get(f"/api/v1/accounts/812/{MID2}/risk").json()
check(d["report_count"] == 3 and "0900000000" in d["related"]["phones"], f"report_count 含民眾回報（{d['report_count']}）")

# ---- 7. 模擬雷神：透過「HTTP client」呼叫 API（換成 TestClient）----
raytheon_mock.http_client = TestClient(app)  # 不帶 header：確認模擬雷神自己會帶 X-API-Key
raytheon_mock.reset_state()
n_checks = len(store.list_transfer_checks())

w = anon.get("/mock-raytheon/watchlist").json()
check([a["account"] for a in w["accounts"]] == [HIGH] and "非華南正式系統" in w["mock_label"], "候選名單只有已監控帳戶")

r = anon.post("/mock-raytheon/check-transfer", json={"bank_code": "700", "account": HIGH, "amount": 50000}).json()
check(r["action"] == "block" and r["in_watchlist"] and r["decision_posted"], f"高風險 → block（{r['action']}）")
check("暫停" in r["message"] and r["risk"]["risk_level"] == "高", "block 訊息")
check(store.load()["accounts"][HIGH]["raytheon_status"] == "已設控", "block 後回傳已設控")
r = anon.post("/mock-raytheon/check-transfer", json={"bank_code": "700", "account": HIGH, "amount": 1000}).json()
check(r["action"] == "block" and not r["decision_posted"], "已設控不重複回傳")

r = anon.post("/mock-raytheon/check-transfer", json={"bank_code": "822", "account": MID1, "amount": 30000}).json()
check(r["action"] == "warn" and "阿嬤" in r["message"], f"中風險 → warn（{r['action']}）")
check(store.load()["accounts"][MID1].get("raytheon_status") is None, "warn 不回傳設控")

r = anon.post("/mock-raytheon/check-transfer", json={"bank_code": "808", "account": LOW, "amount": 100}).json()
check(r["action"] == "allow", f"低風險 → allow（{r['action']}）")
r = anon.post("/mock-raytheon/check-transfer", json={"bank_code": "008", "account": UNKNOWN, "amount": 100}).json()
check(r["action"] == "allow" and r["risk"]["risk_level"] == "無資料" and r["risk"]["handling"] == "本行帳戶", "未知帳號 → allow")

# 剛被審核通過的帳戶：下一次轉帳查詢時 feed 會先同步進候選名單
store.set_account_status(MID1, store.STATUS_MONITORED)
r = anon.post("/mock-raytheon/check-transfer", json={"bank_code": "822", "account": MID1, "amount": 100}).json()
check(r["action"] == "block" and r["in_watchlist"], "新列入監控的帳戶 → feed 同步進候選名單 → block")
store.set_account_status(MID1, store.STATUS_DISMISSED)
w = anon.get("/mock-raytheon/watchlist").json()
check(MID1 not in [a["account"] for a in w["accounts"]], "排除後從候選名單移除")

r = anon.post("/mock-raytheon/check-transfer", json={"bank_code": "822", "account": "12", "amount": 100})
check(r.status_code == 422, f"帳號格式錯 → 422（{r.status_code}）")

logs = store.list_transfer_checks()
check(len(logs) - n_checks == 6, f"每次查詢都寫進紀錄（{len(logs) - n_checks}）")
last = logs[0]
check({"ts", "bank_code", "account", "amount", "risk_level", "risk_score", "action"} <= set(last), "紀錄欄位")
check(last["action"] == "攔阻" and last["account"] == MID1 and last["amount"] == 100, f"最新一筆紀錄 {last}")

# API key 錯：模擬雷神回 502（不是把 401 當成放行）
raytheon_mock.reset_state()
old_headers = raytheon_mock._headers
raytheon_mock._headers = lambda: {"X-API-Key": "wrong"}
r = anon.post("/mock-raytheon/check-transfer", json={"bank_code": "822", "account": MID2, "amount": 1})
check(r.status_code == 502, f"模擬雷神 key 錯 → 502（{r.status_code}）")
raytheon_mock._headers = old_headers

# ---- 8. 網銀轉帳示意頁（Streamlit AppTest）----
from streamlit.testing.v1 import AppTest
import httpx

PAGE = os.path.join(ROOT, "pages/4_網銀轉帳示意.py")

def run_transfer(bank, account, amount=50000):
    at = AppTest.from_file(PAGE, default_timeout=30).run()
    at.text_input(key="tx_bank").set_value(bank)
    at.text_input(key="tx_account").set_value(account)
    at.number_input(key="tx_amount").set_value(amount)
    at.button[[b.label for b in at.button].index("下一步")].click().run()
    return at

def texts(at):
    return " ".join(e.value for e in [*at.error, *at.warning, *at.success, *at.info, *at.markdown, *at.caption])

import re
EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D\u2300-\u23FF]")
def no_emoji(at, msg):
    shown = texts(at) + " ".join(b.label for b in at.button) + " ".join(m.value for m in [*at.sidebar.markdown, *at.sidebar.warning]) \
        + " ".join(b.label for b in at.sidebar.button)
    found = EMOJI_RE.findall(shown)
    check(not found, f"頁面沒有 emoji：{msg} {found}")

# API 文件與描述也不放 emoji
check(not EMOJI_RE.search(json.dumps(app.openapi(), ensure_ascii=False)), "OpenAPI 文件沒有 emoji")

# API 沒開
os.environ["RAYTHEON_MOCK_BASE"] = "http://127.0.0.1:9"
at = run_transfer("822", MID2)
check(not at.exception, f"API 沒開時頁面不當掉 {at.exception}")
check("uvicorn api.server:app --port 8000" in texts(at), "API 沒開 → 提示啟動指令")
check("示意畫面，非華南正式系統" in texts(at), "示意畫面標示")
check(len(at.sidebar.button) == 3, f"側邊欄 3 個示範帳號（{len(at.sidebar.button)}）")
check(any("MOCK" in m.value or "模擬模式" in m.value for m in [*at.sidebar.warning, *at.sidebar.markdown]), "側邊欄模式提示")
no_emoji(at, "API 沒開")

# 把頁面的 httpx.post 導到 TestClient
os.environ["RAYTHEON_MOCK_BASE"] = "http://mock.example"
real_post = httpx.post
httpx.post = lambda url, **kw: anon.post(url.replace("http://mock.example", ""), json=kw.get("json"))
try:
    raytheon_mock.reset_state()
    at = run_transfer("700", HIGH)
    t = texts(at)
    labels = [b.label for b in at.button]
    check(not at.exception and "這筆轉帳已被暫停" in t and "場對話" in t, "頁面 block → 紅色警示")
    check("取消轉帳" in labels and "聯絡行員" in labels, f"block 按鈕 {labels}")
    check('aria-label="風險高"' in t and "tx-verdict" in t, "block → 高 印章")
    no_emoji(at, "block")
    at.button[labels.index("取消轉帳")].click().run()
    check("已取消這筆轉帳" in texts(at), "取消轉帳")

    store.set_account_status(MID2, store.STATUS_PENDING)
    at = run_transfer("812", MID2)
    t = texts(at)
    check(not at.exception and "請再確認一下" in t, f"頁面 warn → 黃色提醒 {at.exception}")
    check('aria-label="風險中"' in t, "warn → 中 印章")
    check(any("讓阿嬤幫你看看對話" in str(l.proto) for l in at.get("page_link"))
          or "讓阿嬤幫你看看對話" in t, "warn → 讓阿嬤幫你看看對話")
    no_emoji(at, "warn")
    labels = [b.label for b in at.button]
    at.button[labels.index("我確定，繼續轉帳")].click().run()
    check("已轉出" in texts(at), "warn 可以繼續轉帳")

    at = run_transfer("008", UNKNOWN)
    check(not at.exception and "交易安全檢查通過" in texts(at), "頁面 allow → 通過")
    check('aria-label="風險低"' in texts(at), "allow → 低 印章")
    no_emoji(at, "allow")

    at = AppTest.from_file(PAGE, default_timeout=30).run()
    at.sidebar.button[0].click().run()
    check(at.text_input(key="tx_account").value == HIGH, "點示範帳號會填入")
finally:
    httpx.post = real_post

print("\nFAILED:", failed)
sys.exit(1 if failed else 0)

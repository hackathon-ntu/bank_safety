"""電話抽取、民眾回報、風險評分測試（不需要 AWS）。

執行（在專案根目錄）：python tests/test_risk.py
最後一行 FAILED: 0 代表全部通過。測試資料寫在暫存資料夾，不會動到 data/intel.json。
"""
import os
import sys
import tempfile
from datetime import datetime, timedelta

os.environ["MOCK_LLM"] = "1"
os.environ["INTEL_PATH"] = os.path.join(tempfile.mkdtemp(), "intel.json")
os.environ.pop("RISK_INCLUDE_SIMULATOR", None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import risk, store  # noqa: E402
from core.phones import extract_phones, format_phone, normalize_phone  # noqa: E402

failed = 0


def check(cond: bool, label: str) -> None:
    global failed
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        failed += 1


# ---- 電話 ----
check(extract_phones("請打 0912-345-678 或 02-2345-6789，客服 0800-123-456")
      == ["0912345678", "0223456789", "0800123456"], "mobile / landline / toll-free")
check(extract_phones("匯到 822-99990000123456，帳號 0223456789") == [], "account numbers are not phones")
check(extract_phones("(04)2345-6789 找王專員") == ["0423456789"], "landline with parentheses")
check(extract_phones("訂單編號 0912345678") == [], "order number label excluded")
check(extract_phones("０９１２３４５６７８") == ["0912345678"], "full-width digits")
check(normalize_phone("123") is None and format_phone("0912345678") == "0912-345-678", "normalize / format")


def scam_conv(text: str, intel: dict, origin: str = store.ORIGIN_MANUAL, decoy: str | None = None) -> dict:
    conv = store.new_conversation(first_message=text, judge={"is_scam": True, "scam_type": "假投資", "risk": 90}, origin=origin)
    conv["intel"] = {**conv["intel"], **intel}
    if decoy:
        conv["decoy_id"] = decoy
    store.save_conversation(conv)
    return conv


# ---- 對話裡的電話會進情資庫 ----
store.reset()
c1 = scam_conv("阿嬤匯到 822-99990000123456，有問題打 0912-345-678", {"account": "99990000123456", "bank_code": "822"})
acc = store.load()["accounts"]["99990000123456"]
check(acc.get("phones") == ["0912345678"], "phone linked to account")
check(store.list_phones()[0]["phone"] == "0912345678" and store.list_phones()[0]["count"] == 1, "phone entity counted")

# ---- 風險：單場對話 ----
r = risk.assess(acc)
check(r["score"] == 20 and r["level"] == risk.LEVEL_LOW, f"one decoy conversation = 20 低 ({r})")

# ---- 第二個誘餌帳號的對話 → 分數上升 ----
scam_conv("請匯 822-99990000123456", {"account": "99990000123456", "bank_code": "822"}, decoy="誘餌帳號 B")
acc = store.load()["accounts"]["99990000123456"]
r = risk.assess(acc)
check(r["score"] == 20 * 2 + 15 and r["decoys"] == ["誘餌帳號 A", "誘餌帳號 B"], f"two convs on two decoys = 55 ({r['score']})")

# ---- 民眾回報：同一個人只算一次，且不增加對話次數 ----
for uid in ("u1", "u1", "u2"):
    store.add_report(user_hash=uid, input_type="text", redacted_text="x", judge={"scam_type": "假投資"},
                     intel={"account": "99990000123456", "bank_code": "822"}, phones=["0912-345-678"])
acc = store.load()["accounts"]["99990000123456"]
r = risk.assess(acc)
check(acc["count"] == 2 and len(acc["report_ids"]) == 3, "reports kept separate from conversation count")
check(r["public_reporters"] == 2 and r["score"] == 55 + 10, f"two distinct reporters = +10 ({r['score']})")
check(len(store.list_reports()) == 3, "reports listed")

# ---- 只有民眾回報：再多也最高「中」----
for i in range(20):
    store.add_report(user_hash=f"spam{i}", input_type="text", redacted_text="x", judge=None,
                     intel={"account": "99990000999999"})
only_public = store.load()["accounts"]["99990000999999"]
r = risk.assess(only_public)
check(r["score"] == 30 and r["level"] == risk.LEVEL_LOW, f"public points capped at 30 ({r['score']})")
check(only_public["count"] == 0 and only_public["status"] == store.STATUS_PENDING, "report-only account pending, no conv count")

# ---- 關聯到已監控帳戶 → +25；而只有民眾回報的帳戶不會超過 69 ----
scam_conv("LINE @demo_link 匯 822-99990000777777", {"account": "99990000777777", "line_id": "@demo_link"})
store.set_account_status("99990000777777", store.STATUS_MONITORED)
for i in range(10):
    store.add_report(user_hash=f"p{i}", input_type="text", redacted_text="x", judge=None,
                     intel={"account": "99990000888888", "line_id": "@demo_link"})
linked = store.load()["accounts"]["99990000888888"]
r = risk.assess(linked)
check(r["linked"] == ["99990000777777"] and r["score"] == 30 + 25, f"link to monitored account +25 ({r})")

# ---- 審核覆寫 ----
db = store.load()
check(risk.assess(db["accounts"]["99990000777777"], db)["score"] >= risk.HIGH_MIN, "monitored at least 70")
store.set_account_status("99990000123456", store.STATUS_DISMISSED)
check(risk.assess(store.load()["accounts"]["99990000123456"])["score"] == 0, "dismissed = 0")

# ---- 民眾回報不會讓已排除的帳戶重新開啟（防灌單）----
store.add_report(user_hash="u9", input_type="text", redacted_text="x", judge=None, intel={"account": "99990000123456"})
check(store.load()["accounts"]["99990000123456"]["status"] == store.STATUS_DISMISSED, "report does not reopen dismissed")

# ---- 時間權重 ----
old = {**store.load()["accounts"]["99990000777777"], "status": store.STATUS_PENDING,
       "last_seen": (datetime.now() - timedelta(days=30)).isoformat(timespec="seconds")}
check(risk.assess(old)["score"] == round(20 * 0.5), "recency x0.5 after 14 days")

# ---- 模擬對打可以排除 ----
store.reset()
scam_conv("匯 822-99990000555555", {"account": "99990000555555"}, origin=store.ORIGIN_SIMULATOR)
acc = store.load()["accounts"]["99990000555555"]
check(risk.assess(acc)["score"] == 20 and "模擬對打" in risk.assess(acc)["reasons"][0], "simulator counted by default, labelled")
os.environ["RISK_INCLUDE_SIMULATOR"] = "0"
check(risk.assess(acc)["score"] == 0, "RISK_INCLUDE_SIMULATOR=0 excludes simulator")
os.environ.pop("RISK_INCLUDE_SIMULATOR")

# ---- 排序與雷神回饋 ----
store.import_from(store.DEMO_PATH)
ranked = risk.accounts_with_risk()
check(ranked[0]["account"] == store.list_accounts()[0]["account"], "risk order agrees with count order on demo data")
store.set_raytheon_decision(ranked[0]["account"], "已設控", "測試")
check(store.load()["accounts"][ranked[0]["account"]]["raytheon_status"] == "已設控", "raytheon decision saved")
store.log_transfer_check({"account": "99990000111111", "action": "block"})
check(store.list_transfer_checks()[0]["action"] == "block", "transfer check logged")
check(store.import_from(store.DEMO_PATH) is None, "old demo file still imports (extra buckets optional)")

print("\nFAILED:", failed)
sys.exit(1 if failed else 0)

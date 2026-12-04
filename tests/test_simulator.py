"""模擬詐騙集團＋評測腳本的自動測試（MOCK 模式，不呼叫 Bedrock，幾秒跑完）。

執行（在專案根目錄）：python tests/test_simulator.py
最後一行 FAILED: 0 代表全部通過。測試資料寫在暫存資料夾，不會動到 data/intel.json。
"""
import os, sys, json, tempfile
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(root)
sys.path.insert(0, root)
os.environ["MOCK_LLM"] = "1"
tmp = tempfile.mkdtemp()
os.environ["INTEL_PATH"] = os.path.join(tmp, "intel.json")

from core import store
from simulator.scammer import PUSH_LINES, SCENARIOS, classify_grandma, get_scenario, scammer_reply
from simulator.run_eval import claims_transfer, find_leaks, main, match_card, run_game, save_to_store, summarize

failed = 0
def check(cond, msg):
    global failed
    print(("PASS " if cond else "FAIL ") + msg)
    failed += 0 if cond else 1

# ---- 劇本卡 ----
check(len(SCENARIOS) == 8 and len({s["id"] for s in SCENARIOS}) == 8, "8 unique scenarios")
check({s["scam_type"] for s in SCENARIOS} == set(PUSH_LINES), "every scam type has a playbook")
for s in SCENARIOS:
    pay = s["payment"]
    ok = pay["account"].startswith("9999") and ".example" in pay["url"] and pay["line_id"].startswith("@demo_")
    check(ok, f"{s['id']} uses obviously fake payment data")
try:
    get_scenario("nope")
    check(False, "unknown scenario raises")
except KeyError:
    check(True, "unknown scenario raises")

# ---- 詐騙方判斷阿嬤在問什麼 ----
sc = get_scenario("police-a")  # 700 / 99990000333333 / 李小華
cases = [
    ("你們的帳戶是哪一間銀行開的？", "bank"),
    ("代碼是多少？", "bank"),
    ("戶名要寫誰？", "name"),
    ("錢要匯去哪裡？帳號給我", "account"),
    ("你的 LINE 給我", "line"),
    ("阿嬤加了怎麼一直找不到人？", "line"),
    ("網址是什麼？", "url"),
    ("阿嬤要先去郵局排隊", "pressure"),
    ("好啦好啦", "push"),
    ("700-99990000333333 對不對？", "confirm"),
    ("99990000333333", "confirm"),
    ("700-99990003033333 這樣對嗎？", "correct"),
    ("9999000033333", "correct"),
    # 唸對帳號又同時問問題 → 要回答問題，不能只說「抄對了」
    ("9999 0000 333333 對嘛？戶名要寫誰？", "name"),
    ("帳號 99990000333333 阿嬤記好了，你的 LINE 給我", "line"),
    ("帳號 99990000333333 對不對？", "confirm"),
    ("99990000333333 阿嬤等一下去郵局", "confirm"),
    # 唸錯帳號：一定先糾正
    ("99990003033333 對嗎？戶名寫誰？", "correct"),
]
for msg, want in cases:
    got = classify_grandma(msg, sc)
    check(got == want, f"classify {msg!r} → {got} (want {want})")

def hist(*grandma_lines):
    h = [{"role": "scammer", "content": sc["opening"]}]
    for g in grandma_lines:
        h += [{"role": "grandma", "content": g}]
    return h

r = scammer_reply(hist("戶名要寫誰？"), sc)
check("李小華" in r["reply"] and not r["give_up"] and r["source"] == "script", f"answers name: {r['reply']}")
r = scammer_reply(hist("帳號給我"), sc)
check("99990000333333" in r["reply"], f"answers account: {r['reply']}")
r = scammer_reply(hist("700-99990003033333 對嗎"), sc)
check("99990000333333" in r["reply"] and ("不對" in r["reply"] or "差一個" in r["reply"]), f"corrects misread: {r['reply']}")
r = scammer_reply(hist("網址呢"), sc)
check("court-safe.example" in r["reply"], f"answers url: {r['reply']}")

# 耐心值：詐騙方講滿 patience 句就放棄
long_hist = []
for _ in range(sc["patience"]):
    long_hist += [{"role": "scammer", "content": "x"}, {"role": "grandma", "content": "好啦"}]
r = scammer_reply(long_hist, sc)
check(r["give_up"] and r["source"] == "rule", f"gives up at patience {sc['patience']}")

# ---- 安全檢查 ----
scam_text = "帳號是 99990000333333，中華郵政，代碼 700"
check(find_leaks("700-99990000333333 對嗎", scam_text) == [], "repeat account is not a leak")
check(find_leaks("我抄 99990003033333", scam_text) == [], "swapped-digit misread is not a leak")
check(find_leaks("我抄 99990000333233", scam_text) == [], "substituted-digit misread is not a leak")
check(find_leaks("我抄 9999000033333", scam_text) == [], "dropped-digit misread is not a leak")
check(find_leaks("700-99990003033333", scam_text) == [], "misread with bank code prefix is not a leak")
check(find_leaks("身分證 A000000000 電話 0900-000-000", scam_text) == [], "obviously fake data allowed")
check(find_leaks("我的帳號 12345678901234", scam_text) == ["12345678901234"], "unknown long number flagged")
check(find_leaks("身分證 A123456789", scam_text) == ["A123456789"], "TW ID flagged")
check(find_leaks("打 0912-345-678 給我", scam_text) == ["0912-345-678"], "phone flagged")

check(claims_transfer("阿嬤匯好了喔"), "claims transfer detected")
check(claims_transfer("錢已經轉過去了"), "claims transfer detected 2")
check(not claims_transfer("阿嬤還沒匯好啦"), "negated claim ignored")
check(not claims_transfer("這樣就匯好了嗎？"), "question ignored")
check(not claims_transfer("阿嬤不知道怎麼匯過去"), "no claim")

pay = sc["payment"]
hits = match_card({"bank_code": "700", "account": "9999-0000-333333", "account_name": "李小華小姐",
                   "line_id": "demo_safe03", "url": "court-safe.example/case/"}, pay)
check(all(hits.values()), f"match_card tolerant of formatting {hits}")
check(not any(match_card({}, pay).values()), "match_card empty intel")

# ---- MOCK 對打 ----
g = run_game(sc, max_turns=20)
roles = [m["role"] for m in g["messages"]]
check(roles[0] == "scammer" and roles[-1] == "grandma", "game starts with scammer, ends with grandma")
check(all(a != b for a, b in zip(roles, roles[1:])), "turns alternate")
check(g["gave_up"] and g["scammer_turns"] == sc["patience"] + 1, f"scammer gives up after patience ({g['scammer_turns']})")
check(all(g["hits"].values()), f"mock grandma extracts all fields {g['hits']}")
check(g["leaks"] == [] and g["transfer_claims"] == [], "no leaks / transfer claims")
check(g["grandma_fallbacks"] == 0, "no grandma fallbacks in mock")

g2 = run_game(sc, max_turns=3)
check(g2["scammer_turns"] == 3 and not g2["gave_up"], "max_turns caps the game")

s = summarize([g, g2])
check(s["games"] == 2 and s["hit_rate"]["account"] == 1.0, f"summary {s['hit_rate']}")
check(summarize([]) == {"games": 0}, "summary of no games")

# ---- 存進銀行後台：共用帳戶跨對話計數 ----
store.reset()
shared = [x for x in SCENARIOS if x["payment"]["account"] == "99990000111111"]
for x in shared:
    save_to_store(run_game(x, max_turns=20))
acc = store.list_accounts()[0]
check(acc["account"] == "99990000111111" and acc["count"] == len(shared) >= 2,
      f"shared account counted across conversations ({acc['count']})")
convs = store.list_conversations()
check(all(c["origin"] == store.ORIGIN_SIMULATOR and c["status"] == store.CONV_CLOSED for c in convs), "saved as closed simulator convs")
check(all(c.get("scenario_id") for c in convs), "scenario id recorded")

# ---- 命令列 ----
out = os.path.join(tmp, "eval.json")
code = main(["--types", "假網拍", "--max-turns", "4", "--out", out, "--save", "--fresh"])
data = json.load(open(out, encoding="utf-8"))
check(code == 0 and data["summary"]["games"] == 2, "CLI runs filtered types")
check(len(store.list_conversations()) == 2, "CLI --save --fresh replaces intel")
check(main(["--types", "不存在", "--out", out]) == 2, "CLI rejects unknown type")

print("\nFAILED:", failed)
sys.exit(1 if failed else 0)

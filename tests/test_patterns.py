"""新型手法偵測（core/patterns.py）＋銀行後台新分頁的自動測試（MOCK 模式，不呼叫 Bedrock）。

執行（在專案根目錄）：python tests/test_patterns.py
最後一行 FAILED: 0 代表全部通過。測試資料寫在暫存資料夾，不會動到 data/intel.json。所有資料皆為假資料。
"""
import os, re, sys, tempfile
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)
os.environ["MOCK_LLM"] = "1"
os.environ["INTEL_PATH"] = os.path.join(tempfile.mkdtemp(), "intel.json")
os.environ["ADMIN_PASSWORD"] = ""

from core import bedrock, patterns, store
from core.personas import get_persona

failed = 0
def check(cond, msg):
    global failed
    print(("PASS " if cond else "FAIL ") + msg)
    failed += 0 if cond else 1

NOVEL = {"is_scam": True, "scam_type": "其他詐騙", "risk": 85, "reason": "測試", "source": "mock"}
ETC_TEXTS = [
    "【監理站】您的ETC通行費欠費未繳，今天內未繳將罰款，請加LINE @demo_etc01 處理，匯到 822-99990000555555",
    "ETC通行費欠費通知：逾期罰單加倍，請撥 0912-000-111 由專員協助繳費",
    "您好，您有一筆ETC通行費欠費，請至連結繳費，或加LINE @demo_etc01 由客服協助",
    "ETC 通行費欠費最後通知，請立即繳費以免罰單，客服電話 0912-000-111",
]


def add_novel_report(i, text, account=None, line_id=None, phones=None, judge=NOVEL):
    return store.add_report(
        user_hash=f"user-{i}", input_type="text", redacted_text=text, judge=judge,
        intel={"account": account, "bank_code": "822" if account else None, "line_id": line_id}, phones=phones,
    )


# ---- 1. candidates ----
store.reset()
check(patterns.candidates() == [], "empty db → no candidates")
# 對話：其他詐騙（候選）、假投資（不是候選）
c1 = store.new_conversation(ETC_TEXTS[0], judge=NOVEL)
c1["intel"] = {**c1["intel"], "account": "99990000555555", "bank_code": "822", "line_id": "@demo_etc01"}
store.save_conversation(c1)
c_inv = store.new_conversation("保證獲利的飆股群組，加LINE @demo_stock888",
                               judge={"is_scam": True, "scam_type": "假投資", "risk": 95})
# 民眾回報：其他詐騙（候選）、類型缺漏但風險高（候選）、其他詐騙但不像詐騙（不是候選）、非詐騙（不是候選）
r1 = add_novel_report(1, ETC_TEXTS[1], phones=["0912000111"])
r_low = add_novel_report(9, "其他類型、風險很低的訊息", judge={"is_scam": False, "scam_type": "其他詐騙", "risk": 10})
r_ok = add_novel_report(8, "媽媽說晚上回家吃飯", judge={"is_scam": False, "scam_type": "非詐騙", "risk": 0})
cands = patterns.candidates()
ids = [c["id"] for c in cands]
check(set(ids) == {c1["id"], r1["id"]}, f"candidates = novel conv + novel report {ids}")
cc = next(c for c in cands if c["id"] == c1["id"])
check(cc["kind"] == "對話" and cc["accounts"] == ["99990000555555"] and cc["line_ids"] == ["@demo_etc01"]
      and set(cc) >= {"id", "kind", "text", "scam_type", "tactics", "accounts", "line_ids", "phones", "created_at"},
      f"conversation candidate fields {cc}")
rc = next(c for c in cands if c["id"] == r1["id"])
check(rc["kind"] == "民眾回報" and rc["phones"] == ["0912000111"], f"report candidate fields {rc}")
long = add_novel_report(7, "x" * 2000, judge={"is_scam": True, "scam_type": None, "risk": 70})
check(any(c["id"] == long["id"] and len(c["text"]) == 600 for c in patterns.candidates()),
      "missing scam_type + is_scam → candidate, text capped at 600")

# ---- 2. below threshold ----
store.reset()
c1 = store.new_conversation(ETC_TEXTS[0], judge=NOVEL)
add_novel_report(1, ETC_TEXTS[1])
check(patterns.analyze() == [], "2 candidates → analyze returns []")
check(patterns.analyze_and_save() == [] and store.list_patterns() == [], "nothing saved below threshold")

# ---- 3. mock grouping ----
add_novel_report(2, ETC_TEXTS[2], line_id="@demo_etc01")
add_novel_report(3, ETC_TEXTS[3], phones=["0912000111"], account="99990000555555")
# 一筆不相干的「其他詐騙」：不應該被併進 ETC 那一群
add_novel_report(4, "恭喜抽中演唱會門票，請先付訂金保留座位", judge=NOVEL)
cards = patterns.analyze()
print("  cards:", [(c["name"], c["keywords"], len(c["member_ids"])) for c in cards])
check(len(cards) == 1, f"one card from ≥3 similar novel candidates ({len(cards)})")
card = cards[0]
check(len(card["member_ids"]) == 4 and "ETC" in card["keywords"], f"card groups the ETC cases {card['member_ids']}")
check(card["status"] == store.PATTERN_CANDIDATE and card["id"].startswith("pat-")
      and card["accounts"] == ["99990000555555"] and card["line_ids"] == ["@demo_etc01"]
      and card["phones"] == ["0912000111"], f"card unions accounts/LINE/phones {card}")
check(card["first_seen"] <= card["last_seen"] and card["suggested_rule"] and card["summary"] and card["name"],
      "card has times, name, summary, rule")
check(patterns.analyze()[0]["id"] == card["id"], "pattern id is stable")
check(patterns.analyze(min_cluster=5) == [], "min_cluster respected")

# LLM 回傳不存在的 id／太小的群 → 丟掉；LLMError → 備援聚類
orig = bedrock.converse_json
bedrock.converse_json = lambda *a, **k: {"patterns": [
    {"name": "假 ETC", "summary": "s", "keywords": ["ETC"], "member_ids": card["member_ids"][:3] + ["ghost-id"], "suggested_rule": "r"},
    {"name": "太小", "member_ids": card["member_ids"][3:]},
]}
llm_cards = patterns.analyze()
check(len(llm_cards) == 1 and llm_cards[0]["member_ids"] == card["member_ids"][:3] and llm_cards[0]["name"] == "假 ETC",
      f"LLM groups validated {[c['member_ids'] for c in llm_cards]}")
def boom(*a, **k):
    raise bedrock.LLMError("down")
bedrock.converse_json = boom
fb = patterns.analyze()
check(len(fb) == 1 and fb[0]["id"] == card["id"], "LLMError → deterministic fallback")
bedrock.converse_json = orig

# ---- 4. save / confirm / reject ----
saved = patterns.analyze_and_save()
check(len(store.list_patterns()) == 1 and store.list_patterns()[0]["id"] == card["id"], "analyze_and_save persists")
store.set_pattern_status(card["id"], store.PATTERN_CONFIRMED)
patterns.analyze_and_save()
check(store.list_patterns()[0]["status"] == store.PATTERN_CONFIRMED, "confirmed status survives re-analysis")
store.set_pattern_status(card["id"], store.PATTERN_REJECTED)
patterns.analyze_and_save()
check(store.list_patterns()[0]["status"] == store.PATTERN_REJECTED, "rejected status survives re-analysis")

# ---- 5. 銀行後台 smoke test ----
from streamlit.testing.v1 import AppTest
BACKEND = os.path.join(ROOT, "pages/2_銀行情資後台.py")

def btn(at, label):
    for b in at.button:
        if b.label == label:
            return b
    raise AssertionError(f"button not found: {label}; have {[b.label for b in at.button]}")

store.import_from(store.DEMO_PATH)
top = store.list_accounts()[0]["account"]
rep_top = add_novel_report(11, "我也收到這個帳號 822-" + top + " 的匯款要求", account=top, line_id="@demo_report01",
                           judge={"is_scam": True, "scam_type": "假投資", "risk": 90})
for i, t in enumerate(ETC_TEXTS[:3]):
    add_novel_report(20 + i, t, line_id="@demo_etc01", phones=["0912000111"])
check(len(patterns.analyze_and_save()) == 1, "demo + 3 ETC reports → 1 pattern card")

bk = AppTest.from_file(BACKEND, default_timeout=30)
bk.run()
check(not bk.exception, f"backend loads with reports/patterns {bk.exception}")
labels = [t.label for t in bk.tabs]
check(labels == ["可疑帳戶", "LINE ID", "網址", "電話", "民眾回報", "新型手法", "雷神串接"], f"tabs without emoji {labels}")
check(bk.selectbox(key="selected_account").value == top, "top account still selected by default")
df = bk.dataframe[0].value
check({"風險", "民眾回報", "雷神", "被回報次數"} <= set(df.columns), f"account list columns {list(df.columns)}")
check(re.fullmatch(r"[高中低] \d+", str(df["風險"].iloc[0])) is not None, f"risk label as text {df['風險'].iloc[0]}")
check(str(df["狀態"].iloc[0]) in store.ACCOUNT_STATUSES, f"status as plain text {df['狀態'].iloc[0]}")
page_md = " ".join(md.value for md in bk.markdown)
check(all(f"| {k} |" in page_md for k in ("風險", "電話", "雷神", "審核狀態")), "account detail shows risk/phone/raytheon rows")
check('class="seal' in page_md and 'aria-label="風險' in page_md, "detail view shows the risk seal")
check({"列入第二類監控", "排除（誤報）"} <= {b.label for b in bk.button}, "review buttons without emoji")
check(any(get_persona(c.get("persona_id"))["name"] in e.label for c in store.list_conversations() for e in bk.expander),
      "evidence expander shows the undercover persona name")
check(any(rep_top["id"] in e.label for e in bk.expander), "report expander under conversation evidence")
check(any("@demo_report01" in md.value or "demo\\_report01" in md.value for md in bk.markdown)
      or any("demo_report01" in md.value for md in bk.markdown), "report intel shown in 民眾回報 tab")
check("localhost:8000/docs" not in page_md and any("localhost:8000/docs" in c.value for c in bk.code),
      "API docs URL shown as code, not a markdown link")
check(any("候選新手法" in c.value for c in bk.caption), "candidate count caption")

# 轉成誘餌目標
promote = [b for b in bk.button if b.label == "轉成誘餌目標"]
check(len(promote) == len(store.list_reports()), f"one promote button per report ({len(promote)})")
promote[0].click().run()
first = store.list_reports()[0]
check(not bk.exception and first["promoted"], "promote button marks report promoted")
check(len([b for b in bk.button if b.label == "轉成誘餌目標"]) == len(store.list_reports()) - 1, "promoted report has no button")
check(any("已轉成誘餌目標" in md.value for md in bk.markdown), "promoted report labelled")
check(any("誘餌目標" in s.value for s in bk.success), "promote flash")

# 新型手法：分析、確認
btn(bk, "分析新型手法").click().run()
check(not bk.exception and any("分析完成" in s.value for s in bk.success), "analyze button + flash")
check(any("ETC" in md.value for md in bk.markdown), "pattern card rendered")
btn(bk, "確認為新手法").click().run()
check(not bk.exception and store.list_patterns()[0]["status"] == store.PATTERN_CONFIRMED, "confirm button persists")
check("確認為新手法" not in [b.label for b in bk.button], "confirmed card hides buttons")

# 雷神串接：設控結果＋轉帳查詢紀錄
store.set_raytheon_decision(top, "已設控", "模擬雷神自動設控")
store.log_transfer_check({"bank_code": "822", "account": top, "amount": 50000, "risk_level": "高", "action": "攔阻"})
bk.run()
check(not bk.exception, f"backend with raytheon data {bk.exception}")
check(str(bk.dataframe[0].value["雷神"].iloc[0]) == "已設控", "account list shows 雷神 status")
frames = [d.value for d in bk.dataframe]
check(any("處置" in f.columns and "攔阻" in f["處置"].tolist() for f in frames), "transfer checks table")
check(any("回傳時間" in f.columns for f in frames), "raytheon decisions table")

# ---- 6. 不用 emoji：後台與首頁的文字、按鈕、分頁、表格都不能出現 emoji ----
EMOJI = re.compile("[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U00002B00-\U00002BFF\U0000FE0F\U0000200D]")
store.add_report(user_hash="user-x", input_type="image", redacted_text="截圖回報", judge=NOVEL, intel={})
bk.run()
texts = ([md.value for md in bk.markdown] + [c.value for c in bk.caption] + [b.label for b in bk.button]
         + [t.label for t in bk.tabs] + [e.label for e in bk.expander] + [m.label for m in bk.metric]
         + [i.value for i in bk.info] + [s.value for s in bk.success] + [w.value for w in bk.sidebar.warning]
         + [x.label for x in bk.selectbox] + [str(o) for x in bk.selectbox for o in x.options]
         + [str(v) for d in bk.dataframe for v in d.value.astype(str).values.ravel()]
         + [str(c) for d in bk.dataframe for c in d.value.columns])
# 詐騙方訊息本身可能帶 emoji（資料，不是介面），只抓資料裡沒有的 emoji
import json
data_emoji = set(EMOJI.findall(json.dumps(store.load(), ensure_ascii=False)))
bad = [t for t in texts if set(EMOJI.findall(t)) - data_emoji]
check(not bk.exception and not bad, f"no emoji in backend UI {bad[:3]}")
for path in (BACKEND, os.path.join(ROOT, "app.py")):
    src = open(path, encoding="utf-8").read()
    check(not EMOJI.search(src), f"no emoji in source {os.path.basename(path)} {EMOJI.findall(src)[:5]}")

home = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=30)
home.run()
btn(home, "假投資").click().run()
btn(home, "AI 判斷").click().run()
home_texts = ([md.value for md in home.markdown] + [c.value for c in home.caption] + [b.label for b in home.button]
              + [e.value for e in home.error] + [str(o) for x in home.selectbox for o in x.options])
check(not home.exception and not [t for t in home_texts if EMOJI.search(t)], "no emoji in home UI")
check('class="seal' in " ".join(md.value for md in home.markdown), "home judge result shows the risk seal")
from core.personas import PERSONAS
decoys = home.selectbox(key="decoy_id")
check(len(decoys.options) == len(PERSONAS)
      and all(any(p["name"] in o for o in decoys.options) for p in PERSONAS.values()),
      f"one decoy account per persona {decoys.options}")
decoys.set_value("誘餌帳號 C").run()
check(PERSONAS[list(PERSONAS)[2]]["profile"] in " ".join(md.value for md in home.markdown), "selected persona profile shown")
n0 = len(store.list_conversations())
btn(home, "派臥底角色接手").click().run()
conv = home.session_state["conv"]
saved_conv = store.get_conversation(conv["id"])
check(conv["persona_id"] == list(PERSONAS)[2] and saved_conv and saved_conv.get("persona_id") == list(PERSONAS)[2]
      and saved_conv.get("decoy_id") == "誘餌帳號 C" and len(store.list_conversations()) == n0 + 1,
      f"hand-off stores decoy_id + persona_id {conv.get('decoy_id')} {conv.get('persona_id')}")

print("\nFAILED:", failed)
sys.exit(1 if failed else 0)

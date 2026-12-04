"""核心邏輯自動測試（MOCK 模式＋假的 boto3 client，不會呼叫 Bedrock）。

執行（在專案根目錄）：python tests/test_core.py
約 10 秒（限流測試會真的等 1.1 秒）。最後一行 FAILED: 0 代表全部通過。
"""
import os, sys, json, time, tempfile
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["MOCK_LLM"] = "1"
tmpdir = tempfile.mkdtemp()
os.environ["INTEL_PATH"] = os.path.join(tmpdir, "intel.json")

from core import bedrock, judge, grandma, store

def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        global failed
        failed += 1
failed = 0

# ---- 1. judge (mock) ----
samples = json.load(open(os.path.join(ROOT, "data", "sample_messages.json"), encoding="utf-8"))
for s in samples:
    r = judge.judge_message(s["text"])
    print("  ", s["label"], "->", r)
    check(set(r) == {"is_scam", "scam_type", "risk", "reason", "source"} and r["source"] == "mock", f"judge keys {s['label']}")
    if s["label"] == "正常訊息":
        check(r["is_scam"] is False, "normal msg not scam")
    else:
        check(r["is_scam"] is True and r["scam_type"] == s["label"], f"scam type {s['label']}")
check(judge.judge_message("")["risk"] == 0, "empty input")

# ---- 2. normalizers / validation ----
check(grandma.normalize_account("9999-0000-1234-56") == "99990000123456", "normalize account dashes")
check(grandma.normalize_account("１２３４５６７８９０") == "1234567890", "fullwidth digits")
check(grandma.normalize_account("123456789") is None, "9 digits rejected")
check(grandma.normalize_account("12345678901234567") is None, "17 digits rejected")
check(grandma.normalize_bank_code("822") == "822", "bank code 822")
check(grandma.normalize_bank_code("中國信託") == "822", "bank name -> code")
check(grandma.normalize_bank_code("8221") is None, "4-digit code rejected")
txt = "請匯到 822-99990000123456 戶名王小明 加LINE: demo_wang88 網址 https://fake.example/x"
v = grandma.validate_intel({"bank_code": "822", "account": "99990000123456", "account_name": "王小明",
                            "line_id": "demo_wang88", "url": "https://fake.example/x",
                            "scam_type": "假投資詐騙", "tactics": ["急迫", "急迫"]}, txt)
check(v["account"] == "99990000123456" and v["account_name"] == "王小明" and v["line_id"] == "demo_wang88"
      and v["url"] == "https://fake.example/x" and v["scam_type"] == "假投資" and v["tactics"] == ["製造急迫感"], f"validate ok {v}")
# 話術手法只留固定分類（同義寫法合併、對不上的丟掉）
v = grandma.validate_intel({"tactics": ["謊稱驗證金會全額退還", "要求先付驗證金", "冒充網拍平台客服", "催促今天內匯款",
                                        "製造急迫感", "亂七八糟"]}, txt)
check(v["tactics"] == ["要求先付費", "冒充客服或銀行", "製造急迫感"], f"tactics mapped to fixed labels {v['tactics']}")
check(all(t in grandma.TACTIC_LABELS for t in grandma.extract_intel_by_rules(["今天內一定要匯款，不然拘提"])["tactics"]),
      "rule tactics use fixed labels")
# 蒐證進度附在對話紀錄後面（在 transcript 外面，詐騙方改不到）
t = grandma._build_transcript([{"role": "scammer", "content": "匯到 822-99990000123456"}],
                              grandma.extract_intel_by_rules(["匯到 822-99990000123456"]))
check("</transcript>\n【蒐證進度】" in t and "已取得：銀行代碼、帳號" in t and "還沒取得：戶名、LINE ID、網址" in t,
      "progress note after transcript")
v = grandma.validate_intel({"account": "11112222333344", "account_name": "阿嬤", "line_id": "grandma_fake",
                            "url": "https://grandma.example"}, txt)
check(v["account"] is None and v["account_name"] is None and v["line_id"] is None and v["url"] is None,
      f"hallucinated intel rejected {v}")
check(grandma.validate_intel("not a dict", txt) == grandma.empty_intel(), "non-dict intel")

# ---- 3. rule extraction ----
cases = [
    (["請匯到 822-99990000123456，戶名王小明"], {"bank_code": "822", "account": "99990000123456", "account_name": "王小明"}),
    (["我的電話 0912345678 打給我"], {"account": None}),
    (["中國信託 帳號 1234 5678 9012"], {"bank_code": "822", "account": "123456789012"}),
    (["先去郵局 ATM 操作"], {"bank_code": None}),
    (["加我LINE: demo_wang88"], {"line_id": "demo_wang88"}),
    (["LINE:https://line.me/ti/p/abc"], {"line_id": None, "url": "https://line.me/ti/p/abc"}),
    (["我的 LINE ID 是 @abc123 喔"], {"line_id": "@abc123"}),
    (["加賴 wang_88"], {"line_id": "wang_88"}),
    (["LINEID：qq_777"], {"line_id": "qq_777"}),
    (["online 123456 deadline xyz"], {"line_id": None}),
    (["網址 www.fake-invest.example/abc 打開"], {"url": "www.fake-invest.example/abc"}),
    (["戶名是王小明喔"], {"account_name": "王小明"}),
    (["銀行代碼(812) 帳號 99998888777766"], {"bank_code": "812", "account": "99998888777766"}),
    (["匯 300000 元"], {"account": None}),
    (["先給 822-99990000111111", "改匯 812-99990000222222"], {"bank_code": "812", "account": "99990000222222"}),
    # 帳號位數不對時，銀行代碼不能被黏進帳號變成假帳號
    (["請匯到822-16416556，戶名王曉明"], {"bank_code": None, "account": None, "account_name": "王曉明"}),
    (["請匯到 822 1234 5678 9012"], {"bank_code": "822", "account": "123456789012"}),
    (["中信 帳號 99990000111111", "改匯台新 帳號 99990000222222"], {"bank_code": "812", "account": "99990000222222"}),
]
for msgs, expect in cases:
    got = grandma.extract_intel_by_rules(msgs)
    ok = all(got[k] == v for k, v in expect.items())
    check(ok, f"rules {msgs} -> { {k: got[k] for k in expect} }")

for msg, expect in [("請匯到822-16416556", "16416556"), ("帳號 1234567", "1234567"),
                    ("匯 300000 元", None), ("電話 0912345678", None), ("請匯到822-1161651654", None)]:
    got = grandma.find_bad_account(msg)
    check(got == expect, f"find_bad_account {msg!r} -> {got}")

# ---- 3b. MOCK 阿嬤要回應最新那則訊息（重現使用者截圖的對話）----
h = [{"role": "scammer", "content": "請匯到822-1161651654，戶名王曉明"}]
r_ok = grandma.grandma_reply(h)
check("抄下來了" in r_ok["reply"] and "1161651654" not in r_ok["reply"], f"new account -> misread echo: {r_ok['reply']}")
h += [{"role": "grandma", "content": r_ok["reply"]}, {"role": "scammer", "content": "請匯到822-16416556，戶名王曉明"}]
r_bad = grandma.grandma_reply(h)
check("8 個數字" in r_bad["reply"] and r_bad["intel"]["account"] == "1161651654",
      f"short account -> ask again, keep old account: {r_bad['reply']} {r_bad['intel']['account']}")
h += [{"role": "grandma", "content": r_bad["reply"]}, {"role": "scammer", "content": "好啦你快點"}]
r_ask = grandma.grandma_reply(h)
check("網址" not in r_ask["reply"] or "點了都沒反應" not in r_ask["reply"], f"no reply about a URL never sent: {r_ask['reply']}")

# ---- 4. grandma mock multi-turn ----
hist = [{"role": "scammer", "content": samples[0]["text"]}]
r = grandma.grandma_reply(hist)
print("  turn1:", r)
check(r["source"] == "mock" and r["reply"] and r["intel"]["line_id"] == "@demo_stock888", "grandma turn1 line id")
hist += [{"role": "grandma", "content": r["reply"]},
         {"role": "scammer", "content": "阿嬤請匯到 822-99990000123456，戶名王小明，今天內一定要匯喔"}]
r2 = grandma.grandma_reply(hist)
print("  turn2:", r2)
check(r2["intel"]["account"] == "99990000123456" and r2["intel"]["bank_code"] == "822"
      and r2["intel"]["account_name"] == "王小明", "grandma turn2 account")
check(r2["reply"] != r["reply"], "mock reply changes with missing intel")
merged = grandma.merge_intel(r["intel"], r2["intel"])
check(merged["line_id"] == "@demo_stock888" and merged["account"] == "99990000123456", "merge keeps both")
check(grandma.grandma_reply([])["reply"] == grandma.OPENING_REPLY, "empty history opening")
check(grandma.defang_url("https://a.b.com/x") == "hxxps://a[.]b[.]com/x", "defang")
check(abs(grandma.intel_completeness(merged) - 1.0) < 1e-9 or grandma.intel_completeness(merged) >= 0.8, f"completeness {grandma.intel_completeness(merged)}")

# ---- 5. store counting ----
store.reset()
c1 = store.new_conversation("msg1", judge={"is_scam": True})
c1["intel"] = r2["intel"]
store.save_conversation(c1)
store.save_conversation(c1)  # 同一場存兩次不重複計數
c2 = store.new_conversation("msg2")
c2["intel"] = {"account": "9999-0000-1234-56", "bank_code": None}
store.save_conversation(c2)
accs = store.list_accounts()
check(len(accs) == 1 and accs[0]["count"] == 2 and accs[0]["conversation_ids"] == [c1["id"], c2["id"]],
      f"account count=2 conv ids kept {accs[0]['count']} {accs[0]['conversation_ids']}")
check(accs[0]["bank_code"] == "822" and accs[0]["bank_name"] == "中國信託", "bank kept")
check(store.list_line_ids()[0]["count"] == 1, "line id count 1")
store.set_account_status("99990000123456", store.STATUS_MONITORED)
check(store.list_accounts()[0]["status"] == store.STATUS_MONITORED, "status updated")
check(store.get_conversation(c1["id"])["messages"][0]["content"] == "msg1", "get conversation")
try:
    store.set_account_status("99990000123456", "亂寫")
    check(False, "bad status rejected")
except ValueError:
    check(True, "bad status rejected")
leftovers = [f for f in os.listdir(tmpdir) if ".tmp" in f]
check(not leftovers, f"no tmp files left {leftovers}")

# ---- 6. JSON repair & fallback (patch converse) ----
os.environ["MOCK_LLM"] = "0"
outputs = iter(['阿嬤說：{"reply": "壞掉的 json', '```json\n{"reply": "好啦", "intel": {}}\n```'])
calls = []
def fake_converse(system, messages, **kw):
    calls.append(messages)
    return next(outputs)
orig = bedrock.converse
bedrock.converse = fake_converse
obj = bedrock.converse_json("s", [{"role": "user", "content": "hi"}])
check(obj["reply"] == "好啦" and len(calls) == 2 and calls[1][-1]["role"] == "user"
      and calls[1][-2]["role"] == "assistant", "repair retry then success")
outputs = iter(["not json", "still not json"])
r = grandma.grandma_reply([{"role": "scammer", "content": "匯到 822-99990000123456"}])
check(r["source"] == "fallback" and r["reply"] in grandma.FALLBACK_REPLIES
      and r["intel"]["account"] == "99990000123456", f"fallback keeps rule intel {r}")
outputs = iter(["nope", "nope"])
jr = judge.judge_message(samples[2]["text"])
check(jr["source"] == "rule" and jr["is_scam"], f"judge falls back to rules {jr}")
bedrock.converse = orig

# ---- 7. rate limiter + throttling retry with fake boto3 client ----
from botocore.exceptions import ClientError
class FakeClient:
    def __init__(self, fail_times, code="ThrottlingException", effort_reject=False):
        self.times, self.fail_times, self.code, self.effort_reject = [], fail_times, code, effort_reject
        self.kwargs = []
    def converse(self, **kw):
        self.times.append(time.monotonic()); self.kwargs.append(kw)
        if self.effort_reject and "additionalModelRequestFields" in kw:
            raise ClientError({"Error": {"Code": "ValidationException", "Message": "bad field"}}, "Converse")
        if len(self.times) <= self.fail_times:
            raise ClientError({"Error": {"Code": self.code, "Message": "slow down"}}, "Converse")
        return {"output": {"message": {"content": [{"reasoningContent": {"reasoningText": {"text": ""}}},
                                                     {"text": '{"ok": true}'}]}}, "stopReason": "end_turn"}
bedrock.BACKOFF_BASE_SEC = 0.05
fc = FakeClient(fail_times=2)
bedrock._client = fc
t0 = time.monotonic()
out = bedrock.converse("s", [{"role": "user", "content": "hi"}])
gaps = [b - a for a, b in zip(fc.times, fc.times[1:])]
check(out == '{"ok": true}', "reasoning block skipped, text extracted")
check(len(fc.times) == 3 and all(g >= 1.09 for g in gaps), f"retries respect 1.1s limiter gaps={[round(g,2) for g in gaps]}")
check("temperature" not in fc.kwargs[0]["inferenceConfig"] and "topP" not in fc.kwargs[0]["inferenceConfig"], "no sampling params")
fc = FakeClient(fail_times=99)
bedrock._client = fc
try:
    bedrock.converse("s", [{"role": "user", "content": "hi"}]); check(False, "exhaust retries")
except bedrock.LLMError as e:
    check(len(fc.times) == 4, f"1 call + 3 retries then LLMError ({len(fc.times)} calls)")
fc = FakeClient(fail_times=99, code="AccessDeniedException")
bedrock._client = fc
try:
    bedrock.converse("s", [{"role": "user", "content": "hi"}]); check(False, "no retry on access denied")
except bedrock.LLMError:
    check(len(fc.times) == 1, "no retry on AccessDeniedException")
os.environ["BEDROCK_EFFORT"] = "low"
fc = FakeClient(fail_times=0, effort_reject=True)
bedrock._client = fc
out = bedrock.converse("s", [{"role": "user", "content": "hi"}])
check(out == '{"ok": true}' and len(fc.times) == 2 and "additionalModelRequestFields" not in fc.kwargs[1]
      and fc.kwargs[0]["additionalModelRequestFields"] == {"output_config": {"effort": "low"}}, "effort auto-disabled on ValidationException")
os.environ["BEDROCK_EFFORT"] = ""
try:
    bedrock._to_bedrock_messages([{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}])
    check(False, "prefill blocked")
except ValueError:
    check(True, "prefill (assistant last) blocked")

# ---- 8. real boto3 client construction (no network call) ----
bedrock._client = None
c = bedrock._get_client()
check(c.meta.region_name == "us-west-2" and c.meta.config.retries.get("total_max_attempts") == 1,
      f"boto3 client region/retries {c.meta.region_name} {c.meta.config.retries}")

print("\nFAILED:", failed)
sys.exit(1 if failed else 0)

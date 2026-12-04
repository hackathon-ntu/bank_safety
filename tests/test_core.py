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
# 關鍵字規則（MOCK 與 Bedrock 失敗時的備援）：正常通知不誤報、明確要求匯款不漏報
for text, expect_scam, expect_type in [
    ("老師提醒家長今天內繳交校外教學費用，報名連結 http://school.example/form", False, "非詐騙"),
    ("您的帳戶於12/03轉帳成功，如非本人操作請立即撥打客服", False, "非詐騙"),
    ("我是你兒子的同事，他出車禍了，醫院說要先匯三萬保證金到這個帳號", True, "假冒親友"),
    ("您的驗證碼為 123456，請勿提供給他人", False, "非詐騙"),
    ("薪資已存入您的帳戶", False, "非詐騙"),
    ("寶貝我好想你，我的包裹被海關扣住，幫我先付手續費好嗎", True, "假交友"),
    # 模擬詐騙方的開場白（原本就判為詐騙的不能退步）
    ("阿嬤您好～我是林老師的助理小雅🌹 老師這週免費帶飆股，上週學員平均獲利 30%，要不要一起賺？", True, "假投資"),
    ("阿嬤您好，我是銀行的專員，剛剛購物網站通知我們您的帳戶會被重複扣款，我來協助您解除。", True, "解除分期付款"),
]:
    r = judge.rule_based_judge(text)
    check(r["is_scam"] is expect_scam and r["scam_type"] == expect_type, f"rule judge {text[:16]}… -> {r['scam_type']} {r['risk']}")
# 英文關鍵字要整詞：online / deadline 不算 line，treatment 不算 atm
r = judge.rule_based_judge("Please check the online deadline for your treatment")
check(r["risk"] == 0 and "line" not in r["reason"] and "atm" not in r["reason"], f"english substrings not matched {r}")
r = judge.rule_based_judge("Go to the ATM now and add my LINE")
check("atm" in r["reason"] and "line" in r["reason"], f"english whole words still matched (case-insensitive) {r['reason']}")
check(judge.keyword_hit("line", "加我line：abc") and not judge.keyword_hit("line", "deadline")
      and judge.keyword_hit("usdt", "買usdt套利"), "keyword_hit whole word for ascii keywords")
check(grandma.extract_intel_by_rules(["online deadline treatment"])["tactics"] == [], "tactics ignore english substrings")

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
# LLM 填的帳號 / LINE ID 必須是原文裡完整的一段，只對到片段不算
txt2 = "LINE 加 @demo_invest01，匯到 822-99990000111111，或是 9999 0000 2222 22。客服專線 02-2345-6789，訂單編號 20261204123456"
for raw, expect in [
    ({"line_id": "demo", "account": "9999000011"}, {"line_id": None, "account": None}),
    ({"line_id": "invest01", "account": "0000111111"}, {"line_id": None, "account": None}),
    ({"line_id": "@demo_invest01", "account": "99990000111111"}, {"line_id": "@demo_invest01", "account": "99990000111111"}),
    ({"line_id": "demo_invest01", "account": "822-99990000111111"}, {"line_id": "demo_invest01", "account": None}),  # 超過 16 碼
    ({"account": "9999-0000-2222-22"}, {"account": "99990000222222"}),
    ({"account": "0223456789"}, {"account": None}),       # 電話
    ({"account": "20261204123456"}, {"account": None}),   # 訂單編號
    ({"line_id": "Pay"}, {"line_id": None}),
]:
    v = grandma.validate_intel(raw, txt2)
    check(all(v[k] == e for k, e in expect.items()), f"validate whole token {raw} -> { {k: v[k] for k in expect} }")
check(grandma.validate_intel({"line_id": "demo_wang88"}, "加我 LINE：demo_wang88。")["line_id"] == "demo_wang88",
      "line id followed by sentence punctuation still valid")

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
    # 電話、訂單編號、金額不是帳號
    (["客服專線 02-2345-6789"], {"account": None, "bank_code": None}),
    (["我是地檢署，有問題請回撥 02-2345-6789"], {"account": None}),
    (["免付費電話 0800-123-456 或 +886-2-2345-6789"], {"account": None}),
    (["電話0223456789"], {"account": None}),
    (["訂單編號 20261204123456"], {"account": None}),
    (["案件編號：1234567890123"], {"account": None}),
    (["匯款金額 1500000000 元"], {"account": None}),
    (["NT$1500000000"], {"account": None}),
    # …但同一則訊息裡真的帳號照樣要抽到
    (["有問題撥客服 02-2345-6789，款項匯到 700-99990000333333"], {"bank_code": "700", "account": "99990000333333"}),
    (["訂單有問題，請匯到帳號 99990000111111"], {"account": "99990000111111"}),
    (["先儲值 $50000 到 99990000111111"], {"account": "99990000111111"}),
    (["監管帳戶編號 99990000111111"], {"account": "99990000111111"}),
    (["99990000111111"], {"account": "99990000111111"}),
    (["請匯 9999 0000 1111 11 萬一抄錯要講"], {"account": "99990000111111"}),
    # 模擬詐騙方（simulator）給帳號的各種講法
    (["匯到 822-99990000111111，今天內一定要完成喔！"], {"bank_code": "822", "account": "99990000111111"}),
    (["帳號是 99990000111111，中國信託，代碼 822，阿嬤抄好。"], {"bank_code": "822", "account": "99990000111111"}),
    (["不對啦！是 822-99990000111111，阿嬤妳看清楚一點。"], {"bank_code": "822", "account": "99990000111111"}),
    (["差一個數字啦，是 99990000111111，妳再對一次。"], {"account": "99990000111111"}),
    (["是中華郵政，銀行代碼 700。"], {"bank_code": "700"}),
    (["戶名寫 王小明，不要寫錯喔。"], {"account_name": "王小明"}),
    (["LINE 加 @demo_safe03，我在那邊一步一步教妳。"], {"line_id": "@demo_safe03"}),
    # 括號裡的 3 碼數字要有銀行語境才算代碼
    (["請在(100)分鐘內完成"], {"bank_code": None}),
    (["驗證代碼 123"], {"bank_code": None}),
    (["中國信託(822) 帳號 99990000111111"], {"bank_code": "822", "account": "99990000111111"}),
    (["(822)99990000111111"], {"bank_code": "822", "account": "99990000111111"}),
    (["台新銀行（812）戶名陳大文"], {"bank_code": "812", "account_name": "陳大文"}),
    # LINE ID 要有明確語境；產品名稱、「信賴」不算
    (["用LINE Pay付款"], {"line_id": None}),
    (["請加入LINE Pay"], {"line_id": None}),
    (["我信賴 abc123"], {"line_id": None}),
    (["line abc123"], {"line_id": None}),
    (["今天內加老師 LINE：@demo_stock888 就能領明牌"], {"line_id": "@demo_stock888"}),
    (["LINE搜尋 qq777."], {"line_id": "qq777"}),
    (["我的賴是 wang_88"], {"line_id": "wang_88"}),
    # 英文戶名可以有空白
    (["戶名：Wang Xiao Ming"], {"account_name": "Wang Xiao Ming"}),
    (["戶名 Wang Xiao Ming，帳號 99990000111111"], {"account_name": "Wang Xiao Ming", "account": "99990000111111"}),
]
for msgs, expect in cases:
    got = grandma.extract_intel_by_rules(msgs)
    ok = all(got[k] == v for k, v in expect.items())
    check(ok, f"rules {msgs} -> { {k: got[k] for k in expect} }")

for msg, expect in [("請匯到822-16416556", "16416556"), ("帳號 1234567", "1234567"),
                    ("匯 300000 元", None), ("電話 0912345678", None), ("請匯到822-1161651654", None),
                    ("帳號有問題請撥打客服專線 02-2345-678", None)]:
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
# 帳號、銀行、戶名都有了，下一個缺的是 LINE ID → 問 LINE；對方沒給過網址，不能講到網址
check(r_ask["reply"] == grandma._MOCK_ASK["line_id"][0] and "網址" not in r_ask["reply"],
      f"asks for the next missing field (LINE ID), nothing about a URL never sent: {r_ask['reply']}")
# 走完整流程：詐騙方只給回撥電話時，情資裡不能出現帳號
r_phone = grandma.grandma_reply([{"role": "scammer", "content": "我是地檢署，有問題請回撥 02-2345-6789"}])
check(r_phone["intel"]["account"] is None and "抄下來了" not in r_phone["reply"], f"phone number is not an account: {r_phone}")

# ---- 3c. MOCK 阿嬤的第一句要回應開場白，不是一開口就問帳號 ----
POLICE_LINES = grandma._MOCK_OPENING[0][1]
check(r_phone["reply"] in POLICE_LINES and "帳號" not in r_phone["reply"], f"opening from 地檢署 -> reacts to it first: {r_phone['reply']}")
for opening, group in [("這裡是地檢署，妳的健保卡遭人冒用開立人頭帳戶，涉及洗錢案件，請配合調查。", 0),
                       ("您好，這裡是購物網站客服。因為系統設定錯誤，您的訂單被設成 12 期分期付款，每月會重複扣款。", 1),
                       ("您好，這裡是網拍平台客服。買家反映無法下單，您的賣場尚未完成金流認證，需要協助您處理。", 2),
                       ("您好，我是投資顧問阿傑，最近 USDT 套利保證穩賺，一天 3% 報酬，名額有限喔！", 3)]:
    first = grandma.grandma_reply([{"role": "scammer", "content": opening}])
    check(first["reply"] in grandma._MOCK_OPENING[group][1] and first["source"] == "mock",
          f"opening reply picked by keyword group {group}: {first['reply']}")
first = grandma.grandma_reply([{"role": "scammer", "content": "你好，這裡是客服中心"}])
check(first["reply"] in grandma._MOCK_OPENING_DEFAULT, f"no keyword -> generic opening reply: {first['reply']}")
all_opening = [l for _, ls in grandma._MOCK_OPENING for l in ls] + grandma._MOCK_OPENING_DEFAULT
asks = [l for ls in grandma._MOCK_ASK.values() for l in ls]
check(len(set(all_opening)) == len(all_opening) and not set(all_opening) & set(asks + grandma._MOCK_STALL),
      "opening replies are distinct from the ask/stall lines")
# 第二句才進入套情資流程：問帳號
h2 = [{"role": "scammer", "content": "這裡是地檢署，請配合調查。"}, {"role": "grandma", "content": first["reply"]},
      {"role": "scammer", "content": "這是偵查不公開，不能告訴任何人。"}]
second = grandma.grandma_reply(h2)
check(second["reply"] in grandma._MOCK_ASK["account"], f"second reply starts asking for the account: {second['reply']}")
# 開場白就帶了帳號：照舊先回應帳號（上面 3b 的 r_ok），不會被開場台詞蓋掉
check(r_ok["reply"] not in all_opening, "opening that already contains an account is still answered with the read-back")

# ---- 3d. MOCK：對話最後一則是阿嬤（對方還沒回話）時，不重複回應上一則詐騙訊息 ----
h3 = [{"role": "scammer", "content": "請匯到822-1161651654，戶名王曉明"}, {"role": "grandma", "content": r_ok["reply"]}]
n1 = grandma.grandma_reply(h3)
check(n1["reply"] == grandma._MOCK_NUDGE[1] and n1["reply"] != r_ok["reply"] and "抄下來了" not in n1["reply"],
      f"history ends with grandma -> nudge instead of repeating the read-back: {n1['reply']}")
check(n1["intel"]["account"] == "1161651654" and n1["source"] == "mock", "nudge keeps the accumulated intel")
n2 = grandma.grandma_reply(h3 + [{"role": "grandma", "content": n1["reply"]}])
check(n2["reply"] == grandma._MOCK_NUDGE[0] and n2["reply"] != n1["reply"], f"two nudges in a row are different lines: {n2['reply']}")

# ---- 4. grandma mock multi-turn ----
hist = [{"role": "scammer", "content": samples[0]["text"]}]
r = grandma.grandma_reply(hist)
print("  turn1:", r)
check(r["source"] == "mock" and "@demo_stock888" in r["reply"] and "找不到人" in r["reply"]
      and r["intel"]["line_id"] == "@demo_stock888", "grandma turn1 reacts to the LINE ID in the pasted message")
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
# 5 個關鍵欄位拿到 4 個（銀行代碼、帳號、戶名、LINE ID），對方沒給網址 → 剛好 4/5
check(merged["url"] is None and grandma.intel_completeness(merged) == 4 / 5, f"completeness {grandma.intel_completeness(merged)}")
check(grandma.intel_completeness({**merged, "url": "https://a.example"}) == 1.0 and grandma.intel_completeness({}) == 0.0
      and grandma.intel_completeness(None) == 0.0, "completeness bounds")

# ---- 4b. 詐騙類型：籠統的值不蓋掉已經判出的明確類型 ----
mi = grandma.merge_intel
check(mi({"scam_type": "假網拍"}, {"scam_type": "其他詐騙"})["scam_type"] == "假網拍", "merge: 其他詐騙 does not overwrite a specific type")
check(mi({"scam_type": "假網拍"}, {"scam_type": None})["scam_type"] == "假網拍", "merge: empty does not overwrite")
check(mi({"scam_type": "假網拍"}, {"scam_type": "不明類型"})["scam_type"] == "假網拍", "merge: free-text type does not overwrite a specific type")
check(mi({"scam_type": "其他詐騙"}, {"scam_type": "假網拍"})["scam_type"] == "假網拍", "merge: specific type replaces a vague one")
check(mi({"scam_type": None}, {"scam_type": "其他詐騙"})["scam_type"] == "其他詐騙", "merge: vague type kept when nothing better is known")
check(mi({"scam_type": "假網拍"}, {"scam_type": "假投資"})["scam_type"] == "假投資", "merge: between specific types the latest still wins (no voting)")
check(mi(None, None) == grandma.empty_intel() and mi({"account": "1"}, {"account": None})["account"] == "1", "merge: other fields unchanged")
cb = grandma._combine
check(cb({"scam_type": "假網拍"}, {"scam_type": "其他詐騙"})["scam_type"] == "假網拍", "combine: rule's specific type beats LLM's vague one")
check(cb({"scam_type": "假網拍"}, {"scam_type": "假投資"})["scam_type"] == "假投資", "combine: LLM's specific type still preferred")
check(cb({"scam_type": "假網拍"}, {"scam_type": None})["scam_type"] == "假網拍" and cb({}, {})["scam_type"] is None, "combine: falls back to rule / None")
check(cb({"account_name": "王小明"}, {"account_name": "王小明先生"})["account_name"] == "王小明先生", "combine: account_name still prefers LLM")

# ---- 4c. code_span：情資欄位放進 Markdown（表格）前的跳脫 ----
cs = grandma.code_span
check(cs("王小明") == "`王小明`" and cs("王小明", table=True) == "`王小明`", "code_span plain value")
check(cs("a`b") == "`a'b`", "code_span replaces backticks")
check(cs("王|小明", table=True) == "`王\\|小明`", f"code_span escapes | in table cells: {cs('王|小明', table=True)}")
check(cs("王|小明") == "`王|小明`", "code_span leaves | alone outside tables")
check(cs("王小明\n（人頭）\r\n帳戶", table=True) == "`王小明 （人頭） 帳戶`" and "\n" not in cs("a\n\nb"), "code_span flattens newlines")
check(cs(" a|b`c\n|d ", table=True) == "`a\\|b'c \\|d`", "code_span combined")
check(cs(None) == "`None`" and cs(822) == "`822`", "code_span accepts non-strings")
# LLM 填的戶名只要求出現在原文，所以真的可能帶「|」和換行
pipe_txt = "戶名 王|小明\n有限公司，帳號 99990000111111"
v = grandma.validate_intel({"account_name": "王|小明\n有限公司", "scam_type": "假|冒"}, pipe_txt)
check(v["account_name"] == "王|小明\n有限公司" and v["scam_type"] == "假|冒", f"validate_intel can return | and newline {v}")
row = f"| 戶名 | {cs(v['account_name'], table=True)} |"
import re as _re
check("\n" not in row and len(_re.findall(r"(?<!\\)\|", row)) == 3, f"table row stays one row with 2 cells: {row}")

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

# ---- 5b. store：空對話不存檔、不計入 ----
store.reset()
e1, e2, e3 = store.new_conversation(), store.new_conversation(first_message="   "), store.new_conversation()
store.save_conversation(e1)  # 還是沒有訊息 → 略過
on_disk = json.load(open(os.environ["INTEL_PATH"], encoding="utf-8"))
check(store.list_conversations() == [] and on_disk["conversations"] == {}, "empty conversations are not persisted")
check(store.get_conversation(e1["id"]) is None, "empty conversation not retrievable")
e1["messages"].append({"role": "scammer", "content": "你好", "ts": "2026-01-01T00:00:00"})
store.save_conversation(e1)
check([c["id"] for c in store.list_conversations()] == [e1["id"]], "persisted once it has a first message")
full = store.new_conversation("首頁帶進來的詐騙訊息")
check(len(store.list_conversations()) == 2 and store.get_conversation(full["id"]) is not None,
      "conversation created with first_message is persisted immediately")
# 舊版檔案裡已經存在的空對話：讀取時略過，下次寫檔時自然消失
legacy = json.load(open(os.environ["INTEL_PATH"], encoding="utf-8"))
legacy["conversations"]["conv-old-empty"] = {"id": "conv-old-empty", "created_at": "2026-01-01T00:00:00",
                                             "updated_at": "2026-01-01T00:00:00", "status": store.CONV_ACTIVE,
                                             "origin": store.ORIGIN_MANUAL, "judge": None, "messages": [],
                                             "intel": grandma.empty_intel()}
json.dump(legacy, open(os.environ["INTEL_PATH"], "w", encoding="utf-8"), ensure_ascii=False)
check(len(store.list_conversations()) == 2 and "conv-old-empty" not in store.load()["conversations"]
      and store.get_conversation("conv-old-empty") is None, "legacy empty conversation ignored on read")
store.save_conversation(full)
on_disk = json.load(open(os.environ["INTEL_PATH"], encoding="utf-8"))
check("conv-old-empty" not in on_disk["conversations"] and len(on_disk["conversations"]) == 2,
      "legacy empty conversation pruned on next write")

# ---- 5c. store：已排除的帳戶被另一場對話再次回報 → 回到待審核 ----
store.reset()
ACC = "99990000777777"
ra = store.new_conversation("匯到 822-99990000777777")
ra["intel"] = {"account": ACC, "bank_code": "822"}
store.save_conversation(ra)
check("reopened_at" not in store.list_accounts()[0], "fresh account has no reopen marker")
store.set_account_status(ACC, store.STATUS_DISMISSED)
dismissed_at = store.list_accounts()[0]["status_updated_at"]
store.save_conversation(ra)  # 同一場對話重複存檔：不觸發
a = store.list_accounts()[0]
check(a["status"] == store.STATUS_DISMISSED and a["count"] == 1 and "reopened_at" not in a,
      "same conversation re-saving does not reopen a dismissed account")
rb = store.new_conversation("又是這個帳號 822-99990000777777")
rb["intel"] = {"account": ACC, "bank_code": "822"}
store.save_conversation(rb)
a = store.list_accounts()[0]
check(a["status"] == store.STATUS_PENDING and a["count"] == 2, f"dismissed account reopened by another conversation {a['status']}")
check(a.get("reopened_at") and a.get("reopened_by") == rb["id"] and a.get("dismissed_at") == dismissed_at
      and a["status_updated_at"] == a["reopened_at"], f"reopen record kept {a}")
store.save_conversation(rb)
check(store.list_accounts()[0]["reopened_by"] == rb["id"] and store.list_accounts()[0]["count"] == 2, "re-saving keeps reopen record")
# 已列入第二類監控的不降級
store.set_account_status(ACC, store.STATUS_MONITORED)
rc = store.new_conversation("第三次 822-99990000777777")
rc["intel"] = {"account": ACC}
store.save_conversation(rc)
a = store.list_accounts()[0]
check(a["status"] == store.STATUS_MONITORED and a["count"] == 3 and a["reopened_by"] == rb["id"],
      f"monitored account is not downgraded by a new report {a['status']}")
# 待審核的帳戶被再次回報：狀態不變、不會多出重新開啟紀錄
store.reset()
rd = store.new_conversation("x"); rd["intel"] = {"account": ACC}; store.save_conversation(rd)
re_ = store.new_conversation("y"); re_["intel"] = {"account": ACC}; store.save_conversation(re_)
a = store.list_accounts()[0]
check(a["status"] == store.STATUS_PENDING and a["count"] == 2 and "reopened_at" not in a, "pending account: no reopen marker")

# ---- 5d. store：多個行程同時寫同一個檔，不能遺失更新 ----
import subprocess
store.reset()
N_PROC, N_EACH = 4, 12
worker = (
    "import sys; sys.path.insert(0, sys.argv[1]); w = int(sys.argv[2]); n = int(sys.argv[3])\n"
    "from core import store\n"
    "for i in range(n):\n"
    "    c = store.new_conversation(f'worker {w} msg {i}')\n"
    "    c['intel'] = {'account': f'9999{w:02d}{i:04d}0000', 'line_id': '@demo_shared'}\n"
    "    store.save_conversation(c)\n"
)
env = {**os.environ, "MOCK_LLM": "1", "PYTHONDONTWRITEBYTECODE": "1"}
procs = [subprocess.Popen([sys.executable, "-c", worker, ROOT, str(w), str(N_EACH)], env=env) for w in range(N_PROC)]
codes = [p.wait(timeout=120) for p in procs]
check(codes == [0] * N_PROC, f"concurrent writer processes exit cleanly {codes}")
total = N_PROC * N_EACH
n_conv, n_acc = len(store.list_conversations()), len(store.list_accounts())
check(n_conv == total and n_acc == total, f"no lost updates across {N_PROC} processes: {n_conv} convs / {n_acc} accounts (expect {total})")
shared_line = store.list_line_ids()[0]
check(shared_line["count"] == total and len(shared_line["conversation_ids"]) == total,
      f"shared LINE ID counted once per conversation under contention ({shared_line['count']})")
check(os.path.exists(str(store.lock_path())) and store.lock_path().name == "intel.json.lock", "lock file sits next to intel.json")
leftovers = [f for f in os.listdir(tmpdir) if ".tmp" in f]
check(not leftovers, f"no tmp files left after concurrent writes {leftovers}")
# 同一個行程內巢狀拿鎖不會卡住自己
with store._write_lock():
    store.set_account_status(store.list_accounts()[0]["account"], store.STATUS_MONITORED)
check(sum(a["status"] == store.STATUS_MONITORED for a in store.list_accounts()) == 1, "nested lock is re-entrant")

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

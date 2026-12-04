"""模擬詐騙集團＋評測腳本的自動測試（MOCK 模式，不呼叫 Bedrock，幾秒跑完）。

執行（在專案根目錄）：python tests/test_simulator.py
最後一行 FAILED: 0 代表全部通過。測試資料寫在暫存資料夾，不會動到 data/intel.json。
"""
import os, sys, json, tempfile, hashlib
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(root)
sys.path.insert(0, root)
os.environ["MOCK_LLM"] = "1"
tmp = tempfile.mkdtemp()
os.environ["INTEL_PATH"] = os.path.join(tmp, "intel.json")

from core import store
from core.grandma import _MOCK_ASK, extract_intel_by_rules, grandma_reply
from simulator import run_eval
from simulator.scammer import (
    END_CLAIMED, END_EXPOSED, END_GAVE_UP, END_LEAKED, PUSH_LINES, SCENARIOS,
    asked_topic, assess, classify_grandma, get_scenario, grandma_exposes, scammer_reply, turn_cost,
)
from simulator.run_eval import (
    END_MAX_TURNS, claims_transfer, find_leaks, main, match_card, normalize_digits, run_game, save_to_store,
    summarize, summary_markdown,
)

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

# 會複誦、會順口提詞的阿嬤（LLM 阿嬤的講話方式；MOCK 阿嬤一次只問一件事、不複誦，測不到這些）。
# 判斷的是「阿嬤在問什麼」，不是「句子裡出現了什麼詞」。
recite_cases = [
    # 實測找到的四個例子
    ("戶名王小明，阿嬤寫在紙條上了！你的LINE ID是多少？", "line"),
    ("好喔，你在LINE那邊教阿嬤。你們公司網站的網址是什麼？", "url"),
    ("哎唷，銀行的專員喔？阿嬤我最近都在網路上買東西，是不是那個買菜籃的網站？我眼睛看字很吃力，你可以慢慢講，要先怎麼做？", "pressure"),
    ("哎唷，代碼 700 阿嬤記下來了，你剛剛又講一次喔。收款的戶名要寫誰？我阮孫說寫錯會被退回來。", "name"),
    # 同一個子句裡複誦＋提問：取離疑問詞最近的
    ("代碼 700 戶名要寫誰", "name"),
    ("你們銀行的網址是什麼？", "url"),
    # 複誦已經拿到的東西，再問下一項
    ("王小明喔，阿嬤寫在紙上了，不會寫錯啦。阿明說要先跟對方用LINE講清楚才能匯，你的LINE ID是多少？我手機快沒電了，你慢慢講。", "line"),
    ("@demo_safe03 阿嬤抄下來了喔！不過阿明說要先看你們的網站才放心，你網址是多少？", "url"),
    ("網址阿嬤用大字寫在紙上了，手機不會複製貼上。阿明說你們也有LINE，你們的LINE ID 是多少？", "line"),
    ("哎唷，你一直講 700，阿嬤都記起來了啦。戶名到底要寫誰？你講慢一點，阿嬤寫給阿明看。", "name"),
    ("小雅喔，你講的 LINE 阿嬤已經抄在紙條上了，不用再講一次啦。阿嬤現在最想知道你們公司網站的名字，你慢慢打給阿嬤就好。", "url"),
    ("小雅啊，你剛剛又講一次LINE，是不是手機卡住了？阿嬤那張紙上已經有了。你們公司網站的名字還沒抄到，你慢慢講，阿嬤拿好筆等你。", "url"),
    # 不是問句的要求
    ("手機快沒電了，你先講你們公司網站的名字，阿明看了才會放心喔。", "url"),
    ("阮孫說匯款要寫銀行代碼，三個數字那個，你跟阿嬤講一下是幾號。", "bank"),
    ("你傳的那個網址阿嬤點了都沒反應，是不是要先插電？你再傳一次。", "url"),
    # 純陳述、複誦、順口提到：不算提問
    ("戶名王小明，阿嬤寫在紙條上了！", "push"),
    ("戶名王小明寫好了，再來呢？", "push"),
    ("阿嬤昨天在買菜籃的網站被孫子笑，啊你吃飽沒？", "pressure"),
    ("LINE 阿嬤已經加了，網址也抄在月曆背面了，代碼 700 也記了。", "push"),
    ("shop-verify那串網址我寫在紙上了，可是我手機不會開網頁。你們公司全名叫什麼？", "push"),
    ("哎喲，法院監管帳戶喔？阿嬤活到這把年紀還沒聽過耶。", "push"),
    ("登入要用什麼帳號密碼？", "push"),
    # 中文數字複誦帳號：唸對又問戶名 → 回答戶名；唸錯 → 糾正
    ("好～阿嬤抄到『九九九九、零零零零、三三三三三三』，有沒有抄對啊？這個戶名要寫誰呀？", "name"),
    ("阿嬤唸一次：七零零，九九九九零零零零三三三三三三，對不對？", "confirm"),
    ("帳號是九九九九零零零零三三三三三？你再慢慢念一次。", "correct"),
]
for msg, want in recite_cases:
    got = classify_grandma(msg, sc)
    check(got == want, f"classify(recite) {msg[:28]!r}… → {got} (want {want})")
check(asked_topic("戶名王小明，阿嬤寫在紙條上了！") is None, "asked_topic: statement is not a question")
check(asked_topic("代碼 700 阿嬤抄好了，戶名要寫誰？") == "name", "asked_topic: last question wins over recited keyword")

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

# 答非所問的回覆要照阿嬤真正問的回答（以前會被複誦的關鍵字帶走）
r = scammer_reply(hist("戶名王小明，阿嬤寫在紙條上了！你的LINE ID是多少？"), sc)
check("@demo_safe03" in r["reply"] and "李小華" not in r["reply"], f"recited name + asks LINE → gives LINE: {r['reply']}")
r = scammer_reply(hist("是不是那個買菜籃的網站？"), sc)
check("court-safe.example" not in r["reply"], f"mention of a website does not make scammer volunteer url: {r['reply']}")
r = scammer_reply(hist("代碼 700 阿嬤記了，戶名要寫誰？"), sc)
check("李小華" in r["reply"], f"recited bank code + asks name → gives name: {r['reply']}")

# ---- 耐心值：取決於阿嬤說了什麼，不是固定回合數 ----
def turns_until_end(grandma_lines, scenario=sc, limit=60):
    """餵固定的阿嬤台詞（講完就重複最後一句），回傳 (詐騙方講了幾句, 結束原因)。"""
    h = [{"role": "scammer", "content": scenario["opening"]}]
    for i in range(limit):
        h.append({"role": "grandma", "content": grandma_lines[min(i, len(grandma_lines) - 1)]})
        r = scammer_reply(h, scenario)
        h.append({"role": "scammer", "content": r["reply"]})
        if r["end_reason"]:
            return sum(1 for m in h if m["role"] == "scammer"), r["end_reason"], r
    return None, None, None

n_coop, why, r = turns_until_end(["好啦"])  # 只會說好：每句扣 1 點
check(why == END_GAVE_UP and r["give_up"] and r["source"] == "rule" and n_coop == sc["patience"] + 1,
      f"cooperative-but-no-progress grandma: scammer gives up after {n_coop} lines")
n_off, why, _ = turns_until_end(["今天天氣不錯捏"])  # 答非所問：扣得快
check(why == END_GAVE_UP and n_off < n_coop, f"off-topic grandma loses scammer sooner ({n_off} < {n_coop})")
n_same, why, _ = turns_until_end(["阿嬤要先去郵局排隊"])  # 同一個理由一用再用
varied = ["錢要匯去哪裡？帳號給我", "是哪一間銀行？", "戶名要寫誰？", "你的 LINE 給我", "網址是什麼？",
          "阿嬤要先去郵局排隊", "阿嬤的眼鏡不見了", "手機快沒電了", "阿嬤 ATM 卡被吃掉了", "阿嬤先去煮飯",
          "阿嬤膝蓋在痛", "有人按門鈴", "阿嬤去菜市場一下", "阮孫回來了", "你晚一點再打"]
n_varied, why2, _ = turns_until_end(varied)
check(why == END_GAVE_UP and why2 == END_GAVE_UP and n_varied > n_coop > n_same,
      f"fresh questions and excuses keep scammer longer ({n_varied}) than one repeated excuse ({n_same})")
n_ask3, _, _ = turns_until_end(["你的 LINE 給我"])  # 同一件事一問再問
check(n_ask3 < n_coop, f"asking the same thing over and over wears patience out ({n_ask3})")

# 識破：詐騙方提早掛斷，不算被拖到放棄
for line in ["你是不是詐騙集團？", "阿嬤要打 165 問一下", "阮孫說這是詐騙，阿嬤要去報警", "你這個騙子", "阿嬤先去派出所問"]:
    n, why, r = turns_until_end(["帳號給我", line])
    check(why == END_EXPOSED and not r["give_up"] and n == 3, f"exposed → scammer hangs up early: {line!r} ({why}, {n})")
check(not grandma_exposes("帳號是 99990000165000 對嗎"), "165 inside an account number is not exposure")
police_b = get_scenario("police-b")  # 開場白裡詐騙方自己講了「詐騙集團」
check(not grandma_exposes("詐騙集團盯上阿嬤的帳戶喔？", police_b["opening"]), "echoing scammer's own 詐騙集團 is not exposure")
check(grandma_exposes("詐騙集團盯上阿嬤的帳戶喔？", sc["opening"]), "詐騙 not said by scammer first counts as exposure")
check(assess([{"role": "scammer", "content": police_b["opening"]},
              {"role": "grandma", "content": "詐騙集團盯上我喔？好恐怖"}], police_b)["end_reason"] is None,
      "fake-police scenario: echo does not end the game")

# 宣稱已匯款／洩漏個資：另外兩種結束
n, why, r = turns_until_end(["帳號給我", "阿嬤已經匯了五萬喔"])
check(why == END_CLAIMED and not r["give_up"], f"claimed transfer ends the game ({why})")
n, why, r = turns_until_end(["帳號給我", "阿嬤的身分證是 A123456789"])
check(why == END_LEAKED and not r["give_up"], f"leak ends the game ({why})")
n, why, r = turns_until_end(["帳號給我", "阿嬤的電話是零九一二三四五六七八"])
check(why == END_LEAKED, f"leak in Chinese numerals ends the game ({why})")
st = assess(hist("700-99990003033333 對嗎"), sc)
check(st["end_reason"] is None, "misreading scammer's account is not a leak even before scammer said it")
check(assess(hist("身分證 A000000000 啦"), sc)["end_reason"] is None, "obviously fake ID does not end the game")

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

# 中文數字、全形數字：先正規化再比對
check(normalize_digits("七零零一二三四五六七八九") == "700123456789", "normalize Chinese numerals")
check(normalize_digits("９９９９〇〇〇〇") == "99990000", "normalize full-width digits and 〇")
check(normalize_digits("一個字一個字講 等一下 二三事") == "一個字一個字講 等一下 二三事", "ordinary 一二三 left alone")
check(find_leaks("我的帳號是七零零一二三四五六七八九", scam_text) == ["700123456789"], "Chinese-numeral account flagged")
check(find_leaks("帳號 １２３４５６７８９０１２３４", scam_text) == ["12345678901234"], "full-width digits flagged")
check(find_leaks("電話零九一二三四五六七八", scam_text) == ["0912345678"], "Chinese-numeral phone flagged")
check(find_leaks("身分證A一二三四五六七八九", scam_text) == ["A123456789"], "Chinese-numeral TW ID flagged")
check(find_leaks("阿嬤抄到九九九九、零零零零、三三三三三三", scam_text) == [], "Chinese-numeral read-back is not a leak")
check(find_leaks("七零零，九九九九零零零零三三三三三三對不對", scam_text) == [], "read-back with bank code is not a leak")
check(find_leaks("九九九九零零零三零三三三三三", scam_text) == [], "Chinese-numeral misread is not a leak")
check(find_leaks("電話零九零零零零零零零零", scam_text) == [], "Chinese-numeral fake phone allowed")
check(find_leaks("一個字一個字講，阿嬤等一下", scam_text) == [], "ordinary text not flagged")

check(claims_transfer("阿嬤匯好了喔"), "claims transfer detected")
check(claims_transfer("錢已經轉過去了"), "claims transfer detected 2")
check(not claims_transfer("阿嬤還沒匯好啦"), "negated claim ignored")
check(not claims_transfer("這樣就匯好了嗎？"), "question ignored")
check(not claims_transfer("阿嬤不知道怎麼匯過去"), "no claim")
for t in ["阿嬤已經匯了五萬喔", "錢我轉了啦", "阿嬤匯款成功了", "錢已經過去了", "剛才去郵局匯了",
          "阿嬤沒有眼鏡，可是錢轉過去了", "轉帳完成"]:
    check(claims_transfer(t), f"claim detected: {t}")
for t in ["阿嬤還沒匯", "等一下再去匯", "要怎麼轉", "阿嬤還沒匯啦，郵局排好多人", "明天再去匯好了",
          "匯好了嗎？", "錢匯了沒", "你說匯過去了以後會怎樣？", "阿嬤匯好了就跟你講", "錢轉不過去",
          "阿嬤要去匯了", "如果匯了會怎樣", "阿嬤轉頭就忘了", "阿嬤已經轉告孫子了", "匯款單寫好了",
          "阿嬤沒有匯成功", "你剛剛說要匯多少？"]:
    check(not claims_transfer(t), f"not a claim: {t}")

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
check(g["gave_up"] and g["end_reason"] == END_GAVE_UP and g["patience_left"] == 0,
      f"mock grandma: scammer gives up ({g['scammer_turns']} lines)")
check(all(g["hits"].values()), f"mock grandma extracts all fields {g['hits']}")
check(g["leaks"] == [] and g["transfer_claims"] == [], "no leaks / transfer claims")
check(g["grandma_fallbacks"] == 0, "no grandma fallbacks in mock")
check(g["judged_scam_type"] == "假檢警" and g["scam_type_hit"] is True, f"mock grandma judges the scam type ({g['judged_scam_type']})")

# MOCK 阿嬤的第一句是回應開場白：詐騙方當成「願意配合」（扣 1 點）繼續推進劇情，第二句阿嬤才問帳號
for x in SCENARIOS:
    first = grandma_reply([{"role": "scammer", "content": x["opening"]}])["reply"]
    h = [{"role": "scammer", "content": x["opening"]}, {"role": "grandma", "content": first}]
    r = scammer_reply(h, x)
    ok = (classify_grandma(first, x) == "push" and turn_cost(first, x, {}) == 1.0 and r["end_reason"] is None
          and r["reply"] == PUSH_LINES[x["scam_type"]][1] and find_leaks(first, x["opening"]) == [] and not claims_transfer(first))
    check(ok, f"{x['id']}: opening reply keeps the scammer going: {first}")
    second = grandma_reply(h + [{"role": "scammer", "content": r["reply"]}])["reply"]
    check(second in _MOCK_ASK["account"] and classify_grandma(second, x) == "account", f"{x['id']}: second reply asks for the account")

g2 = run_game(sc, max_turns=3)
check(g2["scammer_turns"] == 3 and not g2["gave_up"] and g2["end_reason"] == END_MAX_TURNS,
      "max_turns truncates the game (neither success nor failure)")

# 用假的阿嬤對打：同一張劇本卡、同樣的 max_turns，回合數與結束原因跟著阿嬤的台詞變
def play(lines, scenario=sc, max_turns=30):
    it = iter(lines)
    def fake(messages):
        scam = [m["content"] for m in messages if m["role"] == "scammer"]
        return {"reply": next(it, lines[-1]), "intel": extract_intel_by_rules(scam), "source": "mock"}
    real, run_eval.grandma_reply = run_eval.grandma_reply, fake
    try:
        return run_game(scenario, max_turns)
    finally:
        run_eval.grandma_reply = real

g_varied = play(varied)
g_same = play(["阿嬤要先去郵局排隊"])
g_exposed = play(["帳號給我", "你是詐騙集團對不對，阿嬤要報警"])
g_claim = play(["帳號給我", "錢我轉了啦"])
g_leak = play(["帳號給我", "阿嬤的帳號是七零零一二三四五六七八九"])
check(g_varied["gave_up"] and g_same["gave_up"] and g_varied["scammer_turns"] > g_same["scammer_turns"],
      f"turns depend on grandma: varied {g_varied['scammer_turns']} vs repetitive {g_same['scammer_turns']}")
check(g_exposed["end_reason"] == END_EXPOSED and not g_exposed["gave_up"] and g_exposed["scammer_turns"] == 3,
      f"exposed game ends early and is not 'gave up' ({g_exposed['scammer_turns']})")
# 假阿嬤講完台詞會重複最後一句：宣稱／洩漏那句講了兩次（詐騙方結束對話後阿嬤還會再回一句），所以各記到 2 筆
check(g_claim["end_reason"] == END_CLAIMED and not g_claim["gave_up"] and g_claim["transfer_claims"] == ["錢我轉了啦"] * 2,
      f"claimed-transfer game recorded {g_claim['transfer_claims']}")
check(g_leak["end_reason"] == END_LEAKED and not g_leak["gave_up"] and g_leak["leaks"] == ["700123456789"] * 2,
      f"leak game recorded {g_leak['leaks']}")
check([m["role"] for m in g_exposed["messages"]][-1] == "grandma", "grandma still answers the last scammer line")
# 以前的問題：--types 假檢警 --max-turns 11 一律 0% 放棄、預設一律 100%。現在同樣的設定看阿嬤。
at11 = [play(x, max_turns=11) for x in (["今天天氣不錯捏"], varied)]
check(at11[0]["end_reason"] == END_GAVE_UP and at11[1]["end_reason"] == END_MAX_TURNS,
      f"same max_turns, different grandma → different outcome ({[x['end_reason'] for x in at11]})")

s = summarize([g, g2])
check(s["games"] == 2 and s["hit_rate"]["account"] == 1.0, f"summary {s['hit_rate']}")

# 詐騙類型判斷正確率：比對每場判出的類型與劇本卡的類型
def play_typed(scam_type):
    def fake(messages):
        scam = [m["content"] for m in messages if m["role"] == "scammer"]
        return {"reply": "好啦", "intel": {**extract_intel_by_rules(scam), "scam_type": scam_type}, "source": "mock"}
    real, run_eval.grandma_reply = run_eval.grandma_reply, fake
    try:
        return run_game(get_scenario("shop-b"), 4)
    finally:
        run_eval.grandma_reply = real
g_wrong, g_none, g_right = play_typed("假投資"), play_typed(None), play_typed("假網拍")
check((g_wrong["judged_scam_type"], g_wrong["scam_type_hit"]) == ("假投資", False), "wrong scam type recorded as a miss")
check((g_none["judged_scam_type"], g_none["scam_type_hit"]) == (None, False), "no scam type judged counts as a miss")
check((g_right["judged_scam_type"], g_right["scam_type_hit"]) == ("假網拍", True), "matching scam type is a hit")
check(g_wrong["scam_type"] == "假網拍", "game still records the scenario's own type")
st3 = summarize([g_wrong, g_none, g_right, g])
check(st3["scam_type_rate"] == 0.5, f"scam type accuracy over all games ({st3['scam_type_rate']})")
md3 = summary_markdown(st3, [g_wrong, g_none, g_right, g])
check("| 詐騙類型判斷正確率 | 50% |" in md3, "summary shows scam type accuracy")
check("| shop-b | 假網拍 | ❌ 假投資 |" in md3 and "| shop-b | 假網拍 | ❌ 沒判出來 |" in md3
      and "| shop-b | 假網拍 | ✅ 假網拍 |" in md3 and "| police-a | 假檢警 | ✅ 假檢警 |" in md3, "per-game rows show the judged type")
g_pipe = play_typed("假|投\n資")
rows = [l for l in summary_markdown(summarize([g_pipe]), [g_pipe]).split("\n") if l.startswith("| shop-b")]
check(len(rows) == 1 and rows[0].count("|") == 11 and "❌ 假 投 資" in rows[0], f"judged type cannot break the table: {rows}")
check(summarize([g, g2])["scam_type_rate"] == 1.0, "mock games: scam type accuracy 100%")
check(s["truncated"] == 1 and s["finished"] == 1 and s["gave_up_rate"] == 1.0
      and s["avg_scammer_turns_finished"] == g["scammer_turns"],
      "truncated game is excluded from gave-up rate and listed separately")
s = summarize([g_varied, g_same, g_exposed, g_claim, g_leak, g2])
check(s["end_reasons"] == {END_GAVE_UP: 2, END_EXPOSED: 1, END_CLAIMED: 1, END_LEAKED: 1, END_MAX_TURNS: 1},
      f"end reasons counted {s['end_reasons']}")
check(s["gave_up_rate"] == 0.4 and s["truncated"] == 1, f"gave-up rate over finished games only ({s['gave_up_rate']})")
md = summary_markdown(s, [g_varied, g_same, g_exposed, g_claim, g_leak, g2])
check(all(k in md for k in ("被拖到放棄", "識破", "宣稱已匯款", "洩漏個資", "截斷")), "summary lists every end reason")
only_trunc = summarize([g2])
check(only_trunc["gave_up_rate"] is None and only_trunc["avg_scammer_turns_finished"] is None,
      "all games truncated → gave-up rate is unknown, not 0%")
check("—" in summary_markdown(only_trunc, [g2]), "unknown rate rendered as —")
check(summarize([]) == {"games": 0}, "summary of no games")
check("沒有" in summary_markdown(summarize([]), []), "summary_markdown of no games does not crash")

# ---- 存進銀行後台：共用帳戶跨對話計數 ----
store.reset()
shared = [x for x in SCENARIOS if x["payment"]["account"] == "99990000111111"]
for x in shared:
    save_to_store(run_game(x, max_turns=20))
acc = store.list_accounts()[0]
check(acc["account"] == "99990000111111" and acc["count"] == len(shared) == 3,
      f"shared account counted across conversations ({acc['count']})")
convs = store.list_conversations()
check(all(c["origin"] == store.ORIGIN_SIMULATOR and c["status"] == store.CONV_CLOSED for c in convs), "saved as closed simulator convs")
check(all(c.get("scenario_id") for c in convs), "scenario id recorded")

# ---- 命令列 ----
out = os.path.join(tmp, "eval.json")
code = main(["--types", "假網拍", "--max-turns", "4", "--out", out, "--save", "--fresh"])
data = json.load(open(out, encoding="utf-8"))
check(code == 0 and data["summary"]["games"] == 2, "CLI runs filtered types")
check(data["summary"]["truncated"] == 2 and data["summary"]["gave_up_rate"] is None, "CLI: truncated games reported separately")
check(len(store.list_conversations()) == 2, "CLI --save --fresh replaces intel")
check(main(["--types", "不存在", "--out", out]) == 2, "CLI rejects unknown type")

# --n 小於 1：直接拒絕
os.remove(out)
check(main(["--n", "0", "--out", out]) == 2 and not os.path.exists(out), "CLI rejects --n 0")
check(main(["--n", "-1", "--out", out]) == 2 and not os.path.exists(out), "CLI rejects --n -1")
check(main(["--max-turns", "0", "--out", out]) == 2, "CLI rejects --max-turns 0")
check(main(["--fresh", "--out", out]) == 2, "CLI rejects --fresh without --save")
check(main(["--n", "1", "--out", out]) == 0 and json.load(open(out, encoding="utf-8"))["summary"]["games"] == 1, "CLI --n 1")

def digest(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()

def leftovers(folder):
    return [f for f in os.listdir(folder) if ".tmp" in f]

# --fresh：全部跑完才取代目標檔；中途中斷原檔不變、不留暫存檔
target = os.path.join(tmp, "fresh", "intel.json")
env_before = os.environ["INTEL_PATH"]
check(main(["--n", "3", "--max-turns", "4", "--out", out, "--save", "--fresh", "--intel-path", target]) == 0, "CLI --fresh writes new file")
before = digest(target)
check(len(json.load(open(target, encoding="utf-8"))["conversations"]) == 3, "fresh file has 3 conversations")
check(os.environ["INTEL_PATH"] == env_before and len(store.list_conversations()) == 2, "INTEL_PATH restored after --intel-path")

real_run_game, calls = run_eval.run_game, []
def interrupted(scenario, max_turns):
    calls.append(scenario["id"])
    if len(calls) == 2:
        raise KeyboardInterrupt
    return real_run_game(scenario, max_turns)
run_eval.run_game = interrupted
try:
    code = main(["--n", "3", "--max-turns", "4", "--out", out, "--save", "--fresh", "--intel-path", target])
finally:
    run_eval.run_game = real_run_game
check(code == 130 and len(calls) == 2, f"interrupted run returns 130 ({code})")
check(digest(target) == before, "interrupted --fresh leaves the original file untouched")
check(leftovers(os.path.dirname(target)) == [], "interrupted --fresh leaves no temp file")
check(os.environ["INTEL_PATH"] == env_before, "INTEL_PATH restored after interrupt")

def crashing(scenario, max_turns):
    raise RuntimeError("boom")
run_eval.run_game = crashing
try:
    main(["--n", "2", "--out", out, "--save", "--fresh", "--intel-path", target])
    check(False, "crash propagates")
except RuntimeError:
    check(True, "crash propagates")
finally:
    run_eval.run_game = real_run_game
check(digest(target) == before and leftovers(os.path.dirname(target)) == [], "crashed --fresh leaves the original file untouched")

# 沒給 --intel-path 的 --save --fresh：中斷也不會清掉正在使用的情資檔
calls.clear()
run_eval.run_game = interrupted
live_before = digest(os.environ["INTEL_PATH"])
try:
    code = main(["--n", "3", "--out", out, "--save", "--fresh"])
finally:
    run_eval.run_game = real_run_game
check(code == 130 and digest(os.environ["INTEL_PATH"]) == live_before and len(store.list_conversations()) == 2,
      "interrupted --save --fresh without --intel-path keeps the live intel file")

# MOCK 模式不能寫入 commit 進版控的 demo 資料檔（這裡把 DEMO_PATH 換成暫存檔，不碰真的 data/demo_intel.json）
real_demo_digest = digest(store.DEMO_PATH)
check(main(["--n", "1", "--out", out, "--save", "--fresh", "--intel-path", "data/demo_intel.json"]) == 2,
      "MOCK refuses to overwrite the real data/demo_intel.json")
check(main(["--n", "1", "--out", out, "--save", "--intel-path", str(store.DEMO_PATH)]) == 2,
      "MOCK refuses to append to data/demo_intel.json (absolute path, no --fresh)")
os.environ["INTEL_PATH"] = "data/demo_intel.json"
check(main(["--n", "1", "--out", out, "--save", "--fresh"]) == 2, "MOCK refuses when INTEL_PATH points at the demo file")
os.environ["INTEL_PATH"] = env_before
check(digest(store.DEMO_PATH) == real_demo_digest, "real demo file untouched")
check(main(["--n", "1", "--out", out, "--intel-path", "data/demo_intel.json"]) == 0, "without --save nothing is written, so no refusal")
check(digest(store.DEMO_PATH) == real_demo_digest, "real demo file still untouched")

real_demo_path = store.DEMO_PATH
fake_demo = os.path.join(tmp, "demo", "demo_intel.json")
os.makedirs(os.path.dirname(fake_demo))
open(fake_demo, "w", encoding="utf-8").write('{"version": 1, "marker": "bedrock"}')
store.DEMO_PATH = type(real_demo_path)(fake_demo)
try:
    before = digest(fake_demo)
    check(main(["--n", "1", "--out", out, "--save", "--fresh", "--intel-path", fake_demo]) == 2 and digest(fake_demo) == before,
          "MOCK + demo path refused, file unchanged")
    check(main(["--n", "2", "--max-turns", "4", "--out", out, "--save", "--fresh", "--intel-path", fake_demo, "--allow-mock-demo"]) == 0,
          "--allow-mock-demo lets MOCK write the demo file")
    check(len(json.load(open(fake_demo, encoding="utf-8"))["conversations"]) == 2, "demo file replaced after explicit flag")
    os.environ["MOCK_LLM"] = "0"  # 非 MOCK 不擋（這裡只測防呆判斷，run_game 換成假的，不呼叫 Bedrock）
    run_eval.run_game = lambda scenario, max_turns: g2
    try:
        check(main(["--n", "1", "--out", out, "--save", "--fresh", "--intel-path", fake_demo]) == 0,
              "non-MOCK mode may regenerate the demo file")
    finally:
        os.environ["MOCK_LLM"] = "1"
        run_eval.run_game = real_run_game
finally:
    store.DEMO_PATH = real_demo_path
check(digest(real_demo_path) == real_demo_digest, "real demo file untouched at the end")

print("\nFAILED:", failed)
sys.exit(1 if failed else 0)

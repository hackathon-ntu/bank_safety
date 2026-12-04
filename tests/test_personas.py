"""臥底角色（core/personas.py）與臥底對話頁的自動測試（MOCK 模式，不呼叫 Bedrock）。

執行（在專案根目錄）：python tests/test_personas.py
檢查：預設角色（王阿嬤）的提示詞與台詞完全沒變、其他角色的提示詞與 MOCK 台詞、
詐騙方測試台詞資料、臥底對話頁（選角色、按測試台詞送出）、頁面沒有 emoji。
最後一行 FAILED: 0 代表全部通過。測試資料寫在暫存資料夾，不會動到 data/intel.json。
"""
import os, sys, json, re, tempfile
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)
os.environ["MOCK_LLM"] = "1"
os.environ["INTEL_PATH"] = os.path.join(tempfile.mkdtemp(), "intel.json")
os.environ["ADMIN_PASSWORD"] = ""

from core import grandma, store
from core.personas import DEFAULT_PERSONA, PERSONAS, get_persona
from ui import line_ui

failed = 0
def check(cond, msg):
    global failed
    print(("PASS " if cond else "FAIL ") + msg)
    failed += 0 if cond else 1

EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF\U0001F1E6-\U0001F1FF☀-➿⬀-⯿⌀-⏿️]")
SHARED_HEADS = ["【拖延與套話策略】", "【絕對不能做的事】", "【情資欄位規則】", "【輸出格式】"]
# 共用段落裡和角色無關的句子，每個角色都要一字不差
SHARED_SENTENCES = [
    "- 拖延只用在兩種時候：對方要你真的付錢、轉帳、操作 ATM；或對方要你的身分證、帳號密碼、驗證碼等個資。",
    "- 情資第一：你是「很想配合、但什麼都不太會」的新手。",
    "- 不說自己是 AI，不提到銀行或警察在監控，不罵對方也不揭穿對方。",
    "- bank_code：3 碼銀行代碼（例如 822）；對方只講銀行名稱時，填你確定的代碼，不確定就填 null",
    "每一回合只輸出一個 JSON 物件，不要有任何其他文字，也不要加 ```：",
    '"intel": {"bank_code": null, "account": null, "account_name": null, "line_id": null, "url": null, "scam_type": null, "tactics": []}}',
    "- 像真的在打 LINE：每次 1～2 句，大多 15～60 字，最多 80 字；",
]

# ---- 1. 預設角色：提示詞完全沒變 ----
check(grandma.build_system_prompt(None) is grandma.SYSTEM_PROMPT, "None -> original SYSTEM_PROMPT")
check(grandma.build_system_prompt("grandma") is grandma.SYSTEM_PROMPT, "grandma -> original SYSTEM_PROMPT")
check(grandma.build_system_prompt("no_such_persona") is grandma.SYSTEM_PROMPT, "unknown id -> default")
check(grandma.SYSTEM_PROMPT.startswith("你是「王阿嬤」，台灣 70 多歲的阿嬤") and "阮孫" in grandma.SYSTEM_PROMPT,
      "SYSTEM_PROMPT still the grandma prompt")
lines = grandma.persona_lines(None)
check(lines["opening"] is grandma.OPENING_REPLY and lines["fallback"] is grandma.FALLBACK_REPLIES
      and lines["ask"] is grandma._MOCK_ASK and lines["stall"] is grandma._MOCK_STALL, "default lines are the old constants")
check(get_persona(DEFAULT_PERSONA)["opening"] == grandma.OPENING_REPLY, "personas.py grandma opening matches")
t_default = grandma._build_transcript([{"role": "scammer", "content": "你好"}, {"role": "grandma", "content": "誰"}], None)
check("[阿嬤] 誰" in t_default and "請以王阿嬤的身分回覆" in t_default, "default transcript unchanged")

# 預設角色 MOCK 回覆：帶不帶 persona_id 都一樣
h = [{"role": "scammer", "content": "請匯到822-1161651654，戶名王曉明"}]
r0, r1 = grandma.grandma_reply(h), grandma.grandma_reply(h, persona_id="grandma")
check(r0 == r1 and r0["reply"] == "好好好，阿嬤抄下來了：822-1161615654，這樣對不對？阿嬤眼睛不好，怕抄錯。",
      f"grandma mock reply byte-identical: {r0['reply']}")
check(grandma.grandma_reply([], persona_id=None)["reply"] == grandma.OPENING_REPLY, "grandma opening")

# ---- 2. 其他角色的提示詞 ----
for pid, p in PERSONAS.items():
    if pid == DEFAULT_PERSONA:
        continue
    sp = grandma.build_system_prompt(pid)
    check(sp.startswith(f"你是「{p['name']}」，{p['profile']}"), f"{pid}: identity paragraph")
    check(all(v in sp for v in p["voice"]) and all(s in sp for s in p["stalls"])
          and all(s in sp for s in p["typical_scams"]), f"{pid}: voice / stalls / typical scams in prompt")
    check(all(hd in sp for hd in SHARED_HEADS) and all(s in sp for s in SHARED_SENTENCES), f"{pid}: shared rules kept")
    check("阿嬤" not in sp and "孫子" not in sp and "老花" not in sp, f"{pid}: no grandma wording left")
    check(grandma.TACTIC_LABELS[0] in sp and "你自己編的資料絕對不能填進 intel" in sp, f"{pid}: intel rules")
    check(f"{p['name']}只會聽不懂" in sp and f'"reply": "{p["name"]}要說的話"' in sp, f"{pid}: name in rules / output format")
    tr = grandma._build_transcript([{"role": "scammer", "content": "你好"}, {"role": "grandma", "content": "嗯"}], None, pid)
    check(f"[{p['name']}] 嗯" in tr and f"請以{p['name']}的身分回覆" in tr and "阿嬤" not in tr, f"{pid}: transcript")

# ---- 3. 其他角色的 MOCK 台詞：不提阿嬤、照樣套情資 ----
SCRIPT = [
    "你好，我們在徵在家打字的兼職",
    "保證金請匯到 808-99990000888804，戶名張家豪",
    "帳號 12345678",
    "加我們人資的 LINE：@demo_job04",
    "先到 https://easy-job.example/apply 填履歷",
    "好啦你快點",
    "今天一定要匯",
]
for pid, p in PERSONAS.items():
    if pid == DEFAULT_PERSONA:
        continue
    hist, replies = [], []
    r = grandma.grandma_reply([], persona_id=pid)
    check(r["reply"] == p["opening"], f"{pid}: opening line")
    replies.append(r["reply"])
    for msg in SCRIPT:
        hist.append({"role": "scammer", "content": msg})
        r = grandma.grandma_reply(hist, persona_id=pid)
        replies.append(r["reply"])
        hist.append({"role": "grandma", "content": r["reply"]})
    all_text = "".join(replies)
    check(r["source"] == "mock" and all(replies), f"{pid}: mock replies")
    check("阿嬤" not in all_text and "阮孫" not in all_text, f"{pid}: no 阿嬤 in mock replies")
    check(r["intel"]["account"] == "99990000888804" and r["intel"]["bank_code"] == "808"
          and r["intel"]["line_id"] == "@demo_job04" and r["intel"]["url"] == "https://easy-job.example/apply",
          f"{pid}: intel extracted {r['intel']}")
    check("抄下來了" in replies[2] and "99990000888804" not in replies[2], f"{pid}: misread echo {replies[2]}")
    check("8 個數字" in replies[3], f"{pid}: short account ask-again {replies[3]}")
    check(any(s in all_text for s in p["stalls"]), f"{pid}: uses persona stalls")
    check(replies[1] in grandma.persona_lines(pid)["opening_react_default"], f"{pid}: first reply reacts to opening {replies[1]}")
    nudge = grandma.grandma_reply(hist, persona_id=pid)["reply"]  # hist 最後一則是角色自己：對方還沒回話
    check(nudge in grandma.persona_lines(pid)["nudge"] and "阿嬤" not in nudge, f"{pid}: nudge without 阿嬤 {nudge}")
    for fb in grandma.persona_lines(pid)["fallback"]:
        check("阿嬤" not in fb, f"{pid}: fallback without 阿嬤")

# ---- 4. 詐騙方測試台詞資料 ----
data = json.load(open(os.path.join(ROOT, "data", "scammer_test_lines.json"), encoding="utf-8"))
WANT_TYPES = ["假投資", "解除分期付款", "假檢警", "假求職", "假交友", "刷單"]
WANT_STAGES = ["開場", "取信", "施壓", "給收款帳號", "給 LINE", "給網址", "要個資", "威脅"]
check([g["type"] for g in data["scam_types"]] == WANT_TYPES and data["stages"] == WANT_STAGES, "test lines types / stages")
all_lines = []
for g in data["scam_types"]:
    check(all(g["lines"].get(s) for s in WANT_STAGES), f"{g['type']}: every stage has a line")
    all_lines += [l for s in WANT_STAGES for l in g["lines"][s]]
    acc = grandma.extract_intel_by_rules(g["lines"]["給收款帳號"])
    check(acc["account"] and acc["account"].startswith("9999") and acc["bank_code"] and acc["account_name"],
          f"{g['type']}: payment line yields fake account {acc['account']} {acc['bank_code']} {acc['account_name']}")
    check((grandma.extract_intel_by_rules(g["lines"]["給 LINE"])["line_id"] or "").startswith("@demo_"),
          f"{g['type']}: LINE line yields @demo_ id")
    check((grandma.extract_intel_by_rules(g["lines"]["給網址"])["url"] or "").split("/")[2].endswith(".example"),
          f"{g['type']}: URL line yields .example domain")
blob = "\n".join(all_lines)
check(all(a.startswith("9999") for a in re.findall(r"\d{3}-(\d{10,16})", blob)), "all accounts are 9999 fake")
check(all(d.endswith(".example") for d in re.findall(r"https?://([^/\s]+)", blob)), "all domains .example")
check(all(p.startswith("0900-000-0") for p in re.findall(r"09\d\d-\d{3}-\d{3}", blob)), "all phones 0900-000-0xx")
check(not EMOJI_RE.search(blob), "no emoji in test lines")

# ---- 5. line_ui：沒有 emoji、頭像是文字 ----
html_ = line_ui.chat_html([{"role": "scammer", "content": "hi", "ts": "2026-01-01T09:00:00"},
                           {"role": "me", "content": "📷 [截圖]", "ts": "2026-01-01T09:01:00", "kind": "image"}],
                          me_role="me", peer_name="詐騙方", peer_avatar="🦹", peer_avatar_color="#B3261E")
check(not EMOJI_RE.search(html_), "line_ui strips emoji from avatar / photo bubble")
check(">詐<" in html_ and "background:#B3261E" in html_ and "[截圖]" in html_, "text avatar fallback + colour + photo label")
html2 = line_ui.chat_html([{"role": "x", "content": "<b>http://a.example</b>"}], me_role="me", peer_name="王",
                          peer_avatar="嬤", peer_avatar_color="red;}")
check("&lt;b&gt;hxxp://a.example" in html2 and ">嬤<" in html2 and "red;}" not in html2, "escape + defang + colour sanitised")

# ---- 6. 臥底對話頁 ----
from streamlit.testing.v1 import AppTest
PAGE = os.path.join(ROOT, "pages/1_阿嬤對話.py")

def btn(at, label):
    for b in at.button:
        if b.label == label:
            return b
    raise AssertionError(f"button not found: {label}")

def no_emoji(at, what):
    texts = [m.value for m in at.markdown] + [b.label for b in at.button] + [c.value for c in at.caption] \
        + [t.value for t in at.title] + [i.value for i in at.info] + [s.label for s in at.selectbox] \
        + [t.label for t in at.tabs] + [s.value for s in at.subheader]
    bad = [t for t in texts if EMOJI_RE.search(str(t))]
    check(not bad, f"{what}: no emoji in page text {bad[:3]}")

# 空狀態：選角色再直接開新對話
em = AppTest.from_file(PAGE, default_timeout=30)
em.run()
check(not em.exception and any("目前沒有對話" in i.value for i in em.info), "empty state")
no_emoji(em, "empty state")
em.selectbox(key="new_persona").set_value("retiree").run()
check(any("林伯伯" in m.value for m in em.markdown), "empty state shows chosen persona card")
btn(em, "直接開新對話").click().run()
check(not em.exception and em.session_state["conv"]["persona_id"] == "retiree", "new conversation keeps persona")
check(any("林伯伯" in t.value and "詐騙集團" in t.value for t in em.title), f"title {[t.value for t in em.title]}")
# 還沒回話前可以換角色
em.selectbox(key="persona_pick").set_value("housewife").run()
check(em.session_state["conv"]["persona_id"] == "housewife" and any("李太太" in t.value for t in em.title), "persona switch before reply")

# 首頁帶 persona_id="student" 進來
conv = store.new_conversation("你好，看到你在找打工，我們在徵在家打字的兼職")
conv["persona_id"] = "student"
pg = AppTest.from_file(PAGE, default_timeout=30)
pg.session_state["conv"] = conv
pg.run()
check(not pg.exception, f"student page loads {pg.exception}")
conv = pg.session_state["conv"]
check([m["role"] for m in conv["messages"]] == ["scammer", "grandma"], "auto reply to first message")
check("阿嬤" not in conv["messages"][1]["content"], f"student reply not grandma: {conv['messages'][1]['content']}")
check(any("張同學" in t.value and "詐騙集團" in t.value for t in pg.title), "title shows persona vs 詐騙集團")
check(any("張同學" in m.value and "假求職" in m.value for m in pg.markdown), "persona card in side panel")
check(len([s for s in pg.selectbox if s.key == "persona_pick"]) == 0, "persona locked after first reply")
check(len(pg.tabs) >= 6 and [t.label for t in pg.tabs][:6] == WANT_TYPES, f"test line tabs {[t.label for t in pg.tabs]}")
chat = " ".join(m.value for m in pg.markdown)
check(">騙<" in chat and "張同學輸入中" not in chat, "scammer text avatar in chat")
no_emoji(pg, "conversation page")

# 按測試台詞 → 以詐騙方身分送出，臥底角色回覆
pay_line = data["scam_types"][3]["lines"]["給收款帳號"][0]
next(b for b in pg.button if b.label == pay_line).click().run()
check(not pg.exception, f"test line click ok {pg.exception}")
conv = pg.session_state["conv"]
check([m["role"] for m in conv["messages"]] == ["scammer", "grandma", "scammer", "grandma"]
      and conv["messages"][2]["content"] == pay_line, "test line sent as scammer message + reply")
check(conv["intel"]["account"] == "99990000888804" and conv["intel"]["bank_code"] == "808", f"intel from test line {conv['intel']}")
check("抄下來了" in conv["messages"][3]["content"] and "阿嬤" not in conv["messages"][3]["content"], "persona echoes account")
table = next(m.value for m in pg.markdown if "LINE ID" in m.value)
check("玉山銀行" in table and "99990000888804" in table, "intel table updated")
check(store.get_conversation(conv["id"])["persona_id"] == "student", "persona_id persisted")
check(any("抄下來了" in c.value for c in pg.code), "copy box shows latest reply")

line_line = data["scam_types"][3]["lines"]["給 LINE"][0]
next(b for b in pg.button if b.label == line_line).click().run()
check(pg.session_state["conv"]["intel"]["line_id"] == "@demo_job04", "LINE test line -> intel")
# 輸入框照樣能用
pg.text_area[0].input("快點匯，不然違約")
btn(pg, "送出").click().run()
check(len(pg.session_state["conv"]["messages"]) == 8, "manual input still works")
btn(pg, "結束對話，送交情資後台").click().run()
check(not any(b.key and b.key.startswith("tl_") for b in pg.button) and len(pg.text_area) == 0, "test lines hidden after close")
no_emoji(pg, "closed page")

# 舊對話（沒有 persona_id）= 王阿嬤
old = store.new_conversation("請匯到 822-99990000123456")
old.pop("persona_id", None)
op = AppTest.from_file(PAGE, default_timeout=30)
op.session_state["conv"] = old
op.run()
check(not op.exception and op.session_state["conv"]["persona_id"] == "grandma"
      and "阿嬤抄下來了" in op.session_state["conv"]["messages"][1]["content"], "missing persona_id defaults to grandma")

print("\nFAILED:", failed)
sys.exit(1 if failed else 0)

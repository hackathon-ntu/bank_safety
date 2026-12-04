"""民眾版阿嬤（core/citizen.py）與民眾 LINE 頁（pages/3）自動測試。MOCK 模式，不呼叫 Bedrock。

執行（在專案根目錄）：python tests/test_citizen.py
最後一行 FAILED: 0 代表全部通過。測試資料寫在暫存資料夾，不會動到 data/intel.json。
"""
import os, sys, json, time, hashlib, tempfile
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)
os.environ["MOCK_LLM"] = "1"
os.environ["INTEL_PATH"] = os.path.join(tempfile.mkdtemp(), "intel.json")

from core import bedrock, citizen, judge, store
from ui import line_ui

failed = 0
def check(cond, msg):
    global failed
    print(("PASS " if cond else "FAIL ") + msg)
    failed += 0 if cond else 1

samples = {s["label"]: s["text"] for s in json.load(open(os.path.join(ROOT, "data", "sample_messages.json"), encoding="utf-8"))}

# ---- 1. 回覆規則 ----
calls = []
orig_judge = citizen.judge_message
citizen.judge_message = lambda t: calls.append(t) or orig_judge(t)
r = citizen.check_text(samples["假投資"], "U-test-1")
citizen.judge_message = orig_judge
print(r["reply"])
check(set(r) >= {"judge", "reply", "intel", "phones", "report"}, "result keys")
check(len(calls) == 1, f"exactly one judge (LLM) call per check ({len(calls)})")
check("這是假投資詐騙，不要匯錢" in r["reply"], "scam reply names the type + 不要匯錢")
check("驗證碼" in r["reply"] and "封鎖" in r["reply"] and "165" in r["reply"], "scam advice: 驗證碼、封鎖、165")
check(r["reply"].rstrip().endswith(citizen.REMINDER_165), "reply ends with 165 reminder")
check("風險" not in r["reply"] and "95" not in r["reply"], "no jargon / risk score in reply")

r = citizen.check_text(samples["假網拍"], "U-test-1")
check("https://" not in r["reply"] and "shop-verify[.]example" in r["reply"], "URL in reply is defanged")
check("華南" not in r["reply"], "no 華南 advice when unrelated")
r = citizen.check_text("華南銀行客服通知：您的帳戶已被凍結，請立即先匯 3 萬保證金到 008-99990000555666，並告訴我手機收到的驗證碼", "U-test-1")
check(r["judge"]["is_scam"] and "華南銀行客服" in r["reply"], "華南-related scam mentions 華南客服")

r = citizen.check_text(samples["正常訊息"], "U-test-2")
print(r["reply"])
check("阿嬤沒看到明顯的詐騙跡象，但不能保證" in r["reply"], "benign reply: 不能保證")
check("165" in r["reply"], "benign reply still reminds 165")

# 不確定：關鍵字有一點但不到詐騙門檻
r = citizen.check_text("您好，請把帳號給我，我轉帳給你", "U-test-2")
print(r["reply"])
check(not r["judge"]["is_scam"] and "阿嬤看不太出來" in r["reply"], "uncertain reply")
check("安全" not in r["reply"], "uncertain reply never says 安全")
for text in [samples["正常訊息"], "今天天氣很好，晚上一起吃飯嗎？", "你好"]:
    rep = citizen.check_text(text, "U-test-2")["reply"]
    check(("安全" not in rep or "不能保證" in rep) and "165" in rep, f"never 安全 w/o 不能保證, always 165: {text[:10]}")

r = citizen.check_text("你好", "U-test-2")
check(citizen.SHORT_INPUT_TIP in r["reply"], "short input asks for more context")
r = citizen.check_text(samples["假檢警"], "U-test-2")
check(citizen.SHORT_INPUT_TIP not in r["reply"], "long input: no short-input tip")
r = citizen.check_text("   ", "U-test-2")
check(r["report"] is None and r["judge"] is None and "165" in r["reply"], "empty input: friendly reply, no report")

# _plain_reason / defang_text
check(citizen.defang_text("看 https://a.example/x 和 www.b.com 還有 c.example") == "看 hxxps://a[.]example/x 和 www[.]b[.]com 還有 c[.]example",
      "defang_text covers scheme, www and bare domains")

# ---- 2. 個資遮蔽 ----
red = citizen.redact_pii("我是 A123456789，信箱 granny@mail.example，對方是 @demo_line")
check("A123456789" not in red and "granny@mail.example" not in red and "@demo_line" in red, f"PII redacted, LINE ID kept: {red}")

# ---- 3. 民眾回報存檔 ----
before = len(store.list_reports())
text = "我是 B223456789。對方說：請加 LINE @demo_report1，匯到 822-99990000123456，電話 0900-000-001，網址 https://pay.fake.example/a"
r = citizen.check_text(text, "U-raw-id-123")
rep = r["report"]
check(rep is not None and len(store.list_reports()) == before + 1, "report saved")
if rep:
    check(rep["user_hash"] == hashlib.sha256(b"U-raw-id-123").hexdigest(), "user_hash = sha256(user_id)")
    raw = open(os.environ["INTEL_PATH"], encoding="utf-8").read()
    check("U-raw-id-123" not in raw and "B223456789" not in raw, "raw user id / citizen ID never stored")
    check(rep["intel"]["line_id"] == "@demo_report1" and rep["intel"]["account"] == "99990000123456"
          and rep["phones"] == ["0900000001"] and rep["input_type"] == "text", f"report has intel + phones {rep['intel']} {rep['phones']}")
    check(any(p["phone"] == "0900000001" for p in store.list_phones()), "phone registered as intel")
    check(any(a["account"] == "99990000123456" for a in store.list_accounts()), "account registered as intel")
    check("hxxps://pay[.]fake[.]example/a" in r["reply"] and "https://" not in r["reply"], "intel URL defanged in reply")
n = len(store.list_reports())
r = citizen.check_text("今天天氣很好，晚上一起吃飯嗎？", "U-test-3")
check(r["report"] is None and len(store.list_reports()) == n, "no report for benign text without intel")
r = citizen.check_text("", "U-test-3")
check(r["report"] is None and len(store.list_reports()) == n, "no report for empty text")
# 不是詐騙但有聯絡方式 → 也存（低權重民眾回報）
r = citizen.check_text("有空打給我 0900-000-009", "U-test-3")
check(r["report"] is not None and r["report"]["phones"] == ["0900000009"], "intel-only message still reported")

# ---- 4. LINE 聊天記錄匯出檔 ----
export = (
    "﻿[LINE] 與林老師的聊天記錄\n"
    "儲存日期：2026/12/01 21:30\n"
    "\n"
    "2026/12/01（二）\n"
    "10:00\t林老師\t阿姨您好，我是林老師\n"
    "10:01\t王美玉\t你好\n"
    "10:02\t林老師\t\"這支飆股保證獲利\n"
    "加我 LINE @demo_teacher\n"
    "先匯到 822-99990000888999\"\n"
    "10:03\t\t林老師已收回訊息\n"
    "2026/12/02（三）\n"
    "下午3:15\t王美玉\t我身分證 A123456789\n"
    "下午3:16\t林老師\t[貼圖]\n"
)
peer, msgs = citizen.parse_line_export_messages(export)
check(peer == "林老師" and len(msgs) == 5, f"export parsed {peer} {len(msgs)}")
check(msgs[2] == ("林老師", "這支飆股保證獲利\n加我 LINE @demo_teacher\n先匯到 822-99990000888999"), f"multi-line message joined {msgs[2]}")
peer, peer_text = citizen.parse_line_export(export)
check("王美玉" not in peer_text and "你好" not in peer_text.split("\n") and "A123456789" not in peer_text
      and "@demo_teacher" in peer_text, "only the other party's messages are judged")
r = citizen.check_file(export.encode("utf-8"), "U-test-4")
print(r["reply"])
check(r["judge"]["is_scam"] and r["peer_name"] == "林老師" and "林老師" in r["reply"], "check_file judges export")
check(r["report"] and r["report"]["input_type"] == "file" and "A123456789" not in r["report"]["redacted_text"]
      and r["report"]["intel"]["line_id"] == "@demo_teacher", "file report saved without citizen's own messages")
peer, plain = citizen.parse_line_export("不是匯出檔，就是一段文字")
check(peer == "" and plain == "不是匯出檔，就是一段文字", "non-export text falls back to whole text")
peer, grp = citizen.parse_line_export("[LINE] 投資群組的聊天\n10:00\t助理小美\t加我\n10:01\t阿明\t好\n")
check("助理小美：加我" in grp and "阿明：好" in grp, "group/unknown peer: all messages with names")

# ---- 5. 截圖（MOCK）----
r = citizen.check_image(b"\x89PNG fake", "png", "U-test-5")
check("MOCK" in r["reply"] and "165" in r["reply"] and r["report"] is None, "image in MOCK mode: friendly reply, no crash")

# converse_image：假 boto3 client，檢查圖片區塊格式、限流、重試（不呼叫 Bedrock）
from botocore.exceptions import ClientError
class FakeClient:
    def __init__(self, fail_times=0):
        self.times, self.kwargs, self.fail_times = [], [], fail_times
    def converse(self, **kw):
        self.times.append(time.monotonic()); self.kwargs.append(kw)
        if len(self.times) <= self.fail_times:
            raise ClientError({"Error": {"Code": "ThrottlingException", "Message": "slow"}}, "Converse")
        return {"output": {"message": {"content": [{"text": "林老師：加我 LINE @demo_img"}]}}, "stopReason": "end_turn"}
os.environ["MOCK_LLM"] = "0"
saved_client, saved_backoff = bedrock._client, bedrock.BACKOFF_BASE_SEC
bedrock.BACKOFF_BASE_SEC = 0.05
fc = FakeClient(fail_times=1)
bedrock._client = fc
out = bedrock.converse_image("sys", "讀字", b"\x89PNGdata", "JPG")
content = fc.kwargs[0]["messages"][0]["content"]
check(out == "林老師：加我 LINE @demo_img", "converse_image returns text")
check(content[0]["image"]["format"] == "jpeg" and content[0]["image"]["source"]["bytes"] == b"\x89PNGdata"
      and content[1] == {"text": "讀字"}, "converse_image sends image + text blocks (jpg→jpeg)")
check(len(fc.times) == 2 and fc.times[1] - fc.times[0] >= 1.09, "converse_image retries through the rate limiter")
try:
    bedrock.converse_image("sys", "讀字", b"x", "bmp"); check(False, "bad format rejected")
except bedrock.LLMError:
    check(True, "unsupported image format -> LLMError")
# 真的模式下截圖流程：讀字（假 client）→ 判斷（judge 換成規則，避免第二次呼叫假 client 回非 JSON）
orig = citizen.judge_message
citizen.judge_message = lambda t: {**judge.rule_based_judge(t), "source": "rule"}
fc = FakeClient()
bedrock._client = fc
r = citizen.check_image(b"\x89PNGdata", "png", "U-test-5")
citizen.judge_message = orig
check(r["image_text"].startswith("林老師") and r["intel"].get("line_id") == "@demo_img"
      and r["report"] and r["report"]["input_type"] == "image", "check_image reads text then reports")
class BrokenClient:
    def converse(self, **kw):
        raise ClientError({"Error": {"Code": "AccessDeniedException", "Message": "no"}}, "Converse")
bedrock._client = BrokenClient()
r = citizen.check_image(b"\x89PNGdata", "png", "U-test-5")
check("看不太清楚" in r["reply"] and "165" in r["reply"], "image read failure -> friendly reply")
bedrock._client, bedrock.BACKOFF_BASE_SEC = saved_client, saved_backoff
os.environ["MOCK_LLM"] = "1"

# ---- 6. 共用 LINE 聊天室元件 ----
h = line_ui.chat_html([{"role": "a", "content": "<b>x</b> https://evil.example www.x.com", "ts": "2026-12-01T09:05:00"},
                       {"role": "b", "content": "hi", "ts": "2026-12-01T15:20:00"}],
                      me_role="a", peer_name="阿嬤", peer_avatar="👵", typing="peer")
check("<b>x</b>" not in h and "&lt;b&gt;" in h and "https://" not in h and "hxxps://" in h and "www[.]x.com" in h, "chat html escaped + defanged")
check("已讀" in h and "上午 9:05" in h and "下午 3:20" in h and "line-typing" in h, "read receipt, LINE time, typing")
check(".st-key-room1 " in line_ui.line_css("room1") and "#8DABD8" in line_ui.line_css("room1"), "CSS scoped to container key")

# ---- 7. 頁面煙霧測試（pages/3）----
from streamlit.testing.v1 import AppTest
def btn(at, label):
    for b in at.button:
        if b.label == label:
            return b
    raise AssertionError(f"button not found: {label}; have {[b.label for b in at.button]}")

PAGE = os.path.join(ROOT, "pages/3_阿嬤_民眾LINE.py")
at = AppTest.from_file(PAGE, default_timeout=30)
at.run()
check(not at.exception, f"citizen page loads {at.exception}")
check(at.sidebar.warning and "MOCK" in at.sidebar.warning[0].value, "mock badge shown")
chat = at.session_state["citizen_chat"]
check(len(chat) == 1 and chat[0]["role"] == "grandma" and chat[0]["content"] == citizen.WELCOME_MESSAGE, "welcome message on first load")
page_md = " ".join(m.value for m in at.markdown)
check("三種傳法" in page_md, "welcome message rendered")
check(any("Messaging API" in c.value for c in at.caption), "simulated LINE caption")
labels = {b.label for b in at.button}
check({"幫我看這則訊息", "怎麼截圖？"} <= labels and "送出" in labels, "rich menu + send buttons")
check(any(getattr(l, "proto", None) and "tel:165" in str(l.proto) for l in at.get("link_button")), "165 tel link")
n_rep = len(store.list_reports())
btn(at, "假投資").click().run()
check(not at.exception, f"sample click ok {at.exception}")
chat = at.session_state["citizen_chat"]
check([m["role"] for m in chat[-2:]] == ["citizen", "grandma"] and "不要匯錢" in chat[-1]["content"], "阿嬤 replies to sample")
check(len(store.list_reports()) == n_rep + 1, "sample saved as citizen report")
ids_before = {rp["id"] for rp in store.list_reports()}
for i in (3, 4, 5):
    at.button(key=f"sample_{i}").click().run()
new_reports = [rp for rp in store.list_reports() if rp["id"] not in ids_before]
check(len(new_reports) == 3 and all(rp["judge"]["scam_type"] == "其他詐騙" for rp in new_reports),
      f"3 new-pattern samples judged 其他詐騙 (candidates) {[rp['judge']['scam_type'] for rp in new_reports]}")
btn(at, "怎麼截圖？").click().run()
check(at.session_state["citizen_chat"][-1]["content"] == citizen.HOW_TO_SCREENSHOT, "rich menu screenshot tutorial")
at.text_area(key="citizen_input").input("你好")
btn(at, "送出").click().run()
check(citizen.SHORT_INPUT_TIP in at.session_state["citizen_chat"][-1]["content"], "typed message answered")
page_md = " ".join(m.value for m in at.markdown)
check("https://nhi-refund" not in page_md, "no raw URL on the page")
btn(at, "🧹 清除聊天紀錄").click().run()
check(len(at.session_state["citizen_chat"]) == 1, "reset chat back to welcome")

print("\nFAILED:", failed)
sys.exit(1 if failed else 0)

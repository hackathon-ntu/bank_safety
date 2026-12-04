"""阿嬤 LINE webhook（api/line_bot.py）自動測試（MOCK 模式，不呼叫 Bedrock、不連 LINE）。

執行（在專案根目錄）：python tests/test_line_bot.py
LINE 平台這端用假的：webhook 請求自己簽章送進 FastAPI TestClient；回覆、輸入中動畫、下載圖片檔案
改由 FakeAPI 記錄下來。最後一段用 httpx.MockTransport 檢查真正送給 LINE 的 HTTP 請求格式。
最後一行 FAILED: 0 代表全部通過。測試資料寫在暫存資料夾，不會動到 data/intel.json。
"""
import os, sys, json, base64, hashlib, hmac, tempfile, warnings
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ["MOCK_LLM"] = "1"
os.environ["INTEL_PATH"] = os.path.join(tempfile.mkdtemp(), "intel.json")
SECRET, TOKEN = "test-channel-secret", "test-access-token"
os.environ["LINE_CHANNEL_SECRET"] = SECRET
os.environ["LINE_CHANNEL_ACCESS_TOKEN"] = TOKEN
warnings.filterwarnings("ignore")

import httpx
from fastapi.testclient import TestClient
from api import line_bot
from api.server import app
from core import citizen, store

failed = 0
def check(cond, msg):
    global failed
    print(("PASS " if cond else "FAIL ") + msg)
    failed += 0 if cond else 1


class FakeAPI:
    def __init__(self):
        self.replies, self.loading, self.downloads = [], [], []
        self.content = {}          # message id -> (bytes, content-type)；沒有就當下載失敗
        self.tokens = []

    def reply(self, reply_token, texts):
        self.replies.append((reply_token, list(texts)))
        return True

    def start_loading(self, user_id):
        self.loading.append(user_id)

    def get_content(self, message_id):
        self.downloads.append(message_id)
        if message_id not in self.content:
            raise httpx.HTTPStatusError("404", request=httpx.Request("GET", "https://x"),
                                        response=httpx.Response(404, text="not found"))
        return self.content[message_id]


fake = FakeAPI()
def _make_api(token):
    fake.tokens.append(token)
    return fake
line_bot.make_api = _make_api
client = TestClient(app)

UID = "U1234567890abcdef1234567890abcdef"
_n = 0
def event(message=None, etype="message", source=None, event_id=None):
    global _n
    _n += 1
    ev = {"type": etype, "replyToken": f"rt-{_n}", "webhookEventId": event_id or f"ev-{_n}",
          "timestamp": 0, "mode": "active", "deliveryContext": {"isRedelivery": False},
          "source": source or {"type": "user", "userId": UID}}
    if message is not None:
        ev["message"] = message
    return ev

def sign(body: bytes, secret=SECRET) -> str:
    return base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()

def post(events, signature="auto", raw=None):
    body = raw if raw is not None else json.dumps({"destination": "Ubot", "events": events}, ensure_ascii=False).encode()
    headers = {"Content-Type": "application/json"}
    if signature == "auto":
        headers["X-Line-Signature"] = sign(body)
    elif signature:
        headers["X-Line-Signature"] = signature
    return client.post("/line/webhook", content=body, headers=headers)

def last_reply():
    return fake.replies[-1][1][0] if fake.replies else ""

# ---- 1. 簽章驗證（R1.8）----
r = post([event({"type": "text", "id": "1", "text": "hi"})], signature=None)
check(r.status_code == 401 and not fake.replies, "no signature -> 401, no reply")
r = post([event({"type": "text", "id": "1", "text": "hi"})], signature=sign(b"other body"))
check(r.status_code == 401 and not fake.replies, "wrong signature -> 401")
r = post([event({"type": "text", "id": "1", "text": "hi"})], signature=sign(b"x", secret="other-secret"))
check(r.status_code == 401, "signed with other secret -> 401")
r = post([], signature=None, raw=b"not json")
check(r.status_code == 401, "unsigned garbage -> 401 (signature checked before parsing)")
raw = b"not json"
r = post([], signature=sign(raw), raw=raw)
check(r.status_code == 400, "signed non-JSON -> 400")
check(not line_bot.verify_signature(b"x", "", SECRET) and not line_bot.verify_signature(b"x", sign(b"x"), ""),
      "verify_signature: empty signature / secret -> False")
check(line_bot.verify_signature(b"x", "énot-ascii", SECRET) is False, "non-ascii signature does not crash")

# ---- 2. Console 的 Verify：沒有事件 ----
r = post([])
check(r.status_code == 200 and r.json() == {"ok": True} and not fake.replies, "Verify (no events) -> 200")
check(client.post("/line/webhook", content=b"{}").status_code == 401, "no X-API-Key needed, but signature is")

# ---- 3. 文字：詐騙訊息 ----
samples = json.loads(open("data/sample_messages.json", encoding="utf-8").read())
scam = next(s["text"] for s in samples if s["label"] == "假投資")
r = post([event({"type": "text", "id": "100", "text": scam})])
reply = last_reply()
check(r.status_code == 200 and fake.tokens[-1] == TOKEN, "text event accepted, api built with access token")
check(fake.replies[-1][0].startswith("rt-") and "165" in reply and "詐騙" in reply, f"scam text -> grandma verdict: {reply[:40]}…")
check(fake.loading == [UID], "loading animation started for the user")
reports = store.load().get("reports") or {}
check(len(reports) == 1, f"citizen report stored ({len(reports)})")
raw_db = open(os.environ["INTEL_PATH"], encoding="utf-8").read()
check(UID not in raw_db and citizen.hash_user(UID) in raw_db, "raw LINE user ID not stored, only its hash")
check("@demo_stock888" in raw_db, "scammer LINE ID stored as intel")

# ---- 4. 指令（圖文選單）不呼叫判斷 ----
n_loading = len(fake.loading)
post([event({"type": "text", "id": "101", "text": "怎麼截圖"})])
check(last_reply() == citizen.HOW_TO_SCREENSHOT, "「怎麼截圖」-> screenshot how-to")
post([event({"type": "text", "id": "102", "text": " 幫我看這則訊息 "})])
check(last_reply() == citizen.HOW_TO_SEND, "「幫我看這則訊息」(with spaces) -> how-to-send")
check(len(fake.loading) == n_loading and len(store.load().get("reports") or {}) == 1, "commands: no loading, no report")

# ---- 5. 加好友 ----
post([event(etype="follow")])
check(last_reply() == citizen.WELCOME_MESSAGE, "follow -> welcome message")

# ---- 6. 截圖（MOCK 模式不能看圖）----
fake.content["200"] = (b"\x89PNG fake", "image/png")
post([event({"type": "image", "id": "200", "contentProvider": {"type": "line"}})])
check(fake.downloads[-1] == "200" and last_reply().startswith(citizen.MOCK_IMAGE_REPLY.split("\n")[0]),
      "image -> downloaded, MOCK image reply")
post([event({"type": "image", "id": "404"})])
check(last_reply() == line_bot.DOWNLOAD_FAIL_REPLY, "image download fails -> friendly retry reply")
check(line_bot._image_format("image/jpeg; charset=binary") == "jpeg", "content-type -> image format")

# ---- 7. 聊天記錄檔 ----
export = ("﻿[LINE] 與林老師的聊天記錄\n儲存日期：2026/12/01 21:30\n\n2026/12/01（二）\n"
          "10:00\t林老師\t阿姨您好，這支飆股保證獲利，今天匯到 822-99990000123456 就能加入\n"
          "10:01\t王美玉\t好喔\n")
fake.content["300"] = (export.encode("utf-8"), "text/plain")
post([event({"type": "file", "id": "300", "fileName": "[LINE] 與林老師的聊天.txt", "fileSize": 300})])
check("林老師" in last_reply() and "165" in last_reply(), f"txt export -> checked against peer: {last_reply()[:30]}…")
check("99990000123456" in json.dumps(store.list_accounts(), ensure_ascii=False), "account from export stored")
n_dl = len(fake.downloads)
post([event({"type": "file", "id": "301", "fileName": "合約.pdf", "fileSize": 300})])
check(last_reply() == line_bot.FILE_TYPE_REPLY and len(fake.downloads) == n_dl, "non-txt file -> not downloaded, explain")
post([event({"type": "file", "id": "302", "fileName": "big.txt", "fileSize": 5_000_000})])
check(last_reply() == line_bot.FILE_TOO_BIG_REPLY and len(fake.downloads) == n_dl, "huge txt -> not downloaded")

# ---- 8. 其他訊息、群組、重送 ----
post([event({"type": "sticker", "id": "400", "packageId": "1", "stickerId": "1"})])
check(last_reply() == line_bot.UNSUPPORTED_REPLY, "sticker -> unsupported, how-to-send")
n = len(fake.replies)
post([event({"type": "text", "id": "401", "text": scam}, source={"type": "group", "groupId": "Cg", "userId": UID})])
check(len(fake.replies) == n, "group chat -> ignored")
post([event({"type": "text", "id": "402", "text": "hi"}, event_id="dup-1")])
post([event({"type": "text", "id": "402", "text": "hi"}, event_id="dup-1")])
check(len(fake.replies) == n + 1, "redelivered event (same webhookEventId) replied once")
post([event(etype="unfollow")])
check(len(fake.replies) == n + 1, "unfollow -> no reply")

# 同一批有一個事件出錯，其他事件照樣處理
orig = line_bot.respond
def boom(message, user_id, api):
    if message.get("text") == "boom":
        raise RuntimeError("boom")
    return orig(message, user_id, api)
line_bot.respond = boom
post([event({"type": "text", "id": "500", "text": "boom"}), event({"type": "text", "id": "501", "text": "怎麼截圖"})])
line_bot.respond = orig
check(len(fake.replies) == n + 2 and last_reply() == citizen.HOW_TO_SCREENSHOT, "one failing event does not block the next")

# ---- 9. 沒設定 LINE 金鑰 ----
os.environ["LINE_CHANNEL_ACCESS_TOKEN"] = ""
r = post([])
os.environ["LINE_CHANNEL_ACCESS_TOKEN"] = TOKEN
check(r.status_code == 503, "missing access token -> 503")

# ---- 10. 真正送給 LINE 的 HTTP 請求（httpx.MockTransport，不連網路）----
sent = []
def transport(request: httpx.Request) -> httpx.Response:
    sent.append(request)
    if request.url.path.endswith("/content"):
        return httpx.Response(200, content=b"img", headers={"content-type": "image/jpeg"})
    if request.url.path.endswith("/message/reply") and json.loads(request.content)["replyToken"] == "expired":
        return httpx.Response(400, json={"message": "Invalid reply token"})
    return httpx.Response(200, json={})
api = line_bot.LineAPI(TOKEN, client=httpx.Client(transport=httpx.MockTransport(transport)))
ok = api.reply("rt-x", ["你好", "", "x" * 6000])
req = sent[-1]
body = json.loads(req.content)
check(ok and str(req.url) == "https://api.line.me/v2/bot/message/reply" and req.headers["authorization"] == f"Bearer {TOKEN}",
      "reply: URL + bearer token")
check(body["replyToken"] == "rt-x" and [m["type"] for m in body["messages"]] == ["text", "text"]
      and len(body["messages"][1]["text"]) == 5000, "reply: empty text dropped, long text clipped to 5000")
check(api.reply("expired", ["hi"]) is False, "reply with expired token -> False, no exception")
api.start_loading(UID)
body = json.loads(sent[-1].content)
check(str(sent[-1].url) == "https://api.line.me/v2/bot/chat/loading/start"
      and body == {"chatId": UID, "loadingSeconds": 20}, "loading: URL + payload")
data, ctype = api.get_content("123")
check(str(sent[-1].url) == "https://api-data.line.me/v2/bot/message/123/content" and data == b"img" and ctype == "image/jpeg",
      "content: api-data host")

print("\nFAILED:", failed)
sys.exit(1 if failed else 0)

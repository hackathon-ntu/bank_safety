"""阿嬤的 LINE webhook（規格 S13／R1）：LINE 官方帳號收到的訊息交給 core/citizen.py 判斷，再用 Reply API 回覆。

    設定（.env）：LINE_CHANNEL_SECRET、LINE_CHANNEL_ACCESS_TOKEN（LINE Developers Console 的 channel 頁）
    Webhook URL：https://<公開網址>/line/webhook（本機測試用 ngrok 轉到 port 8000，步驟見 README）

流程：驗證 X-Line-Signature → 馬上回 200 → 背景處理每個事件（顯示「輸入中」→ 判斷 → Reply API 回覆）。
- LINE 要 webhook 盡快回應，Bedrock 判斷要好幾秒，所以判斷放在背景做。
- 只用 Reply API（免費），不用 Push API（免費方案每月推播額度很少）。
- 只回一對一聊天；群組、多人聊天室不處理（不然群組裡每句話阿嬤都會回）。
- LINE user ID 只用來顯示「輸入中」動畫；存進情資庫的是 core/citizen.py 算的雜湊。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import threading
from collections import OrderedDict
from typing import Any

import httpx
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request

from core import citizen

log = logging.getLogger("api.line_bot")

API_BASE = "https://api.line.me/v2/bot"
DATA_API_BASE = "https://api-data.line.me/v2/bot"   # 下載使用者傳的圖片、檔案
MAX_TEXT_CHARS = 5000        # LINE 單則文字訊息上限
MAX_FILE_BYTES = 1_000_000   # 聊天記錄檔 .txt 上限，再大就請民眾截圖
LOADING_SECONDS = 20         # 「輸入中」動畫最長秒數（5～60、5 的倍數）；回覆送出後會自動消失
HTTP_TIMEOUT = 10.0

# 圖文選單按鈕（「訊息」動作）送出的文字，或民眾自己打的求助關鍵字
COMMANDS = {
    "幫我看這則訊息": citizen.HOW_TO_SEND,
    "怎麼傳": citizen.HOW_TO_SEND,
    "怎麼截圖": citizen.HOW_TO_SCREENSHOT,
    "說明": citizen.WELCOME_MESSAGE,
    "使用說明": citizen.WELCOME_MESSAGE,
}
FILE_TYPE_REPLY = (
    "阿嬤只看得懂 LINE 匯出的聊天記錄檔（.txt）。其他檔案阿嬤打不開，截圖給我就好。\n" + citizen.REMINDER_165
)
FILE_TOO_BIG_REPLY = "這個檔案太大了，阿嬤看不完。截圖最近的幾段對話給我就好。\n" + citizen.REMINDER_165
DOWNLOAD_FAIL_REPLY = "歹勢，阿嬤沒收到你傳的東西，可以再傳一次嗎？\n" + citizen.REMINDER_165
UNSUPPORTED_REPLY = "阿嬤收到了！不過阿嬤只看得懂文字、截圖和聊天記錄檔。\n\n" + citizen.HOW_TO_SEND


# ---------------------------------------------------------------------------
# 簽章驗證（R1.8）
# ---------------------------------------------------------------------------
def verify_signature(body: bytes, signature: str | None, secret: str) -> bool:
    """X-Line-Signature = base64(HMAC-SHA256(channel secret, 原始 request body))。用 compare_digest 比對。"""
    if not signature or not secret:
        return False
    expected = base64.b64encode(hmac.new(secret.encode("utf-8"), body, hashlib.sha256).digest()).decode("ascii")
    return hmac.compare_digest(expected.encode("ascii"), signature.encode("ascii", errors="replace"))


# ---------------------------------------------------------------------------
# LINE Messaging API
# ---------------------------------------------------------------------------
def _http_error(e: httpx.HTTPError) -> str:
    if isinstance(e, httpx.HTTPStatusError):
        return f"HTTP {e.response.status_code} {e.response.text[:200]}"
    return repr(e)


class LineAPI:
    """呼叫 LINE Messaging API。測試時把 make_api 換成假的（見 tests/test_line_bot.py）。"""

    def __init__(self, token: str, client: httpx.Client | None = None) -> None:
        self._headers = {"Authorization": f"Bearer {token}"}
        self._client = client or httpx.Client(timeout=HTTP_TIMEOUT)

    def reply(self, reply_token: str, texts: list[str]) -> bool:
        """用 Reply API 回覆（不算訊息額度）。失敗（reply token 過期、已用過、token 錯）只記 log。"""
        messages = [{"type": "text", "text": t[:MAX_TEXT_CHARS]} for t in texts if t][:5]
        try:
            r = self._client.post(f"{API_BASE}/message/reply", headers=self._headers,
                                  json={"replyToken": reply_token, "messages": messages})
            r.raise_for_status()
            return True
        except httpx.HTTPError as e:
            log.warning("LINE 回覆失敗：%s", _http_error(e))
            return False

    def start_loading(self, user_id: str) -> None:
        """聊天室顯示「輸入中」動畫（只有一對一聊天有）。失敗不影響回覆。"""
        try:
            r = self._client.post(f"{API_BASE}/chat/loading/start", headers=self._headers,
                                  json={"chatId": user_id, "loadingSeconds": LOADING_SECONDS})
            r.raise_for_status()
        except httpx.HTTPError as e:
            log.warning("LINE 輸入中動畫失敗：%s", _http_error(e))

    def get_content(self, message_id: str) -> tuple[bytes, str]:
        """下載使用者傳的圖片或檔案 → (內容, Content-Type)。失敗丟 httpx.HTTPError。"""
        r = self._client.get(f"{DATA_API_BASE}/message/{message_id}/content", headers=self._headers, timeout=30.0)
        r.raise_for_status()
        return r.content, r.headers.get("content-type", "")


make_api = LineAPI


# ---------------------------------------------------------------------------
# 重送去重：LINE 沒收到 200 會重送同一個事件（webhookEventId 相同）
# ---------------------------------------------------------------------------
_SEEN_MAX = 1000
_seen: OrderedDict[str, None] = OrderedDict()
_seen_lock = threading.Lock()


def _already_seen(event_id: str | None) -> bool:
    if not event_id:
        return False
    with _seen_lock:
        if event_id in _seen:
            return True
        _seen[event_id] = None
        while len(_seen) > _SEEN_MAX:
            _seen.popitem(last=False)
        return False


# ---------------------------------------------------------------------------
# 事件處理
# ---------------------------------------------------------------------------
def _image_format(content_type: str) -> str:
    """image/jpeg; charset=… → jpeg"""
    return content_type.split(";")[0].strip().split("/")[-1].lower()


def respond(message: dict[str, Any], user_id: str, api: LineAPI) -> list[str]:
    """一則 LINE 訊息 → 阿嬤要回的文字。citizen.check_* 不會丟例外；下載失敗回友善訊息。"""
    mtype = message.get("type")
    if mtype == "text":
        text = (message.get("text") or "").strip()
        if text in COMMANDS:
            return [COMMANDS[text]]
        api.start_loading(user_id)
        return [citizen.check_text(text, user_id)["reply"]]
    if mtype == "image":
        api.start_loading(user_id)
        try:
            data, content_type = api.get_content(str(message.get("id")))
        except httpx.HTTPError as e:
            log.warning("下載截圖失敗：%s", _http_error(e))
            return [DOWNLOAD_FAIL_REPLY]
        return [citizen.check_image(data, _image_format(content_type), user_id)["reply"]]
    if mtype == "file":
        if not str(message.get("fileName") or "").lower().endswith(".txt"):
            return [FILE_TYPE_REPLY]
        if int(message.get("fileSize") or 0) > MAX_FILE_BYTES:
            return [FILE_TOO_BIG_REPLY]
        api.start_loading(user_id)
        try:
            data, _ = api.get_content(str(message.get("id")))
        except httpx.HTTPError as e:
            log.warning("下載聊天記錄檔失敗：%s", _http_error(e))
            return [DOWNLOAD_FAIL_REPLY]
        return [citizen.check_file(data, user_id)["reply"]]
    return [UNSUPPORTED_REPLY]  # 貼圖、語音、影片、位置…


def handle_event(event: dict[str, Any], api: LineAPI) -> None:
    if _already_seen(event.get("webhookEventId")):
        return
    source = event.get("source") or {}
    reply_token = event.get("replyToken")
    if source.get("type") != "user" or not reply_token:
        return
    user_id = str(source.get("userId") or "")
    if event.get("type") == "follow":  # 加好友（或解除封鎖）
        api.reply(reply_token, [citizen.WELCOME_MESSAGE])
    elif event.get("type") == "message":
        api.reply(reply_token, respond(event.get("message") or {}, user_id, api))


def handle_events(events: list[dict[str, Any]], token: str) -> None:
    api = make_api(token)
    for event in events:
        try:
            handle_event(event, api)
        except Exception:  # 一個事件出錯不能影響同一批的其他事件
            log.exception("處理 LINE 事件失敗")


# ---------------------------------------------------------------------------
# 路由（不需要 X-API-Key：靠 LINE 簽章驗證）
# ---------------------------------------------------------------------------
router = APIRouter(prefix="/line", tags=["阿嬤 LINE bot"])


@router.post(
    "/webhook",
    summary="LINE webhook",
    description="給 LINE 平台呼叫，必須帶正確的 `X-Line-Signature`，否則回 401。"
                "在 LINE Developers Console 按 Verify 會送一個沒有事件的請求，回 200 就代表通了。",
)
async def webhook(request: Request, background: BackgroundTasks) -> dict[str, bool]:
    secret = os.getenv("LINE_CHANNEL_SECRET", "").strip()
    token = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
    if not secret or not token:
        raise HTTPException(status_code=503, detail="伺服器沒有設定 LINE_CHANNEL_SECRET／LINE_CHANNEL_ACCESS_TOKEN")
    body = await request.body()
    if not verify_signature(body, request.headers.get("x-line-signature"), secret):
        raise HTTPException(status_code=401, detail="LINE 簽章不正確")
    try:
        payload = json.loads(body)
    except ValueError:
        raise HTTPException(status_code=400, detail="request body 不是 JSON")
    events = payload.get("events") if isinstance(payload, dict) else None
    if events:
        background.add_task(handle_events, events, token)
    return {"ok": True}

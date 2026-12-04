"""模擬雷神（示意），非華南正式系統（規格 S15／R9、§5.4）。

用來展示「情資怎麼被用」，不模仿雷神真實的內部運作。重點是它跟真的雷神一樣，
只透過 HTTP 呼叫我們的雷神串接 API（/api/v1/*），不直接讀情資庫：

    轉帳時   check-transfer → 同步 GET /api/v1/feed（更新預先設控候選名單）
                            → GET /api/v1/accounts/{bank_code}/{account}/risk
               在候選名單或風險「高」 → 攔阻（block），並 POST …/decision {"result": "已設控"}
               風險「中」              → 提醒（warn），引導「讓阿嬤幫你看看」
               其他                    → 放行（allow）

環境變數：
    RISK_API_BASE     我們的 API 位址（預設 http://127.0.0.1:8000）
    RAYTHEON_API_KEY  呼叫時帶的 X-API-Key（預設 demo-raytheon-key）

測試時把 `http_client` 換成 FastAPI TestClient，就不用真的開伺服器。

※ 端點刻意寫成一般 def（不是 async def）：uvicorn 會丟到 threadpool 執行，
  在裡面再用 HTTP 呼叫同一台伺服器才不會卡死自己。
"""

from __future__ import annotations

import os
import threading
from datetime import datetime
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from core import store

MOCK_LABEL = "模擬雷神（示意），非華南正式系統"
ACTION_LABELS = {"block": "攔阻", "warn": "提醒", "allow": "放行"}

router = APIRouter(prefix="/mock-raytheon", tags=["模擬雷神（示意）"])

# 測試可以直接指定：raytheon_mock.http_client = TestClient(app)
http_client: Any = None
_default_client: httpx.Client | None = None

# 預先設控候選名單（記憶體內，重開就清空，示意用）
_watchlist: dict[str, dict[str, Any]] = {}
_feed_since = "1970-01-01T00:00:00"
_last_sync: str | None = None
_state_lock = threading.Lock()


def api_base() -> str:
    return os.getenv("RISK_API_BASE", "http://127.0.0.1:8000").rstrip("/")


def _headers() -> dict[str, str]:
    return {"X-API-Key": os.getenv("RAYTHEON_API_KEY", "demo-raytheon-key")}


def get_client() -> Any:
    """回傳呼叫雷神串接 API 用的 HTTP client（httpx.Client 介面）。"""
    global _default_client
    if http_client is not None:
        return http_client
    if _default_client is None:
        _default_client = httpx.Client(base_url=api_base(), timeout=5.0)
    return _default_client


def _call(method: str, path: str, **kw: Any) -> Any:
    try:
        resp = get_client().request(method, path, headers=_headers(), **kw)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"模擬雷神連不到雷神串接 API（{api_base()}）：{e}")
    if 400 <= resp.status_code < 500 and resp.status_code not in (401, 403):
        # 查詢參數有誤（例如帳號格式不對）：原樣轉給呼叫端
        try:
            detail = resp.json().get("detail")
        except ValueError:
            detail = resp.text[:200]
        raise HTTPException(status_code=resp.status_code, detail=detail)
    if resp.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"雷神串接 API 回 {resp.status_code}：{resp.text[:200]}")
    return resp.json()


def reset_state() -> None:
    """清空候選名單與同步進度（測試／demo 重置用）。"""
    global _feed_since, _last_sync
    with _state_lock:
        _watchlist.clear()
        _feed_since = "1970-01-01T00:00:00"
        _last_sync = None


def sync_feed() -> dict[str, Any]:
    """拉增量 feed，更新預先設控候選名單：recommend_control 的帳戶加入，不再建議的移除。"""
    global _feed_since, _last_sync
    with _state_lock:
        since = _feed_since
    feed = _call("GET", "/api/v1/feed", params={"since": since})
    added, removed = [], []
    with _state_lock:
        for item in feed.get("accounts") or []:
            acc = item["account"]
            if item.get("recommend_control"):
                if acc not in _watchlist:
                    added.append(acc)
                _watchlist[acc] = {
                    "account": acc,
                    "bank_code": item.get("bank_code"),
                    "bank_name": item.get("bank_name"),
                    "handling": item.get("handling"),
                    "risk_level": item.get("risk_level"),
                    "risk_score": item.get("risk_score"),
                    "scam_types": item.get("scam_types") or [],
                    "added_at": _watchlist.get(acc, {}).get("added_at") or datetime.now().isoformat(timespec="seconds"),
                }
            elif _watchlist.pop(acc, None):
                removed.append(acc)
        _feed_since = feed.get("next_since") or since
        _last_sync = datetime.now().isoformat(timespec="seconds")
    return {"added": added, "removed": removed, "changed": feed.get("count", 0)}


class TransferIn(BaseModel):
    bank_code: str = Field(description="轉入銀行代碼（3 碼）", examples=["822"])
    account: str = Field(description="轉入帳號", examples=["99990000111111"])
    amount: int = Field(0, ge=0, description="轉帳金額（新台幣）", examples=[50000])


def _message(action: str, risk: dict[str, Any]) -> str:
    types = "、".join(risk.get("scam_types") or []) or "詐騙"
    n = risk.get("report_count", 0)
    if action == "block":
        return (f"這個帳戶疑似「{types}」的收款帳戶，已有 {n} 場對話／回報提到它。"
                "為了保護您的財產，這筆轉帳已先暫停。請不要再匯款，有疑問請聯絡行員或撥打 165。")
    if action == "warn":
        return (f"這個帳戶有可疑回報（{types}）。如果對方是網路上認識、要您投資、解除分期或配合辦案，"
                "很可能是詐騙。建議先讓阿嬤幫您看看對話再決定。")
    return "查無可疑紀錄，可以繼續轉帳。仍請確認收款人是您認識的人。"


@router.post(
    "/check-transfer",
    summary="轉帳查詢（模擬雷神）",
    description=(
        f"**{MOCK_LABEL}**。網銀轉帳示意頁按「下一步」時呼叫。\n\n"
        "流程：同步增量 feed → 透過 HTTP 查詢 `/api/v1/accounts/{bank_code}/{account}/risk` → 決定動作：\n"
        "- `block`（攔阻）：在預先設控候選名單，或風險「高」；並回傳 `已設控` 給雷神串接 API\n"
        "- `warn`（提醒）：風險「中」，引導民眾「讓阿嬤幫你看看」\n"
        "- `allow`（放行）：其他\n\n"
        "每次查詢都會寫進轉帳查詢紀錄（後台可看）。"
    ),
)
def check_transfer(body: TransferIn) -> dict[str, Any]:
    sync = sync_feed()
    risk = _call("GET", f"/api/v1/accounts/{body.bank_code}/{body.account}/risk")
    acc = risk["account"]
    with _state_lock:
        in_watchlist = acc in _watchlist

    level = risk.get("risk_level")
    if level == "高" or in_watchlist:
        action = "block"
    elif level == "中":
        action = "warn"
    else:
        action = "allow"

    decision_posted = False
    if action == "block" and risk.get("raytheon_status") != "已設控" and risk.get("review_status"):
        note = "模擬雷神：轉帳當下攔阻" + ("（預先設控候選名單）" if in_watchlist else "")
        _call("POST", f"/api/v1/accounts/{risk['bank_code']}/{acc}/decision", json={"result": "已設控", "note": note})
        decision_posted = True

    store.log_transfer_check({
        "bank_code": risk.get("bank_code"),
        "account": acc,
        "amount": body.amount,
        "risk_level": level,
        "risk_score": risk.get("risk_score", 0),
        "action": ACTION_LABELS[action],  # 規格 §5.1：攔阻／提醒／放行（後台直接顯示）
        "action_code": action,
        "in_watchlist": in_watchlist,
    })
    return {
        "action": action,
        "action_label": ACTION_LABELS[action],
        "message": _message(action, risk),
        "in_watchlist": in_watchlist,
        "decision_posted": decision_posted,
        "risk": risk,
        "feed_sync": sync,
        "mock_label": MOCK_LABEL,
    }


@router.get(
    "/watchlist",
    summary="預先設控候選名單（模擬雷神）",
    description=f"**{MOCK_LABEL}**。從增量 feed 同步的「建議設控」帳戶（只有已通過人工審核的帳戶）。",
)
def watchlist(sync: bool = True) -> dict[str, Any]:
    if sync:
        sync_feed()
    with _state_lock:
        items = sorted(_watchlist.values(), key=lambda a: a.get("risk_score") or 0, reverse=True)
        return {"count": len(items), "accounts": items, "last_sync": _last_sync, "mock_label": MOCK_LABEL}

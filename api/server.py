"""雷神串接 API（規格 S8／R8、§5.3）。

我們沒有雷神的程式碼，串接靠這份介面規格；`/docs` 是自動產生的互動式文件，可以直接給評審和華南業師試用。

    執行：.venv/bin/uvicorn api.server:app --port 8000
    同一個伺服器也提供阿嬤的 LINE webhook：POST /line/webhook（api/line_bot.py）
    驗證：每個 /api/v1/* 請求都要帶 header  X-API-Key: <RAYTHEON_API_KEY>（預設 demo-raytheon-key）
          黑客松用 API key，正式上線改用 mTLS。

※ 回傳的是銀行「第二類可疑帳戶」監控情資，不是警示帳戶（警示帳戶只能由司法警察機關通報）。
※ 所有資料皆為模擬資料。
"""

from __future__ import annotations

import csv
import hmac
import io
import json
import logging
import os
import re
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Path, Query, Security
from fastapi.responses import Response
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field

from core import risk, store
from core.grandma import bank_name, defang_url, normalize_account, normalize_bank_code
from core.phones import normalize_phone

log = logging.getLogger("api.server")

OWN_BANK_CODE = "008"  # 華南銀行
DISCLAIMER = "第二類可疑帳戶監控情資，非警示帳戶"
LEVEL_NO_DATA = "無資料"
MAX_EVIDENCE = 3
EXCERPT_CHARS = 80

DESCRIPTION = """
**Scam the Scammer** 提供給華南銀行防詐系統「雷神」的情資介面規格（黑客松示意版）。

臥底阿嬤跟詐騙集團周旋套出的收款帳戶、LINE ID、電話、網址，加上民眾透過「阿嬤」LINE bot 的回報，
彙整成**第二類可疑帳戶監控情資**，讓雷神用兩種方式導入：

| 方式 | 端點 | 適合 |
|---|---|---|
| 即時 API | `GET /api/v1/accounts/{bank_code}/{account}/risk` | 轉帳當下即時查詢，效果最好 |
| 增量 feed | `GET /api/v1/feed?since=` | 定期拉新增／變動的帳戶，更新預先設控名單 |
| 批次名單 | `GET /api/v1/export?level=高&format=csv` | 每天匯入監控名單，最容易導入 |

雷神處理後用 `POST /api/v1/accounts/{bank_code}/{account}/decision` 回傳設控結果，後台會顯示「雷神已設控」。

**驗證**：請在 header 帶 `X-API-Key`（黑客松預設 `demo-raytheon-key`，按右上角 Authorize 填入）。正式上線改用 mTLS。

`/mock-raytheon/*` 是**模擬雷神（示意），非華南正式系統**，只用來展示情資怎麼被使用，不描述雷神真實的內部運作。

> 注意：本 API 提供的是「第二類可疑帳戶」監控參考，**不是警示帳戶**（警示帳戶只能由司法警察機關通報）。所有資料皆為模擬資料。
"""

TAGS = [
    {"name": "雷神串接", "description": "給雷神呼叫的情資 API（需要 X-API-Key）"},
    {"name": "模擬雷神（示意）", "description": "模擬雷神（示意），非華南正式系統。透過 HTTP 呼叫上面的雷神串接 API。"},
    {"name": "阿嬤 LINE bot", "description": "LINE 官方帳號的 webhook（靠 LINE 簽章驗證，不用 X-API-Key）。設定見 README"},
    {"name": "系統", "description": "健康檢查"},
]

app = FastAPI(
    title="Scam the Scammer — 雷神串接 API",
    description=DESCRIPTION,
    version="1.0.0",
    openapi_tags=TAGS,
)


# ---------------------------------------------------------------------------
# 驗證：X-API-Key（/docs、/health 不需要）
# ---------------------------------------------------------------------------
_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False, description="雷神串接用的 API key")


def api_key() -> str:
    return os.getenv("RAYTHEON_API_KEY", "demo-raytheon-key")


def require_api_key(key: str | None = Security(_api_key_header)) -> str:
    """沒帶 key → 401；key 錯 → 403。用 compare_digest 比對，避免從回應時間猜出 key。"""
    if not key:
        raise HTTPException(status_code=401, detail="缺少 X-API-Key", headers={"WWW-Authenticate": "API-Key"})
    if not hmac.compare_digest(key.encode("utf-8"), api_key().encode("utf-8")):
        raise HTTPException(status_code=403, detail="X-API-Key 不正確")
    return key


# ---------------------------------------------------------------------------
# 組回應
# ---------------------------------------------------------------------------
def _clip(text: str, n: int = EXCERPT_CHARS) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= n else text[: n - 1] + "…"


def _evidence(acc: dict[str, Any], db: dict[str, Any]) -> list[dict[str, str]]:
    """詐騙方訊息裡有提到這個帳號（比對去掉空白／連字號後的數字）的片段，最多 3 則。"""
    out: list[dict[str, str]] = []
    account = acc.get("account") or ""
    for cid in acc.get("conversation_ids") or []:
        conv = db["conversations"].get(cid)
        if not conv:
            continue
        for m in conv.get("messages") or []:
            if m.get("role") != "scammer":
                continue
            if account and account in re.sub(r"\D", "", m.get("content") or ""):
                out.append({"conversation_id": cid, "ts": m.get("ts") or "", "excerpt": _clip(m.get("content") or "")})
                break  # 每場對話取一則就好
        if len(out) >= MAX_EVIDENCE:
            break
    return out


def _bank_fields(bank_code: str | None) -> dict[str, Any]:
    own = bank_code == OWN_BANK_CODE
    return {
        "bank_code": bank_code,
        "bank_name": bank_name(bank_code),
        "is_own_bank": own,
        "handling": "本行帳戶" if own else "同業照會",
    }


def account_risk(acc: dict[str, Any], db: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """一個帳戶的完整風險回應（§5.3 格式）。"""
    r = risk.assess(acc, db, now)
    return {
        **_bank_fields(acc.get("bank_code")),
        "account": acc.get("account"),
        "risk_level": r["level"],
        "risk_score": r["score"],
        "risk_reasons": r["reasons"],
        "report_count": len(acc.get("conversation_ids") or []) + len(acc.get("report_ids") or []),
        "scam_types": list(acc.get("scam_types") or []),
        "related": {
            "line_ids": list(acc.get("line_ids") or []),
            "phones": list(acc.get("phones") or []),
            "urls": [defang_url(u) for u in acc.get("urls") or []],
        },
        "first_seen": acc.get("first_seen"),
        "last_seen": acc.get("last_seen"),
        "updated_at": store.account_updated_at(acc),
        "review_status": acc.get("status") or store.STATUS_PENDING,
        "raytheon_status": acc.get("raytheon_status") or "未查詢",
        "evidence": _evidence(acc, db),
        "disclaimer": DISCLAIMER,
    }


def unknown_risk(bank_code: str | None, account: str) -> dict[str, Any]:
    """情資庫沒有這個帳號：回 200＋無資料（轉帳查詢不能因為 404 而中斷）。"""
    return {
        **_bank_fields(bank_code),
        "account": account,
        "risk_level": LEVEL_NO_DATA,
        "risk_score": 0,
        "risk_reasons": ["情資庫中沒有此帳號的回報"],
        "report_count": 0,
        "scam_types": [],
        "related": {"line_ids": [], "phones": [], "urls": []},
        "first_seen": None,
        "last_seen": None,
        "updated_at": None,
        "review_status": None,
        "raytheon_status": None,
        "evidence": [],
        "disclaimer": DISCLAIMER,
    }


def _norm_bank(bank_code: str) -> str:
    code = normalize_bank_code(bank_code)
    if not code or not re.fullmatch(r"\d{3}", code):
        raise HTTPException(status_code=422, detail=f"銀行代碼必須是 3 碼數字：{bank_code}")
    return code


def _norm_account(account: str) -> str:
    acc = normalize_account(account)
    if not acc:
        raise HTTPException(status_code=422, detail=f"帳號格式不正確（應為 10–16 碼數字）：{account}")
    return acc


def _parse_since(since: str) -> str:
    """把 since 轉成和情資庫一致的時間字串（本地時間、到秒），才能直接比大小。"""
    try:
        t = datetime.fromisoformat(since.strip().replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=422, detail=f"since 不是有效的 ISO 時間：{since}")
    if t.tzinfo is not None:
        t = t.astimezone().replace(tzinfo=None)
    return t.isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# 回應模型（讓 /docs 有欄位說明）
# ---------------------------------------------------------------------------
class Related(BaseModel):
    line_ids: list[str] = Field(description="同一詐騙方使用的 LINE ID")
    phones: list[str] = Field(description="同一詐騙方使用的電話")
    urls: list[str] = Field(description="同一詐騙方使用的網址（已去武裝，例如 hxxps://a[.]example）")


class Evidence(BaseModel):
    conversation_id: str = Field(description="臥底阿嬤對話 id")
    ts: str = Field(description="訊息時間")
    excerpt: str = Field(description="詐騙方提到這個帳號的訊息片段")


class RiskResponse(BaseModel):
    bank_code: str | None = Field(description="銀行代碼（3 碼）")
    bank_name: str = Field(description="銀行名稱")
    account: str = Field(description="帳號（已正規化，只留數字）")
    is_own_bank: bool = Field(description="是否為華南（008）帳戶")
    handling: str = Field(description="本行帳戶（走預先設控流程）／同業照會")
    risk_level: str = Field(description="高／中／低／無資料")
    risk_score: int = Field(description="0–100")
    risk_reasons: list[str] = Field(description="分數的組成原因")
    report_count: int = Field(description="臥底阿嬤對話場數＋民眾回報筆數")
    scam_types: list[str]
    related: Related
    first_seen: str | None
    last_seen: str | None
    updated_at: str | None = Field(description="最後一次有變動的時間（增量 feed 用）")
    review_status: str | None = Field(description="人工審核狀態：待審核／已列入第二類監控／已排除（誤報）")
    raytheon_status: str | None = Field(description="雷神回傳的設控結果：未查詢／已設控／不設控／已列警示")
    evidence: list[Evidence] = Field(description="證據摘要，最多 3 則")
    disclaimer: str


class FeedItem(RiskResponse):
    recommend_control: bool = Field(description="建議設控：只有已通過人工審核（已列入第二類監控）的帳戶才是 true")


class FeedResponse(BaseModel):
    since: str
    next_since: str = Field(description="下次查詢帶這個值就只會拿到之後的變動")
    count: int
    accounts: list[FeedItem]
    disclaimer: str


class DecisionIn(BaseModel):
    result: Literal["已設控", "不設控", "已列警示"] = Field(description="雷神的處理結果")
    note: str = Field("", max_length=500, description="備註，例如處理人員或規則名稱")

    model_config = {"json_schema_extra": {"examples": [{"result": "已設控", "note": "轉帳當下攔阻"}]}}


class DecisionOut(BaseModel):
    ok: bool
    account: str
    bank_code: str
    raytheon_status: str
    raytheon_updated_at: str


# ---------------------------------------------------------------------------
# 雷神串接端點
# ---------------------------------------------------------------------------
router = APIRouter(prefix="/api/v1", tags=["雷神串接"], dependencies=[Depends(require_api_key)])

BankCode = Path(description="銀行代碼，3 碼數字，例如 822（中國信託）、008（華南）", examples=["822"])
Account = Path(description="帳號，可含空白或連字號，會自動正規化", examples=["99990000111111"])


@router.get(
    "/accounts/{bank_code}/{account}/risk",
    response_model=RiskResponse,
    summary="單一帳戶風險查詢",
    description=(
        "轉帳當下（或雷神模型需要特徵時）查詢收款帳戶的風險。\n\n"
        "- 回傳風險等級（高／中／低）、分數、原因、回報次數、詐騙類型、首次／最後出現、審核狀態與證據摘要。\n"
        "- 銀行代碼 008（華南）標記為「本行帳戶」，可走預先設控流程；其他銀行為「同業照會」。\n"
        "- 情資庫沒有的帳號回 **200**、`risk_level = 無資料`、分數 0，轉帳查詢不會因 404 中斷。"
    ),
)
def get_risk(bank_code: str = BankCode, account: str = Account) -> dict[str, Any]:
    code, acc_no = _norm_bank(bank_code), _norm_account(account)
    db = store.load()
    acc = db["accounts"].get(acc_no)
    log.info("risk query bank=%s account=%s found=%s", code, acc_no, bool(acc))
    if not acc:
        return unknown_risk(code, acc_no)
    out = account_risk(acc, db)
    if not out["bank_code"]:  # 情資只有帳號沒有銀行代碼時，用查詢方給的
        out.update(_bank_fields(code))
    return out


@router.get(
    "/feed",
    response_model=FeedResponse,
    summary="增量情資 feed",
    description=(
        "回傳 `since` 之後新增或變動（新回報、審核狀態改變、雷神回傳結果）的帳戶。\n\n"
        "- 每筆附完整風險資訊。\n"
        "- `recommend_control = true` 只會出現在**已通過人工審核**（已列入第二類監控）的帳戶，雷神可據此更新預先設控名單。\n"
        "- 下次查詢請帶回應中的 `next_since`。時間精度到秒，`next_since` 那一秒的帳戶可能會再出現一次（至少送一次），請以帳號去重。"
    ),
)
def get_feed(
    since: str = Query("1970-01-01T00:00:00", description="ISO 時間，例如 2026-12-04T00:00:00", examples=["2026-12-04T00:00:00"]),
) -> dict[str, Any]:
    since_s = _parse_since(since)
    db = store.load()
    now = datetime.now()
    items = []
    for acc in db["accounts"].values():
        updated = store.account_updated_at(acc)
        # 用 >=：時間只到秒，同一秒內的變動才不會漏掉（至少送一次，雷神端以帳號去重）
        if updated and updated >= since_s:
            item = account_risk(acc, db, now)
            item["recommend_control"] = acc.get("status") == store.STATUS_MONITORED
            items.append(item)
    items.sort(key=lambda a: a["updated_at"] or "")
    next_since = max([since_s] + [a["updated_at"] for a in items if a["updated_at"]])
    log.info("feed since=%s -> %d accounts", since_s, len(items))
    return {"since": since_s, "next_since": next_since, "count": len(items), "accounts": items, "disclaimer": DISCLAIMER}


EXPORT_COLUMNS = (
    ("bank_code", "銀行代碼"), ("bank_name", "銀行名稱"), ("account", "帳號"), ("handling", "處理方式"),
    ("risk_level", "風險等級"), ("risk_score", "風險分數"), ("report_count", "回報次數"), ("scam_types", "詐騙類型"),
    ("line_ids", "LINE ID"), ("phones", "電話"), ("urls", "網址（已去武裝）"), ("first_seen", "首次出現"),
    ("last_seen", "最後出現"), ("review_status", "審核狀態"), ("raytheon_status", "雷神設控結果"),
    ("risk_reasons", "風險原因"),
)
_LEVEL_ORDER = {"高": 3, "中": 2, "低": 1}


@router.get(
    "/export",
    summary="批次名單匯出（CSV／JSON）",
    description=(
        "匯出風險等級 ≥ `level` 的帳戶名單，給偏好「每天匯入監控名單」的導入方式。\n\n"
        "- `level=高` 只匯出高風險；`level=中` 匯出中＋高；`level=低` 全部。\n"
        "- `format=csv` 為中文欄位、UTF-8 BOM（Excel 直接開不會亂碼）；`format=json` 為帳戶陣列。\n"
        "- 已排除（誤報）的帳戶分數為 0，不會出現在高／中名單。"
    ),
    responses={200: {"content": {"text/csv": {}, "application/json": {}}, "description": "名單檔"}},
)
def export(
    level: Literal["高", "中", "低"] = Query("高", description="最低風險等級"),
    format: Literal["csv", "json"] = Query("csv", description="檔案格式"),
) -> Response:
    db = store.load()
    now = datetime.now()
    rows = [account_risk(a, db, now) for a in db["accounts"].values()]
    rows = [r for r in rows if _LEVEL_ORDER.get(r["risk_level"], 0) >= _LEVEL_ORDER[level]]
    rows.sort(key=lambda r: (r["risk_score"], r["report_count"]), reverse=True)
    stamp = datetime.now().strftime("%Y%m%d")
    log.info("export level=%s format=%s -> %d rows", level, format, len(rows))
    if format == "json":
        body = json.dumps(
            {"level": level, "count": len(rows), "accounts": rows, "disclaimer": DISCLAIMER}, ensure_ascii=False
        )
        return Response(body, media_type="application/json; charset=utf-8")

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([label for _, label in EXPORT_COLUMNS])
    for r in rows:
        flat = {**r, **r["related"]}
        w.writerow(["、".join(v) if isinstance(v := flat.get(k), list) else ("" if v is None else v) for k, _ in EXPORT_COLUMNS])
    w.writerow([f"※ {DISCLAIMER}；所有資料皆為模擬資料"])
    return Response(
        "﻿" + buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=suspicious_accounts_{stamp}.csv"},
    )


@router.post(
    "/accounts/{bank_code}/{account}/decision",
    response_model=DecisionOut,
    summary="雷神回傳設控結果",
    description=(
        "雷神處理後回傳結果：`已設控`／`不設控`／`已列警示`。\n\n"
        "後台的帳戶狀態會跟著顯示（例如「雷神已設控」），並記錄時間與備註。情資庫沒有的帳號回 404。"
    ),
    responses={404: {"description": "找不到帳號"}, 422: {"description": "result 不在允許值內或帳號格式錯誤"}},
)
def post_decision(body: DecisionIn, bank_code: str = BankCode, account: str = Account) -> dict[str, Any]:
    code, acc_no = _norm_bank(bank_code), _norm_account(account)
    try:
        acc = store.set_raytheon_decision(acc_no, body.result, body.note)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"找不到帳號：{acc_no}")
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    log.info("decision bank=%s account=%s result=%s", code, acc_no, body.result)
    return {
        "ok": True,
        "account": acc_no,
        "bank_code": code,
        "raytheon_status": acc["raytheon_status"],
        "raytheon_updated_at": acc["raytheon_updated_at"],
    }


@router.get(
    "/patterns",
    summary="新型手法卡清單",
    description="新型詐騙手法卡（由對話與民眾回報聚類產生）。可用 `status` 篩選：候選／已確認／已駁回。",
)
def get_patterns(
    status: Literal["候選", "已確認", "已駁回"] | None = Query(None, description="只列出這個狀態的卡片；不帶則全部"),
) -> dict[str, Any]:
    cards = store.list_patterns()
    if status:
        cards = [c for c in cards if c.get("status") == status]
    return {"count": len(cards), "patterns": cards}


@router.get(
    "/phones/{phone}",
    summary="電話情資查詢",
    description="查詢詐騙方使用的電話：被回報次數、首次／最後出現，以及關聯帳戶的風險等級。查無資料回 `found = false`。",
)
def get_phone(phone: str = Path(description="電話，可含連字號，例如 0900-000-000", examples=["0900-000-000"])) -> dict[str, Any]:
    key = normalize_phone(phone) or phone.strip()
    digits = re.sub(r"\D", "", key)
    db = store.load()
    phones = db.get("phones") or {}
    ent = phones.get(key) or next(
        (v for k, v in phones.items() if digits and re.sub(r"\D", "", k) == digits), None
    )
    if not ent:
        return {"phone": key, "found": False, "count": 0, "report_count": 0, "accounts": [], "disclaimer": DISCLAIMER}
    now = datetime.now()
    accounts = []
    for a in ent.get("accounts") or []:
        acc = db["accounts"].get(a)
        if acc:
            r = risk.assess(acc, db, now)
            accounts.append({**_bank_fields(acc.get("bank_code")), "account": a, "risk_level": r["level"],
                             "risk_score": r["score"], "review_status": acc.get("status")})
    return {
        "phone": ent.get("phone") or key,
        "found": True,
        "count": ent.get("count", 0),
        "report_count": len(ent.get("conversation_ids") or []) + len(ent.get("report_ids") or []),
        "first_seen": ent.get("first_seen"),
        "last_seen": ent.get("last_seen"),
        "accounts": accounts,
        "disclaimer": DISCLAIMER,
    }


app.include_router(router)


@app.get("/health", tags=["系統"], summary="健康檢查", description="不需要 API key。回傳情資庫的帳戶數。")
def health() -> dict[str, Any]:
    return {"ok": True, "accounts": len(store.load()["accounts"]), "time": datetime.now().isoformat(timespec="seconds")}


# 模擬雷神（示意）：放最後 import，避免循環引用
from api.raytheon_mock import router as mock_router  # noqa: E402

app.include_router(mock_router)

# 阿嬤的 LINE webhook（民眾端，S13）
from api.line_bot import router as line_router  # noqa: E402

app.include_router(line_router)

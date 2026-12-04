"""風險評分（規格 S6／R6、§5.2）。

    decoy    = 臥底阿嬤對話數 × 20 ＋（涉及的誘餌帳號數 − 1）× 15
    public   = min(30, 獨立民眾數 × 5)            同一個 user_hash 只算一次
    link     = 共用 LINE ID／電話／網址的其他帳戶中有已列入監控者 → +25
    recency  = 最後出現 ≤ 3 天 ×1.0、≤ 14 天 ×0.8、更久 ×0.5
    score    = min(100, (decoy + public + link) × recency)
    等級      高 ≥ 70｜中 40–69｜低 < 40
    上限      沒有臥底阿嬤對話也沒有 link 的帳戶最高只到「中」（69）→ 單靠民眾回報不會變成高
    覆寫      已排除 → 0；已列入監控 → 至少 70

模擬器（simulator/）產生的對話：正式上線不該計分，但黑客松的資料全是模擬的，
所以預設計入並在原因裡註明；設 RISK_INCLUDE_SIMULATOR=0 可排除。
"""

from __future__ import annotations

import os
from datetime import datetime
from typing import Any

from core import store

LEVEL_HIGH, LEVEL_MID, LEVEL_LOW = "高", "中", "低"
HIGH_MIN, MID_MIN = 70, 40
CAP_WITHOUT_DECOY = 69


def include_simulator() -> bool:
    return os.getenv("RISK_INCLUDE_SIMULATOR", "1").strip() != "0"


def level_of(score: int) -> str:
    return LEVEL_HIGH if score >= HIGH_MIN else LEVEL_MID if score >= MID_MIN else LEVEL_LOW


def _parse(ts: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(ts) if ts else None
    except ValueError:
        return None


def _recency(last_seen: str | None, now: datetime) -> float:
    t = _parse(last_seen)
    if t is None:
        return 0.5
    days = (now - t).total_seconds() / 86400
    return 1.0 if days <= 3 else 0.8 if days <= 14 else 0.5


def _decoy_id(conv: dict[str, Any]) -> str:
    if conv.get("decoy_id"):
        return conv["decoy_id"]
    return "模擬誘餌" if conv.get("origin") == store.ORIGIN_SIMULATOR else "誘餌帳號 A"


def _linked_monitored(acc: dict[str, Any], db: dict[str, Any]) -> list[str]:
    """共用 LINE ID／電話／網址、且已列入監控的其他帳戶。"""
    out: list[str] = []
    me = acc.get("account")
    for bucket, values, keyfn in (
        ("line_ids", acc.get("line_ids") or [], str.lower),
        ("urls", acc.get("urls") or [], str.lower),
        ("phones", acc.get("phones") or [], str),
    ):
        for v in values:
            for other in (db.get(bucket, {}).get(keyfn(v)) or {}).get("accounts") or []:
                if other and other != me and db["accounts"].get(other, {}).get("status") == store.STATUS_MONITORED:
                    if other not in out:
                        out.append(other)
    return out


def assess(acc: dict[str, Any], db: dict[str, Any] | None = None, now: datetime | None = None) -> dict[str, Any]:
    """算一個帳戶的風險。回傳 {score, level, reasons, decoy_conversations, decoys, public_reporters, linked}。"""
    db = db if db is not None else store.load()
    now = now or datetime.now()
    sim_ok = include_simulator()

    convs = [db["conversations"].get(cid) for cid in acc.get("conversation_ids") or []]
    convs = [c for c in convs if c and (sim_ok or c.get("origin") != store.ORIGIN_SIMULATOR)]
    n_conv = len(convs)
    decoys = sorted({_decoy_id(c) for c in convs})
    n_sim = sum(1 for c in convs if c.get("origin") == store.ORIGIN_SIMULATOR)

    reports = [db.get("reports", {}).get(rid) for rid in acc.get("report_ids") or []]
    reporters = {r.get("user_hash") for r in reports if r}
    n_public = len(reporters)

    linked = _linked_monitored(acc, db)

    decoy_pts = n_conv * 20 + max(0, len(decoys) - 1) * 15 if n_conv else 0
    public_pts = min(30, n_public * 5)
    link_pts = 25 if linked else 0
    recency = _recency(acc.get("last_seen"), now)
    score = int(round(min(100, (decoy_pts + public_pts + link_pts) * recency)))

    reasons: list[str] = []
    if n_conv:
        sim_note = f"（其中 {n_sim} 場為模擬對打）" if n_sim else ""
        reasons.append(f"{n_conv} 場臥底阿嬤對話、{len(decoys)} 個誘餌帳號{sim_note}")
    if n_public:
        reasons.append(f"{n_public} 位民眾回報")
    if linked:
        reasons.append("共用 LINE ID／電話／網址的帳戶已列入監控：" + "、".join(linked))
    if recency < 1.0:
        reasons.append(f"最近沒有新回報（時間權重 ×{recency}）")

    if not n_conv and not linked and score > CAP_WITHOUT_DECOY:
        score = CAP_WITHOUT_DECOY
        reasons.append("只有民眾回報、沒有臥底阿嬤印證，最高只到「中」")

    status = acc.get("status")
    if status == store.STATUS_DISMISSED:
        score = 0
        reasons = ["審核員已排除（誤報）"]
    elif status == store.STATUS_MONITORED and score < HIGH_MIN:
        score = HIGH_MIN
        reasons.append("審核員已列入第二類監控")

    if not reasons:
        reasons.append("尚無足夠回報")
    return {
        "score": score,
        "level": level_of(score),
        "reasons": reasons,
        "decoy_conversations": n_conv,
        "decoys": decoys,
        "public_reporters": n_public,
        "linked": linked,
    }


def accounts_with_risk(db: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """所有帳戶加上 risk 欄位，依（風險分數、被回報場數、最後出現）由高到低排序。"""
    db = db if db is not None else store.load()
    now = datetime.now()
    out = [{**acc, "risk": assess(acc, db, now)} for acc in db["accounts"].values()]
    out.sort(key=lambda a: (a["risk"]["score"], a.get("count", 0), a.get("last_seen", "")), reverse=True)
    return out

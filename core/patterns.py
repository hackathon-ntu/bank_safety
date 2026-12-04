"""新型詐騙手法偵測（規格 S9／R11、§5.5，黑客松簡化版）。

流程：
  candidates()  從臥底阿嬤對話（詐騙方說的話）與民眾回報（去識別化後的文字）挑出「候選新手法」：
                看起來是詐騙（judge is_scam 或 risk ≥ 40），但詐騙類型是「其他詐騙」或不在固定類型裡
  analyze()     候選數 ≥ min_cluster 才分析：一次 Bedrock 呼叫，請模型把相似的候選聚成一群並命名
                MOCK 模式或 Bedrock 失敗 → 改用關鍵字＋話術標籤的 Jaccard 相似度聚類（不需要模型）
                同一群少於 min_cluster 筆就不出卡
  analyze_and_save()  分析完寫進情資庫（store.save_patterns；已確認／已駁回的卡保留原狀態）

簡化：還沒做 R11.1 的逐場「手法摘要」與 R11.3 的 7 天時間窗，候選直接用原文與話術標籤。
※ 所有資料皆為模擬資料。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime
from typing import Any

from core import bedrock, store
from core.judge import SCAM_TYPES
from core.phones import extract_phones

logger = logging.getLogger(__name__)

NOVEL_TYPE = "其他詐騙"
RISK_MIN = 40            # judge 沒說是詐騙時，風險分數至少這麼高才算「看起來像詐騙」
MAX_TEXT_CHARS = 600     # 每筆候選保留的文字長度
PROMPT_TEXT_CHARS = 300  # 送進模型時每筆再截短一點，控制 token
JACCARD_MIN = 0.5        # MOCK／備援聚類：特徵 Jaccard 相似度門檻（§5.5）
KIND_CONV = "對話"
KIND_REPORT = "民眾回報"

# MOCK／備援聚類用的關鍵字表：固定詐騙類型（core/judge.py TYPE_KEYWORDS）比較少涵蓋的新興用語
NOVEL_KEYWORDS = (
    "AI", "人工智慧", "量化", "機器人", "代操", "跟單", "NFT", "元宇宙", "礦機", "挖礦",
    "包裹", "海關", "關稅", "物流", "簽收", "快遞", "超商取貨",
    "退稅", "退費", "補助", "普發", "津貼", "政府補助", "電子發票", "中獎", "抽獎", "獎金",
    "電費", "水費", "停電", "斷水", "瓦斯", "ETC", "通行費", "罰單", "欠費", "繳費",
    "健保", "藥物", "保險", "理賠", "醫院",
    "直播", "打賞", "刷單", "任務", "點讚", "按讚", "代收", "代付", "包裝", "家庭代工",
    "貸款", "信貸", "免審", "額度", "解凍", "保證金", "遊戲點數", "點數卡", "禮物卡",
    "QR", "掃碼", "條碼", "租屋", "訂金", "演唱會", "門票", "機票", "訂房",
    "驗證", "認證", "實名", "人臉", "視訊", "簡訊", "連結",
)

SYSTEM_PROMPT = """你是台灣銀行反詐騙中心的資深分析師，專門找出「新型詐騙手法」。
以下是一批固定詐騙類型（假投資、假網拍、假檢警、解除分期付款、假交友、假冒親友、假求職）無法歸類的可疑案例，
來源是臥底 AI 阿嬤與詐騙方的對話，以及民眾回報（個資已去識別化）。

請把「手法相似」（開場藉口、取信方式、施壓方式、收款方式相近）的案例分成同一群，每一群就是一種新型手法。
- 每一群至少要有 {min_cluster} 筆案例；湊不到的案例不要硬塞，直接略過。
- 同一筆案例只能出現在一群。member_ids 只能用輸入裡出現過的 id。
- name：10 字以內的手法名稱，例如「假 ETC 欠費簡訊」。
- summary：80 字以內，說明這個手法怎麼騙。
- keywords：3–6 個能用來偵測這個手法的關鍵字。
- suggested_rule：一句給銀行防詐系統「雷神」的偵測規則建議。

只輸出一個 JSON 物件，不要加任何說明文字或 ``` 圍欄，格式：
{{"patterns":[{{"name":"…","summary":"…","keywords":["…"],"member_ids":["…"],"suggested_rule":"…"}}]}}
沒有任何群組成立時輸出 {{"patterns":[]}}。"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _rules_cover(text: str) -> bool:
    """固定的關鍵字規則認得出這是哪一種已知詐騙。"""
    from core.judge import rule_based_judge  # 延後 import，避免循環
    rule_type = rule_based_judge(text).get("scam_type") if text.strip() else None
    return bool(rule_type) and rule_type in SCAM_TYPES and rule_type not in (NOVEL_TYPE, "非詐騙")


def _is_novel(judge: dict[str, Any] | None, scam_type: str | None, text: str = "") -> bool:
    """看起來是詐騙，但固定詐騙類型涵蓋不到。

    兩種情況都算：
    1. 判斷結果本身就是「其他詐騙」或未知類型
    2. AI 把它歸到某個已知類型（AI 傾向挑最接近的），但固定關鍵字規則認不出來
       → 代表這是規則還沒收錄的新講法，值得分析師看
    """
    judge = judge or {}
    try:
        risk = int(judge.get("risk") or 0)
    except (TypeError, ValueError):
        risk = 0
    looks_scam = bool(judge.get("is_scam")) or risk >= RISK_MIN
    if not looks_scam or scam_type == "非詐騙":
        return False
    novel_type = not scam_type or scam_type == NOVEL_TYPE or scam_type not in SCAM_TYPES
    return novel_type or (bool(text) and not _rules_cover(text))


def candidates(db: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """候選新手法（對話＋民眾回報），依時間由舊到新。"""
    db = db if db is not None else store.load()
    out: list[dict[str, Any]] = []

    for cid, conv in (db.get("conversations") or {}).items():
        judge = conv.get("judge") or {}
        intel = conv.get("intel") or {}
        scam_type = judge.get("scam_type") or intel.get("scam_type")
        text = store.scammer_text(conv).strip()
        if not text or not _is_novel(judge, scam_type, text):
            continue
        out.append({
            "id": cid,
            "kind": KIND_CONV,
            "text": text[:MAX_TEXT_CHARS],
            "scam_type": scam_type or "",
            "tactics": list(intel.get("tactics") or []),
            "accounts": [intel["account"]] if intel.get("account") else [],
            "line_ids": [intel["line_id"]] if intel.get("line_id") else [],
            "phones": extract_phones(text),
            "created_at": conv.get("created_at") or "",
        })

    for rid, rep in (db.get("reports") or {}).items():
        judge = rep.get("judge") or {}
        intel = rep.get("intel") or {}
        scam_type = judge.get("scam_type") or intel.get("scam_type")
        text = (rep.get("redacted_text") or "").strip()
        if not text or not _is_novel(judge, scam_type, text):
            continue
        out.append({
            "id": rid,
            "kind": KIND_REPORT,
            "text": text[:MAX_TEXT_CHARS],
            "scam_type": scam_type or "",
            "tactics": list(intel.get("tactics") or []),
            "accounts": [intel["account"]] if intel.get("account") else [],
            "line_ids": [intel["line_id"]] if intel.get("line_id") else [],
            "phones": list(rep.get("phones") or []),
            "created_at": rep.get("created_at") or "",
        })

    out.sort(key=lambda c: (c["created_at"], c["id"]))
    return out


# ---------------------------------------------------------------------------
# MOCK／備援：關鍵字＋話術標籤的 Jaccard 聚類
# ---------------------------------------------------------------------------
def _keywords_of(text: str) -> list[str]:
    lowered = text.lower()
    out = []
    for k in NOVEL_KEYWORDS:
        if k.isascii():  # 英文關鍵字前後不能接英文字母（AI 不能命中 email）
            if re.search(rf"(?<![a-z]){re.escape(k.lower())}(?![a-z])", lowered):
                out.append(k)
        elif k in text:
            out.append(k)
    return out


def _features(c: dict[str, Any]) -> set[str]:
    """有新興關鍵字就只用關鍵字（比較能區分手法）；沒有才用話術標籤。"""
    kws = set(_keywords_of(c["text"]))
    return kws if kws else {f"#{t}" for t in c.get("tactics") or []}


def _jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def rule_groups(cands: list[dict[str, Any]], min_cluster: int = 3) -> list[dict[str, Any]]:
    """單一連結聚類（相似度 ≥ JACCARD_MIN 就連起來），輸出和 LLM 一樣格式的群組。結果是確定的。"""
    feats = [_features(c) for c in cands]
    parent = list(range(len(cands)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(cands)):
        for j in range(i + 1, len(cands)):
            if _jaccard(feats[i], feats[j]) >= JACCARD_MIN:
                parent[find(j)] = find(i)

    clusters: dict[int, list[int]] = {}
    for i in range(len(cands)):
        clusters.setdefault(find(i), []).append(i)

    groups = []
    for members in clusters.values():
        if len(members) < min_cluster:
            continue
        counts: dict[str, int] = {}
        for i in members:
            for f in feats[i]:
                counts[f] = counts.get(f, 0) + 1
        ranked = sorted(counts, key=lambda f: (-counts[f], f))
        keywords = [f.lstrip("#") for f in ranked[:5]]
        top = keywords[:2] or ["未知"]
        n_conv = sum(1 for i in members if cands[i]["kind"] == KIND_CONV)
        n_rep = len(members) - n_conv
        groups.append({
            "name": f"新型手法：{'＋'.join(top)}",
            "summary": (
                f"{len(members)} 筆案例（臥底對話 {n_conv}、民眾回報 {n_rep}）反覆出現"
                f"「{'」「'.join(keywords[:3])}」，固定詐騙類型無法涵蓋，建議分析師確認是否為新手法。"
            ),
            "keywords": keywords,
            "member_ids": [cands[i]["id"] for i in members],
            "suggested_rule": (
                f"訊息或轉帳附言出現「{'」「'.join(top)}」，且收款帳戶近期被回報或為新開戶時，"
                "雷神提高風險分數並跳出提醒。"
            ),
        })
    return groups


# ---------------------------------------------------------------------------
# 分析
# ---------------------------------------------------------------------------
def _pattern_id(member_ids: list[str]) -> str:
    return "pat-" + hashlib.sha1("|".join(sorted(member_ids)).encode("utf-8")).hexdigest()[:10]


def _union(cands: list[dict[str, Any]], key: str) -> list[str]:
    out: list[str] = []
    for c in cands:
        for v in c.get(key) or []:
            if v and v not in out:
                out.append(v)
    return out


def _str_list(v: Any) -> list[str]:
    if isinstance(v, str):
        v = [v]
    return [str(x).strip() for x in v or [] if str(x).strip()] if isinstance(v, list) else []


def _build_cards(groups: list[dict[str, Any]], cands: list[dict[str, Any]], min_cluster: int) -> list[dict[str, Any]]:
    by_id = {c["id"]: c for c in cands}
    used: set[str] = set()
    cards = []
    now = _now()
    for g in groups:
        if not isinstance(g, dict):
            continue
        ids = [i for i in dict.fromkeys(_str_list(g.get("member_ids"))) if i in by_id and i not in used]
        if len(ids) < min_cluster:
            continue
        used.update(ids)
        members = [by_id[i] for i in ids]
        times = sorted(m["created_at"] for m in members if m["created_at"])
        cards.append({
            "id": _pattern_id(ids),
            "name": str(g.get("name") or "未命名新手法").strip()[:40],
            "summary": str(g.get("summary") or "").strip()[:300],
            "keywords": _str_list(g.get("keywords"))[:8],
            "member_ids": ids,
            "conversation_ids": [m["id"] for m in members if m["kind"] == KIND_CONV],
            "report_ids": [m["id"] for m in members if m["kind"] == KIND_REPORT],
            "excerpts": [m["text"][:120] for m in members[:2]],
            "accounts": _union(members, "accounts"),
            "line_ids": _union(members, "line_ids"),
            "phones": _union(members, "phones"),
            "first_seen": times[0] if times else now,
            "last_seen": times[-1] if times else now,
            "suggested_rule": str(g.get("suggested_rule") or "").strip()[:300],
            "status": store.PATTERN_CANDIDATE,
            "created_at": now,
        })
    return cards


def analyze(db: dict[str, Any] | None = None, min_cluster: int = 3) -> list[dict[str, Any]]:
    """把候選新手法聚類成新型手法卡（不存檔）。候選不足 min_cluster 筆回傳 []。"""
    cands = candidates(db)
    if len(cands) < min_cluster:
        return []
    fallback = rule_groups(cands, min_cluster)
    payload = [
        {"id": c["id"], "kind": c["kind"], "tactics": c["tactics"], "text": c["text"][:PROMPT_TEXT_CHARS]}
        for c in cands
    ]
    try:
        obj = bedrock.converse_json(
            SYSTEM_PROMPT.format(min_cluster=min_cluster),
            [{"role": "user", "content": "候選案例：\n" + json.dumps(payload, ensure_ascii=False)}],
            mock_text=json.dumps({"patterns": fallback}, ensure_ascii=False),
        )
        groups = obj.get("patterns")
        if not isinstance(groups, list):
            raise bedrock.LLMError(f"回傳格式不對：{str(obj)[:200]}")
    except bedrock.LLMError as e:
        logger.warning("新型手法分析改用關鍵字聚類：%s", e)
        groups = fallback
    return _build_cards(groups, cands, min_cluster)


def analyze_and_save(db: dict[str, Any] | None = None, min_cluster: int = 3) -> list[dict[str, Any]]:
    cards = analyze(db, min_cluster)
    if cards:
        store.save_patterns(cards)
    return cards

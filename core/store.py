"""情資存取：讀寫 data/intel.json（路徑可用環境變數 INTEL_PATH 改）。

檔案結構：
{
  "version": 1,
  "conversations": { 對話id: {id, created_at, updated_at, status, judge, messages:[...], intel:{...}} },
  "accounts":      { 帳號: {account, bank_code, bank_name, account_names, count, conversation_ids,
                            first_seen, last_seen, scam_types, tactics, line_ids, urls, status, status_updated_at,
                            （曾被排除又被再次回報才有）reopened_at, reopened_by, dismissed_at} },
  "line_ids":      { line_id: {line_id, count, conversation_ids, first_seen, last_seen, accounts} },
  "urls":          { url:     {url, count, conversation_ids, first_seen, last_seen, accounts} }
}

計數規則：同一個帳號出現在「不同對話」才 +1，並記下對話 id（conversation_ids）。
同一場對話每回合都會存檔，但不會重複計數，所以 count = 被幾場對話回報過。

重新開啟：帳戶被審核人員「排除（誤報）」之後，又被「另一場對話」回報，狀態會自動回到待審核，
並記下 reopened_at（何時）、reopened_by（哪一場對話）、dismissed_at（原本何時被排除）。
已列入第二類監控的帳戶不會被降級；同一場對話重複存檔也不會觸發。

空對話：沒有任何訊息的對話不會寫進檔案（第一則訊息出現才存檔）；舊檔裡的空對話讀取時會略過。

同時寫入：所有「讀 → 改 → 寫」都包在跨行程的檔案鎖裡（鎖在 intel.json 旁邊的 intel.json.lock），
Streamlit 和 simulator/run_eval.py --save 同時寫同一個檔也不會互相蓋掉。

※ 這是銀行「第二類可疑帳戶」的監控情資，不是警示帳戶（警示帳戶只能由司法警察機關通報）。
※ 所有資料皆為模擬資料。
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

try:  # POSIX（macOS / Linux）
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]
    import msvcrt

from core.bedrock import PROJECT_ROOT
from core.grandma import bank_name, empty_intel, normalize_account, normalize_bank_code

# 帳戶審核狀態（銀行後台使用）
STATUS_PENDING = "待審核"
STATUS_MONITORED = "已列入第二類監控"
STATUS_DISMISSED = "已排除（誤報）"
ACCOUNT_STATUSES = (STATUS_PENDING, STATUS_MONITORED, STATUS_DISMISSED)

# 對話狀態
CONV_ACTIVE = "進行中"
CONV_CLOSED = "已結束"

_lock = threading.RLock()  # 同一個 Streamlit 行程裡多個 session 同時寫檔時排隊

# 跨行程檔案鎖（Streamlit 與 simulator/run_eval.py 是不同行程，RLock 管不到）
LOCK_TIMEOUT_SEC = 30.0   # 等這麼久還拿不到鎖就丟 TimeoutError（正常一次寫入只要幾毫秒）
_LOCK_POLL_SEC = 0.02
_file_lock_depth = 0      # 只在持有 _lock 時讀寫；讓巢狀的 _write_lock() 不會自己卡住自己


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def data_path() -> Path:
    p = Path(os.getenv("INTEL_PATH", "").strip() or "data/intel.json")
    return p if p.is_absolute() else PROJECT_ROOT / p


def lock_path() -> Path:
    """檔案鎖的位置：情資檔旁邊的 <檔名>.lock（只當鎖用，內容是空的，不會被刪除）。"""
    p = data_path()
    return p.with_name(p.name + ".lock")


def _try_lock_fd(fd: int) -> bool:
    """不等待地試著鎖住檔案；已被其他行程鎖住回傳 False。"""
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:  # Windows：鎖住檔案的第 1 個位元組（可以鎖在檔尾之後，所以空檔也行）
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        return True
    except OSError:
        return False


def _unlock_fd(fd: int) -> None:
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_UN)
    else:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)


@contextlib.contextmanager
def _write_lock() -> Iterator[None]:
    """「讀 → 改 → 寫」整段要包在這裡面：先拿行程內的 RLock，再拿跨行程的檔案鎖。

    行程當掉時作業系統會自動放掉檔案鎖，不會留下死鎖；.lock 檔本身留著不刪（刪了反而會有競爭）。
    """
    global _file_lock_depth
    with _lock:
        if _file_lock_depth > 0:  # 這個執行緒已經持有檔案鎖（巢狀呼叫）
            _file_lock_depth += 1
            try:
                yield
            finally:
                _file_lock_depth -= 1
            return
        lp = lock_path()
        lp.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(lp, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            deadline = time.monotonic() + LOCK_TIMEOUT_SEC
            while not _try_lock_fd(fd):
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"等了 {LOCK_TIMEOUT_SEC:.0f} 秒仍無法鎖定情資檔：{lp}（是否有其他程式卡住？）")
                time.sleep(_LOCK_POLL_SEC)
            _file_lock_depth = 1
            try:
                yield
            finally:
                _file_lock_depth = 0
                _unlock_fd(fd)
        finally:
            os.close(fd)


def has_messages(conv: dict[str, Any] | None) -> bool:
    """這場對話有沒有任何訊息。空對話不存檔、不計入場數。"""
    return bool(conv and conv.get("messages"))


def _empty_db() -> dict[str, Any]:
    return {"version": 1, "conversations": {}, "accounts": {}, "line_ids": {}, "urls": {}}


def load() -> dict[str, Any]:
    """讀整個資料檔；檔案不存在回傳空資料。檔案壞掉會先備份再回傳空資料。

    舊版會把「還沒有任何訊息」的對話也存檔；這裡讀到就略過（不計入場數、不顯示），
    下次有人寫檔時它們自然會從檔案裡消失。
    """
    with _lock:
        p = data_path()
        if not p.exists():
            return _empty_db()
        try:
            db = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            backup = p.with_name(f"{p.name}.corrupt-{datetime.now():%Y%m%d%H%M%S}")
            p.rename(backup)
            return _empty_db()
        for k, v in _empty_db().items():
            db.setdefault(k, v)
        if isinstance(db["conversations"], dict):
            db["conversations"] = {cid: c for cid, c in db["conversations"].items() if has_messages(c)}
        return db


def _save(db: dict[str, Any]) -> None:
    """原子寫入：先寫暫存檔再取代，避免寫到一半當掉留下壞檔。"""
    p = data_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=p.name + ".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(db, f, ensure_ascii=False, indent=2)
        for i in range(5):  # Windows 上目標檔被其他程式開著時 os.replace 會失敗，稍等重試
            try:
                os.replace(tmp, p)
                return
            except PermissionError:
                if i == 4:
                    raise
                time.sleep(0.1 * (i + 1))
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _add_unique(lst: list, value: Any) -> None:
    if value and value not in lst:
        lst.append(value)


def _touch(
    bucket: dict[str, Any], key: str, conv_id: str, now: str, defaults: dict[str, Any]
) -> tuple[dict[str, Any], bool]:
    """取得（或新建）一筆實體；這場對話第一次提到它時次數 +1。

    回傳 (實體, 是否為「既有實體被另一場對話再次回報」)。
    """
    entity = bucket.get(key)
    existed = entity is not None
    if entity is None:
        entity = {**defaults, "count": 0, "conversation_ids": [], "first_seen": now, "last_seen": now}
        bucket[key] = entity
    new_report = conv_id not in entity["conversation_ids"]
    if new_report:
        entity["conversation_ids"].append(conv_id)
        entity["count"] += 1
    entity["last_seen"] = now
    return entity, existed and new_report


def _register_intel(db: dict[str, Any], conv_id: str, intel: dict[str, Any], now: str) -> None:
    account = normalize_account(intel.get("account"))
    bank_code = normalize_bank_code(intel.get("bank_code"))
    line_id = (intel.get("line_id") or "").strip()
    url = (intel.get("url") or "").strip()

    if account:
        acc, reported_again = _touch(db["accounts"], account, conv_id, now, {
            "account": account, "bank_code": None, "bank_name": "", "account_names": [],
            "scam_types": [], "tactics": [], "line_ids": [], "urls": [],
            "status": STATUS_PENDING, "status_updated_at": None,
        })
        # 已排除（誤報）的帳戶又被「另一場對話」回報 → 回到待審核，並留下紀錄給審核人員看。
        # 只處理已排除：已列入第二類監控的不降級；同一場對話重複存檔 reported_again 是 False。
        if reported_again and acc.get("status") == STATUS_DISMISSED:
            acc["dismissed_at"] = acc.get("status_updated_at")
            acc["status"] = STATUS_PENDING
            acc["status_updated_at"] = now
            acc["reopened_at"] = now
            acc["reopened_by"] = conv_id
        if bank_code:
            acc["bank_code"], acc["bank_name"] = bank_code, bank_name(bank_code)
        _add_unique(acc["account_names"], intel.get("account_name"))
        _add_unique(acc["scam_types"], intel.get("scam_type"))
        for t in intel.get("tactics") or []:
            _add_unique(acc["tactics"], t)
        _add_unique(acc["line_ids"], line_id)
        _add_unique(acc["urls"], url)

    if line_id:
        ent, _ = _touch(db["line_ids"], line_id.lower(), conv_id, now, {"line_id": line_id, "accounts": []})
        _add_unique(ent["accounts"], account)
    if url:
        ent, _ = _touch(db["urls"], url.lower(), conv_id, now, {"url": url, "accounts": []})
        _add_unique(ent["accounts"], account)


# ---------------------------------------------------------------------------
# 對話
# ---------------------------------------------------------------------------
ORIGIN_MANUAL = "manual"        # 真人扮詐騙方（阿嬤對話頁）
ORIGIN_SIMULATOR = "simulator"  # simulator/run_eval.py 自動對打


def new_conversation(
    first_message: str | None = None,
    judge: dict[str, Any] | None = None,
    origin: str = ORIGIN_MANUAL,
) -> dict[str, Any]:
    """建立一場新對話。first_message 是使用者轉貼的詐騙訊息（算詐騙方第一句）。

    有 first_message 才會立刻存檔；沒有訊息的空對話只存在記憶體裡，
    等第一則訊息出現、呼叫 save_conversation() 時才寫進檔案（避免空對話灌水「對話場數」）。
    """
    now = _now()
    conv = {
        "id": f"conv-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}",
        "created_at": now,
        "updated_at": now,
        "status": CONV_ACTIVE,
        "origin": origin,
        "judge": judge,
        "messages": [],
        "intel": empty_intel(),
    }
    if first_message and first_message.strip():
        conv["messages"].append({"role": "scammer", "content": first_message.strip(), "ts": now})
    save_conversation(conv)
    return conv


def save_conversation(conv: dict[str, Any]) -> None:
    """寫入（或更新）一場對話，並把 conv["intel"] 登記到帳號 / LINE ID / 網址清單。

    每回合呼叫一次即可；同一場對話重複存檔不會重複計數。
    還沒有任何訊息的對話不會寫入（直接略過）。
    """
    if not has_messages(conv):
        return
    with _write_lock():
        now = _now()
        db = load()
        conv["updated_at"] = now
        db["conversations"][conv["id"]] = conv
        _register_intel(db, conv["id"], conv.get("intel") or {}, now)
        _save(db)


def get_conversation(conv_id: str) -> dict[str, Any] | None:
    return load()["conversations"].get(conv_id)


def list_conversations() -> list[dict[str, Any]]:
    """所有有訊息的對話，最近更新的在前（空對話不會出現）。"""
    convs = list(load()["conversations"].values())
    return sorted(convs, key=lambda c: c.get("updated_at", ""), reverse=True)


# ---------------------------------------------------------------------------
# 情資查詢（銀行後台用）
# ---------------------------------------------------------------------------
def _sorted_entities(kind: str) -> list[dict[str, Any]]:
    items = list(load()[kind].values())
    return sorted(items, key=lambda e: (e.get("count", 0), e.get("last_seen", "")), reverse=True)


def list_accounts() -> list[dict[str, Any]]:
    """可疑帳戶清單，依出現次數多到少排序。"""
    return _sorted_entities("accounts")


def list_line_ids() -> list[dict[str, Any]]:
    return _sorted_entities("line_ids")


def list_urls() -> list[dict[str, Any]]:
    return _sorted_entities("urls")


def set_account_status(account: str, status: str) -> None:
    """更新帳戶審核狀態，例如銀行後台按「列入第二類監控」。"""
    if status not in ACCOUNT_STATUSES:
        raise ValueError(f"未知的狀態：{status}（可用：{ACCOUNT_STATUSES}）")
    with _write_lock():
        db = load()
        key = normalize_account(account)
        if not key or key not in db["accounts"]:
            raise KeyError(f"找不到帳號：{account}")
        db["accounts"][key]["status"] = status
        db["accounts"][key]["status_updated_at"] = _now()
        _save(db)


def reset() -> None:
    """清空所有情資（demo 前重置用）。"""
    with _write_lock():
        _save(_empty_db())


DEMO_PATH = PROJECT_ROOT / "data" / "demo_intel.json"


def import_from(path: str | Path = DEMO_PATH) -> None:
    """用另一個情資檔（例如 data/demo_intel.json）覆蓋目前的資料。格式不對會丟 ValueError，原資料不動。"""
    with _write_lock():
        try:
            db = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            raise ValueError(f"無法讀取情資檔 {path}：{e}") from e
        if not isinstance(db, dict) or not all(isinstance(db.get(k), dict) for k in _empty_db() if k != "version"):
            raise ValueError(f"{path} 不是有效的情資檔")
        _save(db)

"""電話號碼情資：從詐騙方的訊息抽出手機、市話、0800 號碼。

刻意獨立成一個模組，不改 core/grandma.py 的帳號抽取規則：
那邊用電話格式「排除不是帳號的數字」，這裡另外把電話「保留下來」當情資，兩者互不影響。
"""

from __future__ import annotations

import re
import unicodedata

# 手機：09 開頭 10 碼，可用空白或連字號分段
_MOBILE_RE = re.compile(r"(?<![\d\-])09\d{2}[\- ]?\d{3}[\- ]?\d{3}(?![\d\-])")
# 0800／0809 免付費電話
_TOLL_FREE_RE = re.compile(r"(?<![\d\-])0[89]0[09][\- ]?\d{3}[\- ]?\d{3}(?![\d\-])")
# 市話：一定要有分隔（02-2345-6789、(02)2345-6789、04 2345 6789），避免把帳號當成電話
_LANDLINE_RE = re.compile(r"(?<![\d\-])(?:\(0\d{1,2}\)\s?|0\d{1,2}[\- ])\d{3,4}[\- ]?\d{4}(?![\d\-])")
# 前面接這些字代表後面的數字是帳號或編號，不是電話
_NOT_PHONE_BEFORE = ("帳號", "帳戶", "戶頭", "匯到", "匯入", "轉到", "轉入", "卡號", "訂單", "編號", "單號")


def normalize_phone(raw: str | None) -> str | None:
    """去掉分隔符號，只留數字；不像台灣電話的回傳 None。"""
    if not raw:
        return None
    digits = re.sub(r"\D", "", unicodedata.normalize("NFKC", str(raw)))
    if re.fullmatch(r"09\d{8}", digits) or re.fullmatch(r"0[89]0[09]\d{6}", digits):
        return digits
    if re.fullmatch(r"0[2-8]\d{7,8}", digits):
        return digits
    return None


def format_phone(digits: str | None) -> str:
    """0912345678 → 0912-345-678；0223456789 → 02-2345-6789（只用於顯示）。"""
    if not digits:
        return ""
    if digits.startswith("09") or digits.startswith("080"):
        return f"{digits[:4]}-{digits[4:7]}-{digits[7:]}"
    if digits.startswith("02") and len(digits) == 10:
        return f"{digits[:2]}-{digits[2:6]}-{digits[6:]}"
    return f"{digits[:3]}-{digits[3:-4]}-{digits[-4:]}" if len(digits) > 7 else digits


def extract_phones(text: str | None) -> list[str]:
    """抽出文字裡的電話（正規化成純數字），依出現順序去重。"""
    if not text:
        return []
    msg = unicodedata.normalize("NFKC", text)
    found: list[tuple[int, str]] = []
    for pattern in (_MOBILE_RE, _TOLL_FREE_RE, _LANDLINE_RE):
        for m in pattern.finditer(msg):
            before = msg[max(0, m.start() - 6):m.start()]
            if any(label in before for label in _NOT_PHONE_BEFORE):
                continue
            phone = normalize_phone(m.group(0))
            if phone:
                found.append((m.start(), phone))
    found.sort()
    return list(dict.fromkeys(p for _, p in found))

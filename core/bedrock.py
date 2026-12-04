"""Amazon Bedrock 呼叫層：全域限流、ThrottlingException 重試、MOCK 開關、JSON 容錯。

其他模組只需要用這幾個函式：
    converse(system, messages, mock_text=...)       -> str   回傳模型的文字輸出
    converse_json(system, messages, mock_text=...)  -> dict  回傳解析好的 JSON 物件
    converse_image(system, prompt, image_bytes, image_format, mock_text=...) -> str  圖片＋文字（多模態）

messages 用簡化格式：[{"role": "user" | "assistant", "content": "文字"}]

MOCK_LLM=1 時完全不呼叫 Bedrock（也不需要 boto3 憑證），直接回傳呼叫端給的 mock_text，
所以 MOCK 模式下 JSON 解析、欄位驗證等後續流程仍然會被完整執行。
"""

from __future__ import annotations

import json
import logging
import os
import random
import re
import threading
import time
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

# 專案根目錄（core/ 的上一層），.env 放在這裡
PROJECT_ROOT = Path(__file__).resolve().parent.parent
# override=False：在命令列設定的環境變數優先於 .env（例如 MOCK_LLM=1 streamlit run app.py）
load_dotenv(PROJECT_ROOT / ".env", override=False)

logger = logging.getLogger(__name__)

# ---- 設定（都可以用環境變數覆蓋）----
DEFAULT_REGION = "us-west-2"
DEFAULT_MODEL_ID = "us.anthropic.claude-haiku-5-5"
MIN_INTERVAL_SEC = 1.1   # Bedrock 上限每秒 1 個請求，兩次呼叫至少間隔 1.1 秒
MAX_RETRIES = 3          # ThrottlingException 最多重試 3 次
BACKOFF_BASE_SEC = 2.0   # 指數退避：2s、4s、8s（再加一點隨機抖動）
DEFAULT_MAX_TOKENS = 4096  # Haiku 5.5 預設會思考，思考也算在 maxTokens 內，不要設太小

# 遇到這些錯誤碼才重試；其他錯誤（憑證錯、模型 ID 錯…）重試也沒用，直接丟出
_RETRYABLE_CODES = {"ThrottlingException", "ServiceUnavailableException"}


class LLMError(RuntimeError):
    """呼叫 LLM 失敗（網路、憑證、限流重試用完、回傳空白、JSON 修正後仍失敗…）。"""


def is_mock() -> bool:
    """MOCK_LLM=1 時回傳 True。每次呼叫都重新讀環境變數，方便測試時切換。"""
    return os.getenv("MOCK_LLM", "0").strip() == "1"


def model_id() -> str:
    return os.getenv("BEDROCK_MODEL_ID", "").strip() or DEFAULT_MODEL_ID


def region() -> str:
    return os.getenv("AWS_REGION", "").strip() or DEFAULT_REGION


# ---------------------------------------------------------------------------
# 全域限流器：整個 Python 行程共用一個（Streamlit 的每個使用者 session 是同一行程裡的不同執行緒）
# ---------------------------------------------------------------------------
class _RateLimiter:
    def __init__(self, min_interval: float) -> None:
        self.min_interval = min_interval
        self._lock = threading.Lock()
        self._last_call = 0.0

    def wait(self) -> None:
        """阻塞到距離上一次呼叫至少 min_interval 秒。拿著鎖睡覺 = 讓排隊的呼叫依序通過。"""
        with self._lock:
            delay = self._last_call + self.min_interval - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            self._last_call = time.monotonic()


_limiter = _RateLimiter(MIN_INTERVAL_SEC)

# boto3 client 延遲建立：MOCK 模式完全不碰 boto3
_client = None
_client_lock = threading.Lock()
# 若 Bedrock 不接受 effort 參數，記下來之後就不再送
_effort_supported = True


def _get_client():
    global _client
    with _client_lock:
        if _client is None:
            import boto3
            from botocore.config import Config

            # 憑證由 boto3 自動從環境變數（.env 已載入）讀取，程式碼裡絕不寫死。
            # 關掉 boto3 內建重試，統一由下面的 converse() 控制，避免重試次數疊加、繞過限流。
            _client = boto3.client(
                "bedrock-runtime",
                region_name=region(),
                config=Config(
                    retries={"total_max_attempts": 1, "mode": "standard"},
                    connect_timeout=10,
                    read_timeout=120,
                ),
            )
        return _client


def _to_bedrock_messages(messages: list[dict[str, str]]) -> list[dict[str, Any]]:
    """簡化格式 -> Converse API 格式。"""
    out = []
    for m in messages:
        role = m.get("role")
        if role not in ("user", "assistant"):
            raise ValueError(f"不支援的 role：{role!r}（只能是 user / assistant）")
        out.append({"role": role, "content": [{"text": str(m.get("content", ""))}]})
    if not out or out[-1]["role"] != "user":
        # Haiku 5.5 不接受 assistant prefill：最後一則一定要是 user
        raise ValueError("messages 最後一則必須是 user")
    return out


def _extract_text(response: dict[str, Any]) -> str:
    """只取 text 區塊。Haiku 5.5 預設會思考，回應裡可能先出現 reasoningContent 區塊，不能用位置取。"""
    blocks = response.get("output", {}).get("message", {}).get("content", []) or []
    text = "".join(b["text"] for b in blocks if isinstance(b, dict) and "text" in b).strip()
    stop_reason = response.get("stopReason")
    if not text:
        raise LLMError(f"模型沒有回傳文字（stopReason={stop_reason}）")
    if stop_reason == "max_tokens":
        logger.warning("模型輸出被 maxTokens 截斷，後續 JSON 解析可能失敗")
    return text


def converse(
    system: str,
    messages: list[dict[str, str]],
    *,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    mock_text: str | None = None,
) -> str:
    """呼叫 Bedrock Converse API，回傳模型文字。失敗丟 LLMError。

    注意：Haiku 5.5 不接受非預設的 temperature / topP，所以 inferenceConfig 只送 maxTokens。
    """
    if is_mock():
        if mock_text is None:
            raise LLMError("MOCK 模式下呼叫端必須提供 mock_text")
        return mock_text

    return _send({
        "modelId": model_id(),
        "system": [{"text": system}],
        "messages": _to_bedrock_messages(messages),
        "inferenceConfig": {"maxTokens": max_tokens},
    })


def _send(kwargs: dict[str, Any]) -> str:
    """送出一次 Converse 請求（含限流、ThrottlingException 重試、effort 參數自動停用），回傳模型文字。"""
    global _effort_supported
    from botocore.exceptions import BotoCoreError, ClientError

    try:
        client = _get_client()
    except BotoCoreError as e:  # 例如 AWS_PROFILE 設錯
        raise LLMError(f"無法建立 Bedrock client：{type(e).__name__}：{e}") from e
    effort = os.getenv("BEDROCK_EFFORT", "").strip().lower()
    if effort and _effort_supported:
        kwargs["additionalModelRequestFields"] = {"output_config": {"effort": effort}}

    attempt = 0
    while True:
        _limiter.wait()  # 每一次真正送出（包含重試）都要經過限流
        try:
            response = client.converse(**kwargs)
            return _extract_text(response)
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "")
            if code == "ValidationException" and "additionalModelRequestFields" in kwargs:
                # Bedrock 不認得 effort 參數：拿掉後重送一次，之後都不再送
                logger.warning("Bedrock 不接受 BEDROCK_EFFORT=%s，已自動停用：%s", effort, e)
                _effort_supported = False
                kwargs.pop("additionalModelRequestFields")
                continue
            if code in _RETRYABLE_CODES and attempt < MAX_RETRIES:
                attempt += 1
                delay = BACKOFF_BASE_SEC * (2 ** (attempt - 1)) + random.uniform(0, 0.5)
                logger.warning("Bedrock %s，%.1f 秒後第 %d 次重試", code, delay, attempt)
                time.sleep(delay)
                continue
            raise LLMError(f"Bedrock 呼叫失敗：{code or type(e).__name__}：{e}") from e
        except BotoCoreError as e:  # 網路錯誤、找不到憑證…
            raise LLMError(f"Bedrock 連線失敗：{type(e).__name__}：{e}") from e


# Converse API 接受的圖片格式（jpg 要寫成 jpeg）
IMAGE_FORMATS = {"png": "png", "jpg": "jpeg", "jpeg": "jpeg", "gif": "gif", "webp": "webp"}
MAX_IMAGE_BYTES = 3_750_000  # Bedrock Converse 單張圖片上限約 3.75 MB


def converse_image(
    system: str,
    prompt: str,
    image_bytes: bytes,
    image_format: str,
    *,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    mock_text: str | None = None,
) -> str:
    """把一張圖片＋一段文字指示送給多模態模型（例如讀出對話截圖裡的文字），回傳模型文字。失敗丟 LLMError。

    與 converse() 共用 client、限流器與重試邏輯。
    """
    if is_mock():
        if mock_text is None:
            raise LLMError("MOCK 模式下呼叫端必須提供 mock_text")
        return mock_text
    fmt = IMAGE_FORMATS.get((image_format or "").strip().lower().lstrip("."))
    if not fmt:
        raise LLMError(f"不支援的圖片格式：{image_format!r}（支援 png、jpg、gif、webp）")
    if not image_bytes:
        raise LLMError("圖片是空的")
    if len(image_bytes) > MAX_IMAGE_BYTES:
        raise LLMError(f"圖片太大（{len(image_bytes) // 1024} KB），請縮小到 3.7 MB 以下")
    return _send({
        "modelId": model_id(),
        "system": [{"text": system}],
        "messages": [{"role": "user", "content": [
            {"image": {"format": fmt, "source": {"bytes": bytes(image_bytes)}}},
            {"text": prompt},
        ]}],
        "inferenceConfig": {"maxTokens": max_tokens},
    })


# ---------------------------------------------------------------------------
# JSON 容錯
# ---------------------------------------------------------------------------
_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


def parse_json_object(text: str) -> dict[str, Any] | None:
    """盡量從模型輸出裡挖出一個 JSON 物件；挖不到回傳 None。

    容忍：```json 圍欄、JSON 前後多餘的說明文字。
    """
    if not text:
        return None
    candidates = [text.strip()]
    candidates += [m.strip() for m in _FENCE_RE.findall(text)]
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        candidates.append(text[start : end + 1])
    for c in candidates:
        try:
            obj = json.loads(c)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(obj, dict):
            return obj
    return None


_REPAIR_PROMPT = (
    "你上一則輸出不是合法的 JSON，系統無法解析。"
    "請重新輸出同樣的內容，但只能輸出一個合法的 JSON 物件："
    "不要加 ``` 圍欄、不要加任何說明文字、字串內的雙引號要跳脫。"
)


def converse_json(
    system: str,
    messages: list[dict[str, str]],
    *,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    mock_text: str | None = None,
) -> dict[str, Any]:
    """呼叫模型並解析成 JSON 物件。解析失敗會做一次「請修正」重試，再失敗丟 LLMError。"""
    text = converse(system, messages, max_tokens=max_tokens, mock_text=mock_text)
    obj = parse_json_object(text)
    if obj is not None:
        return obj

    logger.warning("JSON 解析失敗，進行一次修正重試。原始輸出：%.200s", text)
    repair_messages = list(messages) + [
        {"role": "assistant", "content": text},
        {"role": "user", "content": _REPAIR_PROMPT},
    ]
    text2 = converse(system, repair_messages, max_tokens=max_tokens, mock_text=mock_text)
    obj = parse_json_object(text2)
    if obj is not None:
        return obj
    raise LLMError(f"JSON 修正重試後仍無法解析：{text2[:200]}")

# 👵 Scam the Scammer

使用者轉貼疑似詐騙訊息 → AI 判斷是否詐騙 → 交給「AI 阿嬤」跟詐騙集團聊天拖時間，
同時套出收款帳戶、LINE ID、網址、話術類型 → 彙整到「銀行情資後台」，
作為銀行 **第二類可疑帳戶** 的監控情資。

> ⚠️ 本專案所有資料皆為模擬資料。彙整的情資是銀行「第二類可疑帳戶」的監控參考，
> **不是警示帳戶**（警示帳戶只能由司法警察機關通報）。

---

## 快速開始

需要 Python 3.11（3.10 以上也能跑）。

**Windows（PowerShell）**

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
streamlit run app.py
```

**macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
streamlit run app.py
```

瀏覽器打開 http://localhost:8501 。`.env.example` 預設 `MOCK_LLM=1`，複製完就能直接跑，不需要 AWS 憑證。

> PowerShell 若出現「無法載入 Activate.ps1」：先執行 `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`。

---

## MOCK 模式（沒有 AWS 憑證也能開發畫面）

| `.env` 設定 | 行為 |
|---|---|
| `MOCK_LLM=1` | 完全不呼叫 Bedrock。詐騙判斷用關鍵字規則，阿嬤用寫死的台詞（依「還缺哪個情資」挑台詞，會追問帳號、戶名、LINE ID…） |
| `MOCK_LLM=0` | 呼叫 Amazon Bedrock，需要在 `.env` 填 `AWS_ACCESS_KEY_ID`、`AWS_SECRET_ACCESS_KEY`（臨時憑證另加 `AWS_SESSION_TOKEN`） |

- 側邊欄會顯示目前是 🧪 MOCK 還是 ☁️ Bedrock。
- MOCK 模式下，情資抽取（正規表示式）、JSON 解析、欄位驗證、存檔都是真的在跑，所以畫面和資料流跟正式模式一樣。
- 臨時切換不用改 `.env`（命令列的環境變數優先於 `.env`）：
  - PowerShell：`$env:MOCK_LLM="1"; streamlit run app.py`
  - bash：`MOCK_LLM=1 streamlit run app.py`
- Bedrock 呼叫失敗時（沒憑證、網路斷、限流重試用完），頁面不會壞掉：判斷改用關鍵字規則，阿嬤改用預設的拖延台詞，畫面會顯示黃色警告。

### 試玩流程（MOCK）

1. 首頁按「假投資」範例 →「🔍 AI 判斷」→「👵 交給阿嬤處理」
2. 阿嬤自動回第一句，右側情資欄出現 LINE ID `@demo_stock888`
3. 在下方以詐騙方身分輸入：`阿嬤請匯到 822-99990000123456，戶名王小明，今天內一定要匯`
4. 右側出現銀行代碼（中國信託）、帳號、戶名、話術手法，完整度上升
5. 按「📤 結束對話，送交銀行情資後台」

### 自動測試（在專案根目錄、啟用 venv 後）

| 指令 | 測什麼 | 需要 AWS？ |
|---|---|---|
| `python tests/test_core.py` | 判斷、阿嬤、情資規則、存檔計數、JSON 修正、限流與重試（約 10 秒） | 不用 |
| `python tests/test_ui.py` | 首頁 → 阿嬤對話 → 結束對話的整個畫面流程（不用開瀏覽器） | 不用 |
| `python tests/smoke_bedrock.py` | 真的呼叫 Bedrock 一次，確認憑證與模型 ID 可用 | 要 |

前兩個最後一行顯示 `FAILED: 0` 代表全過；第三個顯示 ✅ 代表 Bedrock 正常。改了 `core/` 之後記得跑一次。

---

## 資料夾與負責人

| 路徑 | 內容 | 負責人 |
|---|---|---|
| `app.py` | 首頁：貼上訊息 → 詐騙判斷 → 交給阿嬤 | |
| `pages/1_阿嬤對話.py` | 左：聊天（詐騙方由人手動輸入）；右：即時情資欄 | |
| `pages/2_銀行情資後台.py` | 可疑帳戶列表、次數、對話證據、列入第二類監控（🚧 下一階段） | |
| `core/` | Bedrock 呼叫、詐騙判斷、AI 阿嬤、情資存取 | |
| `simulator/` | 模擬詐騙集團、自動對打評測（🚧 下一階段） | |
| `data/` | 範例訊息（`sample_messages.json`）；執行時產生的 `intel.json` | |
| `docs/` | 簡報與 demo 腳本 | |

---

## 核心 API（`core/`）

```python
from core.judge import judge_message
judge_message("訊息")
# -> {"is_scam": True, "scam_type": "假投資", "risk": 95, "reason": "...", "source": "llm" | "mock" | "rule"}

from core.grandma import grandma_reply
grandma_reply([{"role": "scammer", "content": "..."}, {"role": "grandma", "content": "..."}])
# -> {"reply": "阿嬤的話",
#     "intel": {"bank_code", "account", "account_name", "line_id", "url", "scam_type", "tactics": []},
#     "source": "llm" | "mock" | "fallback"}

from core import store
store.new_conversation(first_message, judge)   # 建立對話並存檔
store.save_conversation(conv)                  # 每回合呼叫；同時登記帳號 / LINE ID / 網址
store.list_accounts()                          # 可疑帳戶，依出現次數排序
store.get_conversation(conv_id)                # 對話證據
store.set_account_status(account, store.STATUS_MONITORED)  # 列入第二類監控
store.reset()                                  # demo 前清空
```

- 兩個 LLM 函式都**不會丟例外**，失敗時回傳安全的預設值；`source` 欄位告訴你結果從哪來。
- `intel` 是「整段對話累積」的情資，已經過規則驗證：銀行代碼必須 3 碼數字、帳號必須 10–16 碼數字，
  而且帳號 / 戶名 / LINE ID / 網址必須真的出現在詐騙方說過的話裡（防止模型幻覺或把阿嬤編的假資料當情資）。
- 同一帳號出現在不同對話會累加 `count`，並保留 `conversation_ids`；同一場對話重複存檔不會重複計數。
- 輔助函式：`core.grandma.merge_intel`、`bank_name`、`defang_url`（網址一律去武裝顯示，避免誤點）、`intel_completeness`。

---

## Bedrock 設定與注意事項

- Region `us-west-2`、模型 `us.anthropic.claude-haiku-5-5`、Converse API；都可在 `.env` 覆蓋。
- AWS 憑證只從環境變數（`.env`）讀取，程式碼裡沒有任何金鑰。**不要 commit `.env`**（已在 `.gitignore`）。
- **限流**：Bedrock 上限每秒 1 個請求，`core/bedrock.py` 有全域限流（兩次呼叫至少間隔 1.1 秒）。
  限流器是「單一 Python 行程」共用：同時開 Streamlit 和跑 `simulator/run_eval.py` 會變成兩個行程，可能撞到上限。
- **重試**：遇到 `ThrottlingException` 自動重試，指數退避 2s → 4s → 8s，最多 3 次（boto3 內建重試已關閉，避免次數疊加）。
- Claude Haiku 5.5 的限制（程式已處理，改 code 時別踩到）：
  - 不能送 `temperature` / `topP`（會 400）
  - 不能用 assistant prefill（`messages` 最後一則一定要是 user）
  - 預設會思考，回應裡可能先有 reasoning 區塊，只能依型別取 `text` 區塊，思考也算進 `maxTokens`
- 選填 `BEDROCK_EFFORT=low`：讓阿嬤回得更快；Bedrock 若不接受此參數會自動停用。

## 資料

- 情資存在 `data/intel.json`（可用 `INTEL_PATH` 改路徑），執行時自動建立，已加入 `.gitignore` 避免組員之間 merge 衝突。
- 要清空：`python -c "from core import store; store.reset()"`

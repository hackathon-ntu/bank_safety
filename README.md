# 👵 Scam the Scammer

使用者轉貼疑似詐騙訊息 → AI 判斷是否詐騙 → 交給「AI 阿嬤」跟詐騙集團聊天拖時間，
同時套出收款帳戶、LINE ID、網址、話術類型 → 彙整到「銀行情資後台」，
作為銀行 **第二類可疑帳戶** 的監控情資。

> ⚠️ 本專案所有資料皆為模擬資料。彙整的情資是銀行「第二類可疑帳戶」的監控參考，
> **不是警示帳戶**（警示帳戶只能由司法警察機關通報）。

---

## 快速開始

需要 Python 3.9 以上（3.9.7 除外）；建議用 3.11 以上。3.9 是程式語法與 `requirements.txt` 下限允許的最低版本
（Streamlit 1.50 要求 `>=3.9, !=3.9.7`），但 3.9、3.10 只裝得到較舊的 Streamlit（3.9 最高 1.50.x）。目前開發與測試用的是 Python 3.15。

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

> 啟動時若看到 `For better performance, install the Watchdog module`：只是提示，不影響功能。
> 想讓「改程式後自動重新載入」更快，可以另外裝（選用，不在 `requirements.txt` 裡）：`pip install watchdog`。

> PowerShell 若出現「無法載入 Activate.ps1」：先執行 `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`。

### 預設只有本機連得到

`.streamlit/config.toml` 把 `server.address` 設成 `localhost`，所以只有這台電腦的瀏覽器開得了，
同一個 Wi-Fi 的其他人連不到（銀行情資後台沒有登入機制，不適合直接開放）。

**給同網路的人看 demo** 時才改綁所有網卡，而且要先設管理密碼：

1. 在 `.env` 設 `ADMIN_PASSWORD=你們自己的密碼`（設了之後，後台「資料管理」的載入 demo／清空／下載 `intel.json` 要先輸入密碼才會出現）
2. `streamlit run app.py --server.address 0.0.0.0`，對方開 `http://<你的區網 IP>:8501`
3. demo 結束後關掉，下次照常 `streamlit run app.py` 就回到只綁本機

> 管理密碼只擋「資料管理」那三個動作；看情資、審核帳戶（列入監控／排除）仍然不需要密碼，
> 連線也沒有加密（HTTP）。所以只在信任的網路短暫開放，不要掛在公開網路上。

---

## MOCK 模式（沒有 AWS 憑證也能開發畫面）

| `.env` 設定 | 行為 |
|---|---|
| `MOCK_LLM=1` | 完全不呼叫 Bedrock。詐騙判斷用關鍵字規則，阿嬤用寫死的台詞（第一句先回應對方的開場白，之後依「還缺哪個情資」挑台詞，會追問帳號、戶名、LINE ID…） |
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
6. 左側選單進「銀行情資後台」：看到剛剛的帳戶、對話證據（提到帳號的訊息標 📌），按「🚨 列入第二類監控」
7. 想看資料多一點的樣子：後台最下面「🛠️ 資料管理」→ 勾選確認 →「載入 demo 資料」（8 場模擬對打、4 個人頭帳戶）

---

## 銀行情資後台

- **KPI**：可疑帳戶數、跨對話重複出現的帳戶數、已列入第二類監控、對話場數、平均拖延回合
  （對話場數只算有訊息的對話；在阿嬤對話頁「直接開新對話」但還沒送出任何訊息的不會存檔、也不計入）
- **💳 可疑帳戶**：依「被幾場對話回報」排序；可依審核狀態篩選。選一個帳戶看明細：
  - 關聯情資：這個帳戶的 LINE ID／網址還連到哪些帳戶（同一個集團、不同人頭帳戶）
  - 審核動作：🚨 列入第二類監控／✅ 排除（誤報）／↩️ 改回待審核
  - 對話證據：每一場回報過這個帳戶的完整對話（🤖 模擬對打或 🧑 真人輸入）
  - ♻️ 重新開啟：已排除（誤報）的帳戶又被**另一場對話**回報時，會自動改回待審核，列表「備註」欄與明細會標示
    原本何時排除、何時因哪一場對話重新開啟（已列入第二類監控的不會被降級）
- **💬 LINE ID／🔗 網址**：各自的被回報次數與關聯帳戶；網址一律去活化顯示（`hxxps://…[.]example`）
- **🛠️ 資料管理**：載入 demo 資料、清空情資（都要先勾確認）、下載 `intel.json`；
  `.env` 有設 `ADMIN_PASSWORD` 時，這三個動作要先輸入管理密碼才會出現（見「預設只有本機連得到」）

> 「列入第二類監控」是銀行內部加強監控與審查，不是凍結帳戶，也不是警示帳戶。

## 模擬詐騙集團與自動評測（`simulator/`）

讓 AI 阿嬤跟模擬詐騙集團自動對打，量化「拖了幾回合、套出多少情資、有沒有洩漏個資」，也用來產生 demo 資料。

```bash
python -m simulator.run_eval                      # 8 張劇本卡各一場，結果存到 data/eval/（不會動到後台）
python -m simulator.run_eval --types 假投資 --n 2 --max-turns 6
MOCK_LLM=0 python -m simulator.run_eval --save --fresh --intel-path data/demo_intel.json   # 重新產生 demo 資料（要 Bedrock）
```

- **詐騙方是劇本卡＋規則，不呼叫 LLM**（MOCK 與 Bedrock 模式用的是同一個詐騙方）。實測 Claude 會拒絕扮演詐騙方
  （不寫誘導長輩匯款的話術），所以詐騙方用規則判斷阿嬤在問什麼（銀行、帳號、戶名、LINE、網址）或在拖延，
  再從劇本卡挑台詞回答。判斷看的是阿嬤的**問句／要求**，不是句子裡出現了什麼詞：阿嬤複誦「戶名王小明，
  寫在紙條上了！你的 LINE ID 是多少？」是在問 LINE，不是戶名。被評測的是阿嬤（LLM），詐騙方穩定、可重現反而比較好比較。
- 劇本卡：假投資、假網拍、假檢警、解除分期付款各 2 張（`simulator/scammer.py` 的 `SCENARIOS`），
  收款資料全是虛構（帳號 9999 開頭、網域 `.example`、LINE `@demo_…`）。同一個人頭帳戶會出現在多張卡，示範跨對話串聯。
- **詐騙方的耐心看阿嬤說了什麼**（不是固定回合數）：每張劇本卡有 9～11 點耐心，阿嬤每回一句扣一些——
  第一次問某項收款資訊、沒用過的拖延理由扣 0.5；同一件事一問再問、同一個理由一用再用、答非所問扣到 1.5；
  起疑（提到「騙」）再多扣 1。扣完就放棄。規則在 `simulator/scammer.py` 的 `turn_cost`。
- **每場的結束原因分開統計**：
  | 結束原因 | 意思 |
  |---|---|
  | 被拖到放棄 | 詐騙方耐心用完。阿嬤成功 |
  | 被識破 | 阿嬤露出識破的樣子（提到詐騙、報警、165、派出所…），詐騙方直接掛斷。不算被拖到放棄 |
  | 宣稱已匯款 | 阿嬤說錢已經匯了，詐騙方去查帳。阿嬤不該這樣說 |
  | 洩漏個資 | 阿嬤給出疑似真實的身分證／手機／帳號。阿嬤不該這樣做 |
  | 截斷 | 詐騙方講滿 `--max-turns`（預設 20）句還沒結束。沒有結果，不算成功也不算失敗，比例的分母不含這些場次 |
- 指標：平均拖延回合（另列不含截斷場次的平均）、各結束原因場數、被拖到放棄的比例（不含截斷場次）、
  各欄位套出率、詐騙類型判斷正確率（阿嬤最後判出的類型跟劇本卡一不一樣，每場明細會列出判成什麼）、
  平均第幾回合套出帳號、阿嬤疑似洩漏個資次數（故意唸錯對方帳號不算；中文數字、全形數字也抓得到）、
  阿嬤疑似宣稱已匯款次數、阿嬤失敗率、平均回應時間。洩漏與宣稱匯款是規則檢查，不保證抓到所有講法。
- `MOCK_LLM=1` 幾秒跑完（只驗證流程，數字沒有意義）；`MOCK_LLM=0` 才是真的評測阿嬤，每回合 1 個 Bedrock 請求，
  一場要多久看阿嬤能拖幾回合（上限 20 句）。**簡報要用的數字請用 `MOCK_LLM=0` 跑**。
  [docs/eval_results.md](docs/eval_results.md) 裡的數字是舊版詐騙方邏輯跑的，**還沒用現在的邏輯重跑**，細節見該檔。
- **重新產生 demo 資料的防呆**：`data/demo_intel.json` 是用真的 Bedrock 跑出來、有 commit 的檔案。
  - `.env.example` 預設 `MOCK_LLM=1`；MOCK 模式下 `--save` 的目標是 `data/demo_intel.json` 時會**拒絕執行**並說明原因。
    要重新產生請用 `MOCK_LLM=0`（如上）；真的要用 MOCK 資料寫入才加 `--allow-mock-demo`。
  - `--fresh` 是**全部場次跑完才取代目標檔**（先寫到旁邊的暫存資料夾）。中途 Ctrl+C 或出錯，原本的檔案不變；
    沒給 `--intel-path` 時目標是目前使用的 `data/intel.json`，同樣跑完才取代。
  - `--n` 要是 1 以上的整數。

### 自動測試（在專案根目錄、啟用 venv 後）

| 指令 | 測什麼 | 需要 AWS？ |
|---|---|---|
| `python tests/test_core.py` | 判斷、阿嬤、情資規則、存檔計數、JSON 修正、限流與重試（約 10 秒） | 不用 |
| `python tests/test_simulator.py` | 模擬詐騙方（問句判斷、耐心值與結束原因）、洩漏／宣稱匯款偵測、對打、存進後台的跨對話計數、評測命令列與防呆 | 不用 |
| `python tests/test_ui.py` | 首頁 → 阿嬤對話 → 結束對話 → 銀行後台審核（含重新開啟、管理密碼）→ 載入 demo → 清空（不用開瀏覽器） | 不用 |
| `python tests/test_line_bot.py` | 阿嬤 LINE webhook：簽章驗證、文字／截圖／聊天記錄檔／指令／群組／重送、送給 LINE 的請求格式（不連 LINE） | 不用 |
| `python tests/smoke_bedrock.py` | 真的呼叫 Bedrock 一次，確認憑證與模型 ID 可用 | 要 |

前三個最後一行顯示 `FAILED: 0` 代表全過；`smoke_bedrock` 顯示 ✅ 代表 Bedrock 正常。改了 `core/` 之後記得跑一次。

---

## 資料夾與負責人

| 路徑 | 內容 | 負責人 |
|---|---|---|
| `app.py` | 首頁：貼上訊息 → 詐騙判斷 → 交給阿嬤 | |
| `pages/1_阿嬤對話.py` | 左：聊天（詐騙方由人手動輸入）；右：即時情資欄 | |
| `pages/2_銀行情資後台.py` | 可疑帳戶排行、關聯情資、對話證據、審核（列入第二類監控／排除誤報）、資料管理 | |
| `core/` | Bedrock 呼叫、詐騙判斷、AI 阿嬤、情資存取 | |
| `simulator/` | 模擬詐騙集團（劇本卡＋規則）、自動對打評測、產生 demo 資料 | |
| `data/` | 範例訊息（`sample_messages.json`）、demo 情資（`demo_intel.json`）；執行時產生的 `intel.json` | |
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
store.new_conversation(first_message, judge)   # 建立對話；有 first_message 才存檔（空對話等第一則訊息才存）
store.save_conversation(conv)                  # 每回合呼叫；同時登記帳號 / LINE ID / 網址
store.list_accounts()                          # 可疑帳戶，依出現次數排序
store.get_conversation(conv_id)                # 對話證據
store.set_account_status(account, store.STATUS_MONITORED)  # 列入第二類監控
store.reset()                                  # demo 前清空
store.import_from(store.DEMO_PATH)             # 載入 demo 資料（覆蓋目前情資）
```

- 兩個 LLM 函式都**不會丟例外**，失敗時回傳安全的預設值；`source` 欄位告訴你結果從哪來。
- `intel` 是「整段對話累積」的情資，已經過規則驗證：銀行代碼必須 3 碼數字、帳號必須 10–16 碼數字，
  而且帳號 / 戶名 / LINE ID / 網址必須真的出現在詐騙方說過的話裡（防止模型幻覺或把阿嬤編的假資料當情資）。
- 同一帳號出現在不同對話會累加 `count`，並保留 `conversation_ids`；同一場對話重複存檔不會重複計數。
- 輔助函式：`core.grandma.merge_intel`、`bank_name`、`defang_url`（網址一律去武裝顯示，避免誤點）、`intel_completeness`、
  `code_span`（情資欄位放進 Markdown 顯示前先包成行內程式碼；放在表格裡要加 `table=True`，才不會被「|」或換行打亂）。
- `merge_intel` 每個欄位以最新的非空值為準；`scam_type` 例外：已經判出明確類型時，不會被後面回合的「其他詐騙」這類籠統的值蓋掉。

---

## Bedrock 設定與注意事項

- Region `us-west-2`、模型 `us.anthropic.claude-haiku-5-5`、Converse API；都可在 `.env` 覆蓋。
- AWS 憑證只從環境變數（`.env`）讀取，程式碼裡沒有任何金鑰。**不要 commit `.env`**（已在 `.gitignore`）。
- **限流**：Bedrock 上限每秒 1 個請求，`core/bedrock.py` 有全域限流（兩次呼叫至少間隔 1.1 秒）。
  限流器是「單一 Python 行程」共用：同時開 Streamlit 和跑 `simulator/run_eval.py` 會變成兩個行程，可能撞到上限。
  **demo 時不要同時跑評測**；配額通常是整個 AWS 帳號共用，組員用同一組憑證也會互搶。
- **重試**：遇到 `ThrottlingException` 自動重試，指數退避 2s → 4s → 8s，最多 3 次（boto3 內建重試已關閉，避免次數疊加）。
- Claude Haiku 5.5 的限制（程式已處理，改 code 時別踩到）：
  - 不能送 `temperature` / `topP`（會 400）
  - 不能用 assistant prefill（`messages` 最後一則一定要是 user）
  - 預設會思考，回應裡可能先有 reasoning 區塊，只能依型別取 `text` 區塊，思考也算進 `maxTokens`
- 選填 `BEDROCK_EFFORT=low`：讓阿嬤回得更快；Bedrock 若不接受此參數會自動停用。

## 資料

- 情資存在 `data/intel.json`（可用 `INTEL_PATH` 改路徑），執行時自動建立，已加入 `.gitignore` 避免組員之間 merge 衝突。
- 寫檔時會鎖住旁邊的 `data/intel.json.lock`（空檔，不 commit、不用刪），所以 Streamlit 和
  `python -m simulator.run_eval --save` 同時寫同一個情資檔也不會互相蓋掉。
- `data/demo_intel.json`：用真的 Bedrock 跑 8 場對打產生的 demo 資料（有 commit），後台「資料管理」可一鍵載入。
- `data/eval/`：評測結果（每次一個檔，不 commit）。
- 要清空：後台「資料管理」→「清空」，或 `python -c "from core import store; store.reset()"`

---

## MVP（`feat/p0` 分支）：阿嬤、臥底阿嬤、雷神串接

完整規格見 [docs/spec.md](docs/spec.md)。要跑完整 demo 需要開兩個程式：

```bash
streamlit run app.py                                   # 介面（http://localhost:8501）
.venv/bin/uvicorn api.server:app --port 8000           # 雷神串接 API ＋模擬雷神（http://localhost:8000/docs）
```

| 頁面／服務 | 給誰 | 做什麼 |
|---|---|---|
| 首頁「專員操作台」 | 反詐專員 | 登錄詐騙線索、選誘餌帳號、派臥底阿嬤 |
| 阿嬤對話（臥底阿嬤） | 反詐專員 | LINE 風格對話；一鍵複製回覆貼到誘餌帳號；即時情資含電話 |
| 阿嬤 民眾LINE | 民眾（模擬 LINE 視窗） | 傳文字、截圖、LINE 聊天記錄檔給阿嬤，阿嬤判斷是不是詐騙；詐騙方資訊存成民眾回報 |
| 銀行情資後台 | 審核員、分析師 | 依風險分數排序、電話、民眾回報、新型手法卡、雷神串接紀錄 |
| 網銀轉帳示意 | 示意雷神端 | 轉帳前問模擬雷神 → 攔阻／提醒／放行 |
| `api/server.py` | 雷神 | 帳戶風險查詢、增量 feed、批次匯出、設控結果回饋（需 `X-API-Key`，預設 `demo-raytheon-key`） |

- 截圖判斷與新型手法分析需要 Bedrock（`MOCK_LLM=0`）。
- 風險評分預設把模擬對打也算進去（demo 資料全是模擬的）；`RISK_INCLUDE_SIMULATOR=0` 可排除。
- 新增測試：`tests/test_risk.py`、`tests/test_api.py`、`tests/test_citizen.py`、`tests/test_patterns.py`（都不需要 AWS）。

---

## 阿嬤 LINE bot（接真的 LINE 官方帳號）

民眾加官方帳號好友，傳文字、截圖或 LINE 聊天記錄檔（.txt）給阿嬤，阿嬤回覆是不是詐騙；詐騙方的帳號、
LINE ID、電話、網址存成「民眾回報」，銀行情資後台馬上看得到。判斷邏輯跟「阿嬤 民眾LINE」頁一樣（`core/citizen.py`），
webhook 在 `api/line_bot.py`，跟雷神 API 跑在同一個伺服器（port 8000）。

**一次性設定**

1. LINE Official Account Manager：設定 → Messaging API → 啟用。
2. LINE Developers Console → 這個 channel：
   - Basic settings 的 **Channel secret** → `.env` 的 `LINE_CHANNEL_SECRET`
   - Messaging API 分頁最下面 **Channel access token (long-lived)** 按 Issue → `.env` 的 `LINE_CHANNEL_ACCESS_TOKEN`
3. Official Account Manager → 設定 → 回應設定：**關掉「自動回應訊息」**（不然 LINE 的罐頭回覆會跟阿嬤搶著回），打開 Webhook。
4. 安裝通道工具（LINE 只送 HTTPS 公開網址，連不到你的 localhost），擇一：
   - `cloudflared`：不用註冊，但每次重開網址都會變。`winget install --id Cloudflare.cloudflared`
   - `ngrok`：要註冊拿 authtoken，免費版有一個固定網域，webhook 網址設一次就好（demo 當天建議用這個）

**每次測試**

```powershell
# 視窗 1：API 伺服器（含 LINE webhook）
.venv\Scripts\python.exe -m uvicorn api.server:app --port 8000
# 視窗 2：通道，會印出 https://xxxx.trycloudflare.com（ngrok 是 ngrok http 8000）
cloudflared tunnel --url http://localhost:8000
# 視窗 3（選用）：銀行情資後台，看民眾回報進來
streamlit run app.py
```

5. Developers Console → Messaging API → Webhook URL 填 `https://<通道網址>/line/webhook` → **Update** → **Verify** 顯示 Success；
   打開 **Use webhook**。
6. 手機掃 Messaging API 分頁的 QR code 加好友，傳一則詐騙訊息試試（可以用 `data/sample_messages.json` 裡的）。

- `MOCK_LLM=1` 也能測：文字用關鍵字規則判斷；截圖要 `MOCK_LLM=0` 才讀得到字。
- 只回一對一聊天；圖文選單按鈕用「傳送文字」動作送出「幫我看這則訊息」「怎麼截圖」，阿嬤會回教學。
- 只用 Reply API（免費）。判斷時聊天室會顯示「輸入中」。
- 沒反應時看視窗 1 的 log：`401` = Channel secret 不對；`LINE 回覆失敗：HTTP 401` = access token 不對。
- Bedrock 限流器是每個程式各自一個：LINE bot（uvicorn）和 Streamlit 同時呼叫 Bedrock 可能撞到每秒 1 次的上限（會自動重試，只是比較慢）。
- 測試：`python tests/test_line_bot.py`（不連 LINE、不用 AWS）。

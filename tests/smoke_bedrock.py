"""真的呼叫 Bedrock 測一次：詐騙判斷 1 次＋阿嬤回覆 1 次（約 2～4 個請求，費用極低）。

執行（在專案根目錄）：python tests/smoke_bedrock.py
需要 .env 裡填好 AWS 憑證；這支程式會強制 MOCK_LLM=0，不管 .env 怎麼設。
"""

import logging
import os
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["MOCK_LLM"] = "0"  # 要在 import core 之前設定，.env 不會覆蓋它
logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

from core import bedrock  # noqa: E402
from core.grandma import grandma_reply  # noqa: E402
from core.judge import judge_message  # noqa: E402

print(f"模型：{bedrock.model_id()}　區域：{bedrock.region()}\n")

t = time.time()
r = judge_message("您好，我是投資老師的助理，保證獲利，今天內加 LINE：@demo_stock888 領飆股明牌")
print(f"[詐騙判斷] {time.time() - t:.1f} 秒\n  {r}\n")

t = time.time()
g = grandma_reply([{"role": "scammer", "content": "阿嬤妳好，我是投資老師，請匯到 822-99990000123456，戶名王小明"}])
print(f"[阿嬤回覆] {time.time() - t:.1f} 秒\n  {g['reply']}\n  情資：{g['intel']}\n")

ok = r["source"] == "llm" and g["source"] == "llm"
if ok:
    print("✅ Bedrock 正常（source 都是 llm）")
else:
    print(f"❌ 有呼叫失敗（判斷 source={r['source']}，阿嬤 source={g['source']}），請看上面的 WARNING 找原因")
sys.exit(0 if ok else 1)

"""讓 AI 阿嬤和模擬詐騙集團對打 N 場，輸出指標（下一階段實作）。

預計執行方式（在專案根目錄）：python -m simulator.run_eval --n 10

TODO（負責人：＿＿＿）
- [ ] 每場：scammer 開場 → grandma_reply → scammer_reply → … 直到 M 回合或詐騙方放棄
- [ ] 指標：
      - 平均拖延回合數
      - 情資套出率（帳號 / 戶名 / LINE ID / 網址 各自的召回率，對照劇本給的模擬資料）
      - 阿嬤洩漏個資次數（應為 0）、「完成匯款」次數（應為 0）
      - JSON 失敗率：grandma_reply 回傳 source == "fallback" 的比例
- [ ] 注意 Bedrock 每秒 1 個請求：core/bedrock.py 的限流是「單一行程」共用，
      跑 eval 時不要同時開 Streamlit 打 Bedrock
"""

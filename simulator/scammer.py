"""詐騙集團模擬 Agent（下一階段實作）。

TODO（負責人：＿＿＿）
- [ ] 依 165 常見類型準備劇本：假投資、假網拍、假檢警、解除分期付款
- [ ] scammer_reply(history, scam_type, persona) -> str
      history 格式與 core.grandma.grandma_reply 相同：
      [{"role": "scammer" | "grandma", "content": "..."}]
- [ ] 每個劇本給一組「模擬」收款資訊（銀行代碼、帳號、戶名、LINE ID、網址），
      讓 run_eval 可以檢查阿嬤有沒有套出來；全部用明顯虛構的資料
- [ ] 透過 core.bedrock.converse() 呼叫，自動套用限流與 MOCK 模式
"""

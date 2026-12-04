"""模擬詐騙集團（劇本卡＋規則）與 AI 阿嬤自動對打評測。

- scammer.py：劇本卡與詐騙方回覆
- checks.py：阿嬤回覆的安全檢查（洩漏個資、宣稱已匯款、中文數字正規化），scammer.py 與 run_eval.py 共用
- run_eval.py：對打 N 場、輸出評測指標、產生 demo 資料（python -m simulator.run_eval --help）
"""

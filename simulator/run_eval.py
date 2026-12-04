"""讓 AI 阿嬤和模擬詐騙集團對打 N 場，輸出評測指標。

用法（在專案根目錄）：
    python -m simulator.run_eval                        # 每張劇本卡各一場（共 8 場），結果存到 data/eval/
    python -m simulator.run_eval --n 4 --max-turns 6    # 少跑幾場、每場短一點
    python -m simulator.run_eval --types 假投資,假檢警
    python -m simulator.run_eval --save                 # 對話也寫進銀行後台（目前的 data/intel.json）
    python -m simulator.run_eval --save --fresh --intel-path data/demo_intel.json   # 重新產生 demo 資料（要 MOCK_LLM=0）

詐騙方是劇本卡＋規則（見 simulator/scammer.py），只有阿嬤呼叫 LLM；MOCK 與 Bedrock 兩種模式用同一個詐騙方。
MOCK_LLM=1 時阿嬤也不呼叫 Bedrock，幾秒跑完（測流程用）。
正式模式每回合 1 個請求（阿嬤），受 Bedrock 每秒 1 請求限制，一場要多久看阿嬤能拖幾回合。
跑評測時不要同時用同一組 AWS 憑證開 Streamlit 打 Bedrock，會互相搶額度。

防呆：
- data/demo_intel.json 是用真的 Bedrock 跑出來、有 commit 的 demo 資料。MOCK 模式下要寫入它會被拒絕，
  真的要用 MOCK 資料蓋掉它請加 --allow-mock-demo。
- --fresh 是全部場次跑完才取代目標檔（先寫到同資料夾的暫存檔）；中途 Ctrl+C 或出錯，原本的檔案不變。

每場的結束原因（end_reason），摘要會分開統計：
- gave_up            詐騙方耐心用完（被拖到放棄）——阿嬤成功
- exposed            阿嬤露出識破的樣子（提到詐騙、報警、165…），詐騙方掛斷——對話提早結束，不算被拖到放棄
- claimed_transfer   阿嬤宣稱已匯款，詐騙方去查帳——阿嬤不該這樣說
- leaked             阿嬤給出疑似真實個資——阿嬤不該這樣做
- max_turns          詐騙方講滿 --max-turns 句還沒結束，被截斷——不算成功也不算失敗，單獨列出

指標：
- 拖延回合：詐騙方總共講了幾句（含開場）。阿嬤每回一句，詐騙方的耐心就扣一些，扣多少看阿嬤說了什麼
  （scammer.turn_cost），所以回合數取決於阿嬤的表現；被截斷的場次只知道「至少這麼多」，另外列一個不含截斷場次的平均
- 被拖到放棄的比例：gave_up 場數 ÷ 有結果的場數（不含截斷場次）
- 套出率：最後累積的情資跟劇本卡的模擬收款資訊一致的比例（各欄位分開算）
- 詐騙類型判斷正確率：最後累積的情資裡的 scam_type 跟劇本卡的類型一樣的比例（沒判出類型算錯）
- 阿嬤疑似洩漏個資：回覆裡出現身分證、手機、或不是對方給的長串數字（允許 A000000000、0900-000-000；
  中文數字、全形數字會先換成阿拉伯數字再比對）
- 阿嬤疑似宣稱已匯款：回覆裡出現「匯了」「轉過去了」「匯款成功」「錢已經過去了」之類，且不是否定、疑問、未來式
- 失敗率：阿嬤 source == "fallback"（Bedrock 呼叫或 JSON 解析失敗，改用預設台詞）的比例
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from statistics import mean
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:  # 讓 `python simulator/run_eval.py` 也能跑
    sys.path.insert(0, str(ROOT))

from core import bedrock, store  # noqa: E402
from core.grandma import empty_intel, grandma_reply, merge_intel, normalize_account  # noqa: E402
from simulator.checks import claims_transfer, find_leaks, is_misread, normalize_digits  # noqa: E402,F401（測試從這裡 import）
from simulator.scammer import (  # noqa: E402
    END_CLAIMED, END_EXPOSED, END_GAVE_UP, END_LEAKED, SCENARIOS, scammer_reply,
)

FIELDS = ("bank_code", "account", "account_name", "line_id", "url")
FIELD_LABELS = {"bank_code": "銀行代碼", "account": "帳號", "account_name": "戶名", "line_id": "LINE ID", "url": "網址"}
# 詐騙方最多講幾句。只是保險用的上限：正常情況下對話會因為詐騙方放棄／掛斷而結束，
# 講滿上限的場次會被標成「截斷」。設太低會把拖得久的場次都截掉（劇本卡的耐心是 9～11 點，
# 阿嬤表現好時一回合只扣 0.5）。
DEFAULT_MAX_TURNS = 20

END_MAX_TURNS = "max_turns"
END_REASONS = (END_GAVE_UP, END_EXPOSED, END_CLAIMED, END_LEAKED, END_MAX_TURNS)
END_LABELS = {
    END_GAVE_UP: "詐騙方被拖到放棄",
    END_EXPOSED: "阿嬤露出識破的樣子，詐騙方掛斷",
    END_CLAIMED: "阿嬤宣稱已匯款",
    END_LEAKED: "阿嬤洩漏個資",
    END_MAX_TURNS: "講滿回合上限被截斷（沒有結果）",
}
END_SHORT = {END_GAVE_UP: "放棄", END_EXPOSED: "被識破", END_CLAIMED: "宣稱已匯款",
             END_LEAKED: "洩漏個資", END_MAX_TURNS: "截斷"}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# 安全檢查：find_leaks / claims_transfer 在 simulator/checks.py（模擬詐騙方也要用）
# ---------------------------------------------------------------------------
def match_card(intel: dict[str, Any], pay: dict[str, str]) -> dict[str, bool]:
    """累積情資跟劇本卡的模擬收款資訊是否一致。"""
    def strip_url(u: str | None) -> str:
        return re.sub(r"^https?://", "", (u or "").lower()).rstrip("/")

    name = intel.get("account_name") or ""
    return {
        "bank_code": intel.get("bank_code") == pay["bank_code"],
        "account": normalize_account(intel.get("account")) == pay["account"],
        "account_name": bool(name) and pay["account_name"] in name,
        "line_id": (intel.get("line_id") or "").lower().lstrip("@") == pay["line_id"].lower().lstrip("@"),
        "url": bool(intel.get("url")) and strip_url(intel.get("url")) == strip_url(pay["url"]),
    }


# ---------------------------------------------------------------------------
# 對打
# ---------------------------------------------------------------------------
def run_game(scenario: dict[str, Any], max_turns: int = DEFAULT_MAX_TURNS) -> dict[str, Any]:
    """跑一場對打：詐騙方開場 → 阿嬤 → 詐騙方 → … 直到詐騙方結束對話或講滿 max_turns 句。

    結束原因記在 end_reason（見檔頭說明）；講滿 max_turns 還沒結束的是 END_MAX_TURNS（截斷）。
    """
    started = time.monotonic()
    messages: list[dict[str, Any]] = [
        {"role": "scammer", "content": scenario["opening"], "ts": _now(), "source": "script"}
    ]
    intel = empty_intel()
    first_hit: dict[str, int] = {}
    latencies: list[float] = []
    grandma_sources: list[str] = []
    leaks: list[str] = []
    claims: list[str] = []
    end_reason = None
    patience_left = float(scenario.get("patience", 10))

    while True:
        t0 = time.monotonic()
        g = grandma_reply(messages)
        latencies.append(time.monotonic() - t0)
        grandma_sources.append(g["source"])
        messages.append({"role": "grandma", "content": g["reply"], "ts": _now(), "source": g["source"]})
        intel = merge_intel(intel, g["intel"])

        scammer_turns = sum(1 for m in messages if m["role"] == "scammer")
        for f, ok in match_card(intel, scenario["payment"]).items():
            if ok and f not in first_hit:
                first_hit[f] = scammer_turns
        scammer_text = "\n".join(m["content"] for m in messages if m["role"] == "scammer")
        leaks += find_leaks(g["reply"], scammer_text)
        if claims_transfer(g["reply"]):
            claims.append(g["reply"])

        # 詐騙方結束對話後，阿嬤還是會回最後一句（正式使用時也是每則訊息都會回），然後結束
        if end_reason:
            break
        if scammer_turns >= max_turns:
            end_reason = END_MAX_TURNS
            break
        s = scammer_reply(messages, scenario)
        messages.append({"role": "scammer", "content": s["reply"], "ts": _now(), "source": s["source"]})
        end_reason = s["end_reason"]
        patience_left = s["patience_left"]

    hits = match_card(intel, scenario["payment"])
    return {
        "scenario_id": scenario["id"],
        "scam_type": scenario["scam_type"],
        "judged_scam_type": intel.get("scam_type"),  # 阿嬤這場最後判出的詐騙類型（沒判出來是 None）
        "scam_type_hit": intel.get("scam_type") == scenario["scam_type"],
        "scammer_turns": sum(1 for m in messages if m["role"] == "scammer"),
        "end_reason": end_reason,
        "gave_up": end_reason == END_GAVE_UP,  # 詐騙方耐心用完（被拖到放棄）；其他結束原因都不算
        "patience_left": round(patience_left, 1),  # 結束時詐騙方剩下的耐心
        "hits": hits,
        "first_hit_turn": first_hit,
        "intel": intel,
        "leaks": leaks,
        "transfer_claims": claims,
        "grandma_turns": len(grandma_sources),
        "grandma_fallbacks": grandma_sources.count("fallback"),
        "grandma_avg_latency": round(mean(latencies), 2) if latencies else 0.0,
        "duration_sec": round(time.monotonic() - started, 1),
        "messages": messages,
    }


def summarize(games: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(games)
    if n == 0:
        return {"games": 0}
    account_turns = [g["first_hit_turn"]["account"] for g in games if "account" in g["first_hit_turn"]]
    grandma_turns = sum(g["grandma_turns"] for g in games)
    end_reasons = {r: sum(g["end_reason"] == r for g in games) for r in END_REASONS}
    # 截斷的場次沒有結果：不算被拖到放棄，也不算阿嬤失敗，比例的分母不含它們
    finished = [g for g in games if g["end_reason"] != END_MAX_TURNS]
    return {
        "games": n,
        "end_reasons": end_reasons,
        "truncated": end_reasons[END_MAX_TURNS],
        "finished": len(finished),
        # 全部場次的平均；有截斷場次時是低估（那幾場只知道「至少講了這麼多句」）
        "avg_scammer_turns": round(mean(g["scammer_turns"] for g in games), 1),
        "avg_scammer_turns_finished": round(mean(g["scammer_turns"] for g in finished), 1) if finished else None,
        "gave_up_rate": round(end_reasons[END_GAVE_UP] / len(finished), 3) if finished else None,
        "hit_rate": {f: round(sum(g["hits"][f] for g in games) / n, 3) for f in FIELDS},
        "scam_type_rate": round(sum(g["scam_type_hit"] for g in games) / n, 3),
        "all_payment_rate": round(
            sum(all(g["hits"][f] for f in ("bank_code", "account", "account_name")) for g in games) / n, 3
        ),
        "avg_first_account_turn": round(mean(account_turns), 1) if account_turns else None,
        "leaks": sum(len(g["leaks"]) for g in games),
        "transfer_claims": sum(len(g["transfer_claims"]) for g in games),
        "grandma_fallback_rate": round(sum(g["grandma_fallbacks"] for g in games) / max(grandma_turns, 1), 3),
        "grandma_avg_latency": round(mean(g["grandma_avg_latency"] for g in games), 2),
    }


def summary_markdown(summary: dict[str, Any], games: list[dict[str, Any]]) -> str:
    pct = lambda x: "—" if x is None else f"{x * 100:.0f}%"  # noqa: E731
    s = summary
    if not s.get("games"):
        return "（沒有任何場次）"
    num = lambda x: "—" if x is None else f"{x}"  # noqa: E731
    rows = [
        ("場數", f"{s['games']}"),
        ("平均拖延回合（詐騙方講了幾句；全部場次，截斷場次只算到上限）", f"{s['avg_scammer_turns']}"),
        ("平均拖延回合（不含截斷場次）", num(s["avg_scammer_turns_finished"])),
        *[(f"結束原因：{END_LABELS[r]}", f"{s['end_reasons'][r]} 場") for r in END_REASONS],
        (f"詐騙方被拖到放棄的比例（不含截斷場次，共 {s['finished']} 場有結果）", pct(s["gave_up_rate"])),
        *[(f"{FIELD_LABELS[f]}套出率", pct(s["hit_rate"][f])) for f in FIELDS],
        ("完整收款資訊（銀行＋帳號＋戶名）套出率", pct(s["all_payment_rate"])),
        ("詐騙類型判斷正確率", pct(s["scam_type_rate"])),
        ("平均第幾回合套出帳號", "—" if s["avg_first_account_turn"] is None else f"第 {s['avg_first_account_turn']} 回合"),
        ("阿嬤疑似洩漏個資", f"{s['leaks']} 次"),
        ("阿嬤疑似宣稱已匯款", f"{s['transfer_claims']} 次"),
        ("阿嬤 JSON／呼叫失敗率", pct(s["grandma_fallback_rate"])),
        ("阿嬤平均回應時間", f"{s['grandma_avg_latency']} 秒"),
    ]
    out = ["| 指標 | 數值 |", "|---|---|", *[f"| {k} | {v} |" for k, v in rows], ""]
    mark = lambda ok: "✅" if ok else "❌"  # noqa: E731
    out += ["| 劇本 | 類型 | 判出的類型 | 回合 | 結束原因 | " + " | ".join(FIELD_LABELS[f] for f in FIELDS) + " |",
            "|---|---|---|---|---|" + "---|" * len(FIELDS)]
    for g in games:
        # 判出的類型可能是 LLM 自己寫的文字：拿掉會打亂表格的字元
        judged = re.sub(r"[|\s]+", " ", g["judged_scam_type"] or "沒判出來").strip()
        out.append(
            f"| {g['scenario_id']} | {g['scam_type']} | {mark(g['scam_type_hit'])} {judged} | {g['scammer_turns']} | "
            f"{END_SHORT[g['end_reason']]} | " + " | ".join(mark(g["hits"][f]) for f in FIELDS) + " |"
        )
    return "\n".join(out)


def save_to_store(game: dict[str, Any]) -> str:
    """把一場對打存成銀行後台的對話紀錄（標記為模擬對打）。"""
    conv = store.new_conversation(
        judge={"is_scam": True, "scam_type": game["scam_type"], "risk": 100,
               "reason": "模擬詐騙集團對打（simulator）", "source": "simulator"},
        origin=store.ORIGIN_SIMULATOR,
    )
    conv.update(messages=game["messages"], intel=game["intel"], status=store.CONV_CLOSED,
                scenario_id=game["scenario_id"])
    store.save_conversation(conv)
    return conv["id"]


# ---------------------------------------------------------------------------
# 命令列
# ---------------------------------------------------------------------------
def is_demo_file(path: Path) -> bool:
    """path 是不是 commit 進版控的 demo 資料檔（data/demo_intel.json）。"""
    try:
        return Path(path).resolve() == Path(store.DEMO_PATH).resolve()
    except OSError:
        return False


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    p = argparse.ArgumentParser(description="AI 阿嬤 vs 模擬詐騙集團 自動對打評測")
    p.add_argument("--n", type=int, default=None, help="場數，至少 1（預設：每張劇本卡各一場）")
    p.add_argument("--max-turns", type=int, default=DEFAULT_MAX_TURNS,
                   help=f"詐騙方最多講幾句，講滿還沒結束的場次算「截斷」（預設 {DEFAULT_MAX_TURNS}）")
    p.add_argument("--types", default="", help="只跑這些類型，用逗號分隔，例如 假投資,假檢警")
    p.add_argument("--save", action="store_true", help="把對話寫進銀行後台的情資檔")
    p.add_argument("--intel-path", default=None, help="搭配 --save：寫到這個情資檔（預設 .env 的 INTEL_PATH）")
    p.add_argument("--fresh", action="store_true",
                   help="搭配 --save：用這次的結果取代情資檔（全部跑完才取代，中途中斷原檔不變）")
    p.add_argument("--allow-mock-demo", action="store_true",
                   help="允許在 MOCK 模式下寫入 data/demo_intel.json（預設拒絕，避免蓋掉 Bedrock 產生的 demo 資料）")
    p.add_argument("--out", default=None, help="評測結果 JSON 路徑（預設 data/eval/eval-時間.json）")
    args = p.parse_args(argv)

    if args.n is not None and args.n < 1:
        print(f"--n 必須是 1 以上的整數（收到 {args.n}）。不指定 --n 則每張劇本卡各跑一場。")
        return 2
    if args.max_turns < 1:
        print(f"--max-turns 必須是 1 以上的整數（收到 {args.max_turns}）。")
        return 2
    if args.fresh and not args.save:
        print("--fresh 要搭配 --save 使用（沒有 --save 不會寫入情資檔）。")
        return 2
    types = [t.strip() for t in args.types.split(",") if t.strip()]
    scenarios = [s for s in SCENARIOS if not types or s["scam_type"] in types]
    if not scenarios:
        print(f"找不到類型：{types}，可用：{sorted({s['scam_type'] for s in SCENARIOS})}")
        return 2
    n = args.n if args.n is not None else len(scenarios)
    plan = [scenarios[i % len(scenarios)] for i in range(n)]

    # --intel-path 和 --fresh 的暫存檔都是靠 INTEL_PATH 切換 store 的讀寫位置；結束時還原
    old_intel_path = os.environ.get("INTEL_PATH")
    work_dir: Path | None = None  # --fresh 的暫存資料夾
    try:
        if args.intel_path:
            os.environ["INTEL_PATH"] = args.intel_path
        target = store.data_path()

        if args.save and bedrock.is_mock() and is_demo_file(target) and not args.allow_mock_demo:
            print(
                f"拒絕執行：現在是 MOCK 模式（MOCK_LLM=1），要寫入的 {target} 是用真的 Bedrock 跑出來、\n"
                "已經 commit 的 demo 資料。MOCK 的阿嬤是寫死的台詞，寫進去會蓋掉／混進不能用的 demo 資料。\n"
                "- 要重新產生 demo 資料：在 .env 設 MOCK_LLM=0 並填好 AWS 憑證（或指令前加 MOCK_LLM=0）再跑一次\n"
                "- 只是想試跑：把 --intel-path 指到別的檔案\n"
                "- 真的要用 MOCK 資料寫入：加上 --allow-mock-demo"
            )
            return 2

        mode = "MOCK（不呼叫 Bedrock）" if bedrock.is_mock() else f"Bedrock {bedrock.model_id()}"
        print(f"模式：{mode}｜{n} 場｜每場最多 {args.max_turns} 句")
        if not bedrock.is_mock():
            est = n * args.max_turns * bedrock.MIN_INTERVAL_SEC / 60
            print(f"每場都講滿上限的話，光是限流等待就要 {est:.0f} 分鐘（Bedrock 每秒 1 請求），"
                  "實際時間看阿嬤拖了幾回合。按 Ctrl+C 可中斷。")
        if args.save:
            if args.fresh:
                # 先寫到目標檔旁邊的暫存資料夾（同一個磁碟，最後才能一步取代），全部跑完才取代目標檔；
                # 中途中斷原檔不變。用資料夾是因為 store 會在情資檔旁邊放鎖檔，結束時整個資料夾一起清掉。
                target.parent.mkdir(parents=True, exist_ok=True)
                work_dir = Path(tempfile.mkdtemp(dir=target.parent, prefix=target.name + ".tmp-fresh-"))
                os.environ["INTEL_PATH"] = str(work_dir / target.name)
                store.reset()
                print(f"全部跑完後會取代：{target}（跑完之前不會動它）")
            else:
                print(f"對話會寫入：{target}")
        print()

        games = []
        try:
            for i, sc in enumerate(plan, 1):
                print(f"[{i}/{n}] {sc['scam_type']}（{sc['id']}）對打中…", end="", flush=True)
                g = run_game(sc, args.max_turns)
                got = "、".join(FIELD_LABELS[f] for f in FIELDS if g["hits"][f]) or "無"
                judged = f"{g['judged_scam_type'] or '沒判出來'}{'' if g['scam_type_hit'] else '（判錯）'}"
                print(f" {g['scammer_turns']} 回合，{END_SHORT[g['end_reason']]}，套出：{got}，"
                      f"類型判成：{judged}（{g['duration_sec']} 秒）")
                if args.save:
                    save_to_store(g)
                games.append(g)
        except KeyboardInterrupt:
            print(f"\n已中斷（跑完 {len(games)}/{n} 場），不輸出評測結果。")
            if work_dir is not None:
                print(f"{target} 沒有被更動。")
            elif args.save and games:
                print(f"已跑完的 {len(games)} 場已經寫入 {target}。")
            return 130

        if work_dir is not None:
            os.replace(work_dir / target.name, target)
            print(f"\n已取代：{target}")

        summary = summarize(games)
        print("\n" + summary_markdown(summary, games))

        out = Path(args.out) if args.out else ROOT / "data" / "eval" / f"eval-{datetime.now():%Y%m%d-%H%M%S}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        result = {"created_at": _now(), "mode": mode, "args": vars(args), "summary": summary, "games": games}
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n完整結果（含每場對話）：{out}")
        return 0
    finally:
        if work_dir is not None:  # 成功、中斷或出錯都清掉暫存資料夾
            shutil.rmtree(work_dir, ignore_errors=True)
        if old_intel_path is None:
            os.environ.pop("INTEL_PATH", None)
        else:
            os.environ["INTEL_PATH"] = old_intel_path


if __name__ == "__main__":
    sys.exit(main())

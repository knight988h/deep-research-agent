"""命令行入口。

用法：
    python run.py "你的问题"
    python run.py "你的问题" --out reports --max-tokens 60000
    python run.py --demo
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")  # Windows 控制台中文乱码的常规解法
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")  # trace 走 stderr，同样要设

from src import config
from src.budget_guard import DailyLimitExceeded, today_spent
from src.config import Budget
from src.graph import run_research, to_markdown

DEMO_QUESTION = "2025 年国内大模型 API 价格战对创业公司的影响是什么"


def main() -> int:
    parser = argparse.ArgumentParser(description="Deep Research Agent")
    parser.add_argument("question", nargs="*", help="研究问题")
    parser.add_argument("--demo", action="store_true", help="用内置示例问题跑一遍")
    parser.add_argument("--out", type=str, default="", help="把报告写到该目录")
    parser.add_argument("--max-rounds", type=int, default=3)
    parser.add_argument("--max-tokens", type=int, default=40_000)
    parser.add_argument("--fast", action="store_true", help="快速档：约 15~20 秒，质量略降")
    parser.add_argument("--quiet", action="store_true", help="不打印 trace")
    parser.add_argument("--doctor", action="store_true", help="环境自检：检查 Key 与连通性")
    parser.add_argument(
        "--set-key", choices=["llm", "tavily"], metavar="llm|tavily", help="交互式写入 Key 到 .env"
    )
    args = parser.parse_args()

    if args.set_key:
        from src.setkey import set_key

        return set_key(args.set_key)

    if args.doctor:
        from src.doctor import diagnose

        return diagnose()

    question = " ".join(args.question).strip() or (DEMO_QUESTION if args.demo else "")
    if not question:
        parser.print_help()
        return 1

    budget = Budget.fast() if args.fast else Budget(max_rounds=args.max_rounds, max_tokens=args.max_tokens)
    try:
        result = run_research(question, budget=budget, verbose=not args.quiet)
    except DailyLimitExceeded as e:
        print(f"\n⛔ {e}\n", file=sys.stderr)
        print(f"   今日已花 ¥{today_spent():.2f}", file=sys.stderr)
        return 2

    print("\n" + "=" * 66)
    print(result["report"])
    print("=" * 66)
    st = result["stats"]
    print(
        f"轮次 {st['rounds']} ｜ 证据 {st['evidence_count']} 条 ｜ 来源 {st['sources']} 个 "
        f"｜ 耗时 {st['elapsed_s']}s ｜ {st['llm_calls']} 次调用 "
        f"｜ {st['tokens'] / 1000:.1f}k tokens ｜ ¥{st['cost_cny']}"
    )
    if result["mode"] == "mock":
        print("\n⚠ 当前是 MOCK 模式（未配置 API Key），内容为流程演示，不是真实研究结果。")

    if args.out:
        out_dir = Path(args.out)
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{result['run_id']}.md"
        path.write_text(to_markdown(result), encoding="utf-8")
        print(f"\n报告已保存：{path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

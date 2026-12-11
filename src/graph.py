"""状态机：把五个节点串成一次研究任务。

这里体现 agent 工程的三个硬约束，面试必讲：

1. **轮次上限**：max_rounds=3。没有它，Reflector 会一直说"还不够"。
2. **token 预算**：max_tokens=40k。超了就停在当前状态直接写作，
   而不是硬撑到失败——**降级要优雅**。
3. **每一轮都有产物**：证据是累加的，任何时刻中断都能产出报告。
   这比"跑到最后一步才输出"健壮得多。
"""

from __future__ import annotations

import time
import uuid
from pathlib import Path

from . import config
from .budget_guard import guard
from .budget_guard import add_spend
from .config import Budget
from .evidence import EvidenceStore
from .executor import execute
from .llm import build_llm
from .planner import plan, plan_gaps
from .reflector import review
from .trace import Trace
from .verifier import verify
from .writer import write

DEFAULT_LOG_DIR = Path(__file__).resolve().parent.parent / "runs"


def run_research(
    question: str,
    budget: Budget | None = None,
    log_dir: Path | None | bool = DEFAULT_LOG_DIR,
    verbose: bool = True,
    trace=None,
) -> dict:
    budget = budget or Budget()
    guard()  # 超日限额直接拒绝，不建 trace 不花钱
    run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
    # 允许外部注入 trace（网页端要用它把进度推给浏览器）
    trace = trace or Trace(run_id, log_dir if log_dir else None, verbose=verbose)
    llm = build_llm()

    trace.step("planner", f"{'[MOCK 模式]' if config.MOCK else config.LLM_MODEL} ｜ 问题：{question}")

    sub_questions = plan(llm, question, trace, budget)
    if len(sub_questions) > budget.max_sub_questions:
        trace.step("planner", f"按预算截断到前 {budget.max_sub_questions} 个子问题")
        sub_questions = sub_questions[: budget.max_sub_questions]
    store = EvidenceStore(max_evidence=budget.max_evidence)

    rounds = 0
    while rounds < budget.max_rounds:
        if budget.exhausted:
            trace.step("error", f"token 预算耗尽（{budget.tokens_used}），停止检索，直接写作")
            break
        rounds += 1
        execute(llm, sub_questions, store, trace, budget, rounds)

        if rounds >= budget.max_rounds:
            trace.step("reflect", f"已达最大轮次 {budget.max_rounds}，停止")
            break
        if len(store) == 0:
            trace.step("reflect", "一条证据都没拿到，停止补查")
            break
        # 证据已经够用就别再烧钱了——"查够了"不等于"轮次用完了"
        if budget.sufficient_evidence and len(store) >= budget.sufficient_evidence:
            trace.step(
                "reflect",
                f"证据已充足（{len(store)} 条 ≥ {budget.sufficient_evidence}），跳过补漏直接成文",
            )
            break

        gaps = review(llm, question, sub_questions, store, rounds, trace, budget)
        if not gaps:
            break
        sub_questions = plan_gaps(gaps)

    report = write(llm, question, store, trace, budget)
    report, verify_stats = verify(report, store, trace)

    # 来源过少时主动告警：1 个来源的报告看起来完整，其实是"单一信源偏听"
    if len(store.stats.sources) < 2 and len(store) > 0:
        trace.step(
            "verify",
            f"⚠ 仅 {len(store.stats.sources)} 个来源，结论可能片面（检索覆盖不足）",
        )

    summary = trace.done(budget)
    add_spend(budget.cost)

    return {
        "run_id": run_id,
        "question": question,
        "report": report,
        "evidence": [e.as_dict() for e in store.items],
        "rounds": rounds,
        "mode": "mock" if config.MOCK else "live",
        "model": config.LLM_MODEL if not config.MOCK else "mock",
        "stats": {
            "rounds": rounds,
            "elapsed_s": summary["elapsed_s"],
            "llm_calls": summary["llm_calls"],
            "tokens": summary["tokens"],
            "cost_cny": summary["cost_cny"],
            "evidence_count": len(store),
            "sources": len(store.stats.sources),
            **verify_stats,
            "rejected": {
                "substring": store.stats.rejected_substring,
                "dup": store.stats.rejected_dup,
                "short": store.stats.rejected_short,
            },
        },
        "trace_path": str(trace.path) if trace.log_dir else None,
    }


def to_markdown(result: dict) -> str:
    """把结果渲染成可发布的 Markdown（带完整来源列表）。"""
    st = result["stats"]
    head = (
        f"# {result['question']}\n\n"
        f"> 生成方式：{result['mode']} 模式 ｜ {st['rounds']} 轮检索 ｜ "
        f"{st['evidence_count']} 条证据 / {st['sources']} 个来源 ｜ "
        f"{st['elapsed_s']}s ｜ {st['tokens'] / 1000:.1f}k tokens ｜ ¥{st['cost_cny']}\n\n"
    )
    body = result["report"]
    if "## 参考来源" not in body:
        body += "\n\n## 参考来源\n\n"
        for e in result["evidence"]:
            body += f"[{e['id']}] {e['title']} — {e['url']}\n"
    return head + body + "\n"

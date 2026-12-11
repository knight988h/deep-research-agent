"""Planner：把开放问题拆成可检索的子问题。

最常见的失败不是"拆得不好"，而是**模型不按格式输出**。
所以这里的重试策略是三层：
  直接解析 → 去代码块再解析 → 正则截取 → 全部失败则降级成单问题。
降级比报错好：一个格式问题不该让整个任务失败。
"""

from __future__ import annotations

import json

from .llm import extract_json

SYSTEM = """你是研究规划器。把用户的问题拆成 3~5 个可独立检索的子问题。

要求：
1. 每个子问题不超过 25 字，必须是能直接丢进搜索引擎的短句；
2. 覆盖四个维度：现状/背景、关键数据或时间线、不同观点（必须有反方）、结论或影响；
3. 不要出现"请""帮我""分析一下"这类废话；
4. 只输出 JSON，不要解释：{"sub_questions": ["...", "..."]}"""


def plan(llm, question: str, trace, budget) -> list[str]:
    user = f"【问题】\n{question}"
    for attempt in range(1, 4):
        try:
            raw = llm.chat("planner", SYSTEM, user, budget)
            data = extract_json(raw)
            subs = data.get("sub_questions") if isinstance(data, dict) else data
            if isinstance(subs, list):
                clean = [str(s).strip() for s in subs if str(s).strip()]
                clean = [s for s in clean[:5] if 3 <= len(s) <= 60]
                if 2 <= len(clean) <= 5:
                    trace.step("planner", f"生成 {len(clean)} 个子问题（第 {attempt} 次尝试成功）")
                    for i, s in enumerate(clean, 1):
                        trace.step("planner", f"  {i}. {s}")
                    return clean
        except Exception as e:
            trace.step("planner", f"第 {attempt} 次解析失败：{e}")

    trace.step("planner", "结构化输出连续失败，降级为单问题模式")
    return [question]


def plan_gaps(gaps: list[dict]) -> list[str]:
    """把 Reflector 给出的缺口转成新的子问题列表。"""
    return [g["query"] for g in gaps if g.get("query")]

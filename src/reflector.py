"""Reflector：判断"查够了没有"。

这是 agent 区别于 pipeline 的关键——**它决定了要不要再跑一轮**。
设计上有两个防呆：
1. 要求输出"缺口 + 理由 + 新查询"三元组，不给自由文本；
2. 最多 2 个缺口、最多 2 轮补充，否则会出现"越查越觉得不够"的死循环。

面试可讲的反面案例：第一版让模型自由判断，它在"信息已经足够"时
仍然不断提出新问题，最后烧了 40 分钟。
"""

from __future__ import annotations

import json

from .llm import extract_json

SYSTEM = """你是研究反思器。判断目前收集的证据是否足以回答原问题。

只在以下情况提出缺口：
1. 原问题的核心维度（现状/数据/观点/结论）有明显空白；
2. 现有证据互相矛盾且未澄清；
3. 只有一方观点，缺少反方或限定条件。

不要因为"可以更详细"就提缺口。最多 2 条。

只输出 JSON：
{"gaps": [{"reason": "为什么缺", "query": "一句可直接搜索的新查询"}]}
足够时输出 {"gaps": []}"""


def review(llm, question: str, plan: list[str], store, round_no: int, trace, budget) -> list[dict]:
    user = (
        f"【问题】\n{question}\n\n"
        f"【轮次】\n{round_no}\n\n"
        f"【计划】\n" + "\n".join(f"- {p}" for p in plan) + "\n\n"
        f"【已收集证据】\n{store.digest()}"
    )
    try:
        raw = llm.chat("reflect", SYSTEM, user, budget)
        gaps = extract_json(raw).get("gaps", [])
    except Exception as e:
        trace.step("reflect", f"解析失败，按无缺口处理：{e}")
        return []

    gaps = [g for g in gaps if isinstance(g, dict) and g.get("query")][:2]
    if gaps:
        for g in gaps:
            trace.step("reflect", f"缺口：{g.get('reason', '')} → 补查「{g['query']}」")
    else:
        trace.step("reflect", "证据已覆盖主要维度，停止补查")
    return gaps

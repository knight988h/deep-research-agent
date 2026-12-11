"""LLM 评审（judge）：给报告打三个维度的分。

为什么 R2 要加它：
R1 的"关键词覆盖率 0.944"是废的——关键词太泛，模型说句废话就命中。
真正要回答的是"这份报告对不对"，这只能靠判断，不能靠字符串匹配。

为什么不用它替代人工：
judge 有系统性偏差（偏爱长回答、偏爱自己会写的表述），而且不同轮次之间有方差。
所以定位是「初筛 + 排序」，人工只复核分歧项——效率提升 5 倍，但最终裁决权在人。

三个维度：
- correctness：事实是否正确、是否真的回答了问题
- citation   ：引用是否支撑它标注的那句话
- completeness：是否覆盖问题的关键维度
"""

from __future__ import annotations

import json

from .llm import extract_json

SYSTEM = """你是严格的研究报告评审员。给你【问题】【证据】【报告】，按 1~5 分打分。

评分维度：
1. correctness：报告的事实陈述是否正确？是否正面回答了问题（而不是绕开）？
   5=准确且正面回答；3=部分正确但有含糊或答非所问；1=错误或完全跑题
2. citation：报告里的 [eN] 标注，是否真的被对应证据支撑？
   5=引用与结论高度吻合；3=部分引用牵强或多余；1=引用与结论无关或编造
3. completeness：是否覆盖问题的关键维度？是否只有单方面观点？
   5=覆盖全面且给了限定条件；3=主要维度有但缺反面；1=只讲了一个点

判定 verdict：pass（可直接采用）/ partial（需人工补充）/ fail（不可用）

只输出 JSON，不要解释：
{"correctness": n, "citation": n, "completeness": n, "verdict": "pass|partial|fail", "comment": "一句话指出最主要的问题"}"""


def judge_report(llm, question: str, report: str, evidence: list[dict], budget) -> dict | None:
    """返回评分 dict，失败返回 None（不让评审失败拖垮整轮评测）。"""
    # 只给 quote 片段，不给全文：既够判断引用，又省 token
    ev = json.dumps(
        [{"id": e["id"], "quote": e["quote"][:160]} for e in evidence[:12]],
        ensure_ascii=False,
    )
    user = f"【问题】\n{question}\n\n【证据】\n{ev}\n\n【报告】\n{report[:5000]}"
    try:
        raw = llm.chat("judge", SYSTEM, user, budget)
        data = extract_json(raw)
    except Exception:
        return None

    def clamp(v) -> int:
        try:
            return max(1, min(5, int(v)))
        except (TypeError, ValueError):
            return 0

    return {
        "correctness": clamp(data.get("correctness")),
        "citation": clamp(data.get("citation")),
        "completeness": clamp(data.get("completeness")),
        "verdict": str(data.get("verdict", "partial")).lower(),
        "comment": str(data.get("comment", ""))[:200],
    }

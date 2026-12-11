"""Verifier：删掉无支撑的句子，并把"过强的结论"降级。

v0 只检查引用编号是否存在——太弱，编号存在不等于引用对。
R3 加两条规则（都能用规则做，不必上模型）：

1. **强度降级**：结论里出现"所有/全部/必然"，而证据原文是"部分/可能/往往"，
   就把结论降一档。典型错误：原文"部分厂商降价"，报告写"所有厂商降价"。
2. **多引用检测**：一句话挂 3 个引用，通常是凑数，先计数，人工抽检时重点看。

为什么不直接删句：
删掉会丢失真实信息。软化（"所有"→"多数"）既保留了内容，又纠正了夸大。
这是"最小干预"原则——**能改一个词，就不要删一整句。**
"""

from __future__ import annotations

import re

CITE = re.compile(r"\[(e\d+)\]")

# 强断言 → 软化词。只在证据本身是"部分/可能"时才替换
SOFTEN = {
    "所有": "多数",
    "全部": "大部分",
    "一律": "通常",
    "必然": "往往",
    "一定": "通常",
    "完全": "基本",
    "任何": "多数",
    "从不": "很少",
    "绝对": "通常",
    "唯一": "主要",
}

# 证据里出现这些词，说明原文本身是留有余地的
HEDGE = ["部分", "有些", "多数", "一些", "可能", "或许", "通常", "往往", "不少", "个别", "主要", "大概率", "并非全部"]


def verify(report: str, store, trace) -> tuple[str, dict]:
    valid_ids = store.ids()
    kept: list[str] = []
    dropped = invalid = softened = multi = 0
    soft_examples: list[str] = []

    for line in report.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.startswith(">"):
            kept.append(line)
            continue

        # 参考来源是列表不是论断，别把它算成"多引用句"
        if s.startswith("- [e") or s.startswith("[e") or "http" in s:
            kept.append(line)
            continue

        cited = CITE.findall(s)
        good = [c for c in cited if c in valid_ids]
        invalid += len(cited) - len(good)

        if not good:
            if len(s) >= 12:
                dropped += 1  # 长句且无引用 = 无依据的陈述
            else:
                kept.append(line)
            continue

        if len(good) > 2:
            multi += 1

        # 强度降级：只看第一个引用，且证据确实是留有余地的
        ev = store.by_id(good[0])
        if ev:
            hits = [w for w in SOFTEN if w in s]
            q = ev.quote or ""
            quote_is_absolute = any(w in q for w in SOFTEN)
            quote_is_hedged = any(h in q for h in HEDGE)
            if hits and quote_is_hedged and not quote_is_absolute:
                for w in hits:
                    s = s.replace(w, SOFTEN[w])
                softened += len(hits)
                if len(soft_examples) < 2:
                    soft_examples.append(f"{hits[0]} → {SOFTEN[hits[0]]}")

        kept.append(s)

    text = "\n".join(kept).strip()
    if not text or len(CITE.findall(text)) == 0:
        text = "现有资料无法充分回答此问题（生成内容未通过引用校验）。"

    stats = {
        "dropped_sentences": dropped,
        "invalid_citations": invalid,
        "softened_claims": softened,
        "multi_citation_sentences": multi,
    }
    extra = f"，软化 {softened} 处过强表述" if softened else ""
    trace.step("verify", f"删除 {dropped} 句无支撑，修正 {invalid} 处无效引用{extra}，{multi} 句多引用")
    if soft_examples:
        trace.step("verify", "  例：" + " / ".join(soft_examples))
    return text, stats

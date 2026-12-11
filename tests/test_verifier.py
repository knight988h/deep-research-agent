"""Verifier 的单元测试（零依赖，直接 python 跑）。

为什么这个项目要有测试：
校验逻辑是整个 agent 的"守门员"，它错了，报告就会带着幻觉发出去，
而且**不会报错**——只会安静地变差。这种地方必须有测试。

运行：python tests/test_verifier.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.evidence import Evidence
from src.verifier import verify


class FakeStore:
    """只实现 verifier 用到的两个方法。"""

    def __init__(self, items: list[Evidence]):
        self._items = items

    def ids(self) -> set[str]:
        return {e.id for e in self._items}

    def by_id(self, eid: str) -> Evidence | None:
        return next((e for e in self._items if e.id == eid), None)


class QuietTrace:
    def step(self, *a, **k) -> None:
        pass


def ev(eid: str, quote: str) -> Evidence:
    return Evidence(id=eid, claim="claim", quote=quote, url="https://x.test", title="t")


def test_soften_absolute_claim() -> None:
    """原文是"部分"，结论写"所有" → 必须降级。"""
    store = FakeStore([ev("e1", "部分厂商宣布下调价格，幅度不一")])
    report = "所有厂商都宣布下调了价格 [e1]。"
    out, stats = verify(report, store, QuietTrace())
    assert "所有厂商" not in out, out
    assert "多数厂商" in out, out
    assert stats["softened_claims"] == 1
    print("✓ 强度降级：所有 → 多数")


def test_keep_when_quote_is_absolute() -> None:
    """原文本身就是"全部"，不许降级——降级会造成反向失真。"""
    store = FakeStore([ev("e1", "全部产品线均已停止支持")])
    report = "全部产品线均已停止支持 [e1]。"
    out, stats = verify(report, store, QuietTrace())
    assert "全部" in out, out
    assert stats["softened_claims"] == 0
    print("✓ 原文绝对时不降级（避免过度修正）")


def test_drop_uncited_sentence() -> None:
    store = FakeStore([ev("e1", "某型号支持 12 个月保修")])
    report = "这是有依据的结论 [e1]。\n这是一句没有任何引用支撑的长句子内容。"
    out, stats = verify(report, store, QuietTrace())
    assert "没有任何引用" not in out
    assert stats["dropped_sentences"] == 1
    print("✓ 删除无引用长句")


def test_invalid_citation() -> None:
    store = FakeStore([ev("e1", "某型号支持 12 个月保修")])
    report = "这个说法引用了一个不存在的编号 [e99]。"
    out, stats = verify(report, store, QuietTrace())
    assert stats["invalid_citations"] == 1
    assert "无法充分回答" in out  # 全被删光时给兜底话术
    print("✓ 无效引用被识别")


def test_reference_list_not_counted_as_multi() -> None:
    store = FakeStore([ev("e1", "x" * 20), ev("e2", "y" * 20)])
    report = "结论一句 [e1]。\n\n## 参考来源\n- [e1][e2] 某文章 — https://a.test\n"
    out, stats = verify(report, store, QuietTrace())
    assert stats["multi_citation_sentences"] == 0, stats
    print("✓ 参考来源列表不算多引用")


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
    print(f"\n{len(tests)} 个用例全部通过")

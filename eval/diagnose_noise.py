"""诊断：R3 的"变差"到底是真变差，还是评测噪声？

两件事：
1. 对比 R2 / R3 的报告长度与结构（800 字限制是不是把内容砍没了）
2. 同一份报告重复评 3 次，看 judge 自己的波动有多大

如果 judge 的波动 ≥ 版本差异，那 R3 的结论根本不成立——
需要加样本或重复取均值，而不是继续调 prompt。
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config import Budget  # noqa: E402
from src.judge import judge_report  # noqa: E402
from src.llm import build_llm  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def load(p: str) -> dict:
    return json.loads(Path(p).read_text(encoding="utf-8"))


def main() -> int:
    r2 = load("eval/results/latest.json")
    r3 = load("eval/results/r3.json")

    print("=== 1. 报告篇幅对比 ===")
    for name, data in (("R2", r2), ("R3", r3)):
        items = [r for r in data["items"] if "report" in r]
        lens = [len(r["report"]) for r in items]
        print(f"{name}: 平均 {sum(lens) / len(lens):.0f} 字，最短 {min(lens)}，最长 {max(lens)}")

    print("\n=== 2. judge 自噪声（同一份报告重复评 3 次） ===")
    llm = build_llm()
    picks = [r for r in r3["items"] if "report" in r and r.get("coverage") is not None][:3]
    all_deltas = []
    for r in picks:
        scores = []
        for _ in range(3):
            s = judge_report(llm, r["question"], r["report"], r["_evidence"], Budget())
            if s:
                scores.append((s["correctness"], s["citation"], s["completeness"], s["verdict"]))
        if not scores:
            continue
        corr = [x[0] for x in scores]
        cit = [x[1] for x in scores]
        print(
            f"{r['id']}: 正确性 {corr} 极差 {max(corr) - min(corr)} ｜ "
            f"引用 {cit} 极差 {max(cit) - min(cit)} ｜ verdict {[x[3] for x in scores]}"
        )
        all_deltas += [max(corr) - min(corr), max(cit) - min(cit)]

    print("\n=== 3. 版本差异 vs 噪声 ===")
    s2, s3 = r2["summary"], r3["summary"]
    for key, label in (("correctness", "正确性"), ("citation", "引用"), ("completeness", "完整性")):
        diff = s3[key] - s2[key]
        noise = statistics.mean(all_deltas) if all_deltas else 0
        verdict = "差异 < 噪声，不显著" if abs(diff) < noise else "差异可能真实"
        print(f"{label}: R2 {s2[key]} → R3 {s3[key]}（{diff:+.2f}）｜ 噪声均值 {noise:.2f}｜ {verdict}")

    print("\n结论提示：如果最大极差 ≥ 版本间差异，说明 10 题的样本量撑不起这种比较，")
    print("需要扩大到 30 题，或每题重复 3 次取均值。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

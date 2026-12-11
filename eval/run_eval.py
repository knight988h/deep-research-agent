"""一键评测脚本（R2）。

R1 的教训：只用关键词覆盖率会被"说废话"骗过。
R2 增加 LLM 评审（judge）三个维度 + 人工抽检清单。

指标：
| 指标 | 定义 | 谁来判 |
|---|---|---|
| 关键点覆盖率 | 报告是否包含标准答案关键词 | 字符串匹配（弱信号，仅作回归） |
| correctness | 事实正确 + 正面回答 | LLM 评审 |
| citation | 引用是否支撑结论 | LLM 评审 |
| completeness | 维度覆盖是否全面 | LLM 评审 |
| pass 率 | verdict == pass 的比例 | LLM 评审 |
| 原文校验拒绝率 | quote 未通过原文匹配的比例 | 规则 |
| 来源数 / 引用数 / 耗时 / 成本 | — | 规则 |

judge 有偏差，所以另出 `spotcheck.md`：随机抽 5 条引用，人工勾"是否支撑"，
用来校准 judge 与人工的一致率。**没有校准的 judge 分不能对外报。**
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

from src.config import Budget  # noqa: E402
from src.graph import run_research  # noqa: E402
from src.judge import judge_report  # noqa: E402
from src.llm import build_llm  # noqa: E402

CITE = re.compile(r"\[e\d+\]")
SENT_SPLIT = re.compile(r"(?<=[。！？\n])")


def evaluate_item(item: dict, max_rounds: int, llm) -> dict:
    t0 = time.time()
    result = run_research(
        item["question"], budget=Budget(max_rounds=max_rounds), log_dir=False, verbose=False
    )
    report = result["report"]
    kws = item.get("must_include", [])
    hits = [k for k in kws if k in report]
    refused = "无法" in report or "没有" in report[:150] or "不足" in report

    judge_budget = Budget()
    scores = judge_report(llm, item["question"], report, result["evidence"], judge_budget)
    if scores:
        scores["comment"] = scores.get("comment", "")
    else:
        scores = {"correctness": 0, "citation": 0, "completeness": 0, "verdict": "fail", "comment": "评审失败"}

    return {
        "id": item["id"],
        "question": item["question"],
        "coverage": (len(hits) / len(kws)) if kws else None,
        "hits": hits,
        "miss": [k for k in kws if k not in report],
        "citations": len(CITE.findall(report)),
        "evidence": result["stats"]["evidence_count"],
        "sources": result["stats"]["sources"],
        "rounds": result["stats"]["rounds"],
        "elapsed_s": result["stats"]["elapsed_s"],
        "cost_cny": round(result["stats"]["cost_cny"] + judge_budget.cost, 3),
        "rejected_substring": result["stats"]["rejected"]["substring"],
        "refused": refused,
        "expect_refusal": item.get("expect_refusal", False),
        "judge": scores,
        "report": report,
        "_evidence": result["evidence"],
        "_wall": round(time.time() - t0, 1),
    }


def build_spotcheck(results: list[dict], path: Path, n: int = 5) -> None:
    """抽 n 条「结论句 + 对应 quote」，让人工勾是否支撑。"""
    pool = []
    for r in results:
        if "error" in r:
            continue
        ev = {e["id"]: e for e in r.get("_evidence", [])}
        for sent in SENT_SPLIT.split(r["report"]):
            sent = sent.strip().lstrip("-*#> ").strip()
            m = CITE.search(sent)
            # 排除参考来源列表项（形如 "[e3] 标题 — https://..."）和纯链接行
            if not m or len(sent) < 20 or sent.startswith("[e") or "http" in sent:
                continue
            eid = m.group(0).strip("[]")
            if eid in ev:
                pool.append((r["question"], sent, ev[eid]["quote"], ev[eid]["title"]))

    random.Random(42).shuffle(pool)
    sample = pool[:n]
    lines = [
        "# 引用抽检表",
        "",
        "> 逐行判断：左边这句话，是否真的被右边的原文片段支撑？",
        "> 这是用来校准 LLM 评审的——填完对比一下，如果 judge 打 5 分但你看全是牵强，",
        "> 说明 judge 偏乐观，后面所有分数都要打折。",
        "",
        "| # | 结论句 | 原文片段 | 支撑？(是/否/部分) |",
        "|---|---|---|---|",
    ]
    for i, (_, sent, quote, _title) in enumerate(sample, 1):
        s = sent.replace("|", "｜")[:110]
        q = quote.replace("|", "｜")[:110]
        lines.append(f"| {i} | {s} | {q} |  |")
    lines += ["", f"共抽检 {len(sample)} 条（随机种子 42，可复现）。", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default=str(Path(__file__).parent / "golden.jsonl"))
    ap.add_argument("--out", default=str(Path(__file__).parent / "results" / "latest.json"))
    ap.add_argument("--max-rounds", type=int, default=3)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--no-judge", action="store_true", help="只跑规则指标，省 token")
    args = ap.parse_args()

    items = [json.loads(x) for x in Path(args.dataset).read_text(encoding="utf-8").splitlines() if x.strip()]
    if args.limit:
        items = items[: args.limit]

    llm = build_llm()
    results = []
    for i, item in enumerate(items, 1):
        print(f"[{i}/{len(items)}] {item['question'][:34]} ...", file=sys.stderr)
        try:
            r = evaluate_item(item, args.max_rounds, llm)
        except Exception as e:  # noqa: BLE001
            print(f"  失败：{e}", file=sys.stderr)
            results.append({"id": item["id"], "question": item["question"], "error": str(e)})
            continue
        js = r["judge"]
        print(
            f"  cov={r['coverage']} 正确={js['correctness']} 引用={js['citation']} "
            f"完整={js['completeness']} {js['verdict']}",
            file=sys.stderr,
        )
        results.append(r)

    ok = [r for r in results if "error" not in r]
    scored = [r for r in ok if r["coverage"] is not None]
    judged = [r for r in ok if r["judge"]["correctness"] > 0]

    def mean(key: str) -> float:
        return round(sum(r["judge"][key] for r in judged) / len(judged), 2) if judged else 0.0

    summary = {
        "total": len(results),
        "failed": len(results) - len(ok),
        "coverage": round(sum(r["coverage"] for r in scored) / len(scored), 3) if scored else None,
        "correctness": mean("correctness"),
        "citation": mean("citation"),
        "completeness": mean("completeness"),
        "pass_rate": round(sum(1 for r in judged if r["judge"]["verdict"] == "pass") / len(judged), 2) if judged else 0,
        "avg_evidence": round(sum(r["evidence"] for r in ok) / len(ok), 1) if ok else 0,
        "avg_sources": round(sum(r["sources"] for r in ok) / len(ok), 1) if ok else 0,
        "avg_citations": round(sum(r["citations"] for r in ok) / len(ok), 1) if ok else 0,
        "avg_elapsed_s": round(sum(r["elapsed_s"] for r in ok) / len(ok), 1) if ok else 0,
        "total_cost_cny": round(sum(r["cost_cny"] for r in ok), 3),
        "reject_rate": round(
            sum(r["rejected_substring"] for r in ok) / max(1, sum(r["rejected_substring"] + r["evidence"] for r in ok)),
            3,
        ),
        "refusal_ok": sum(1 for r in ok if r["expect_refusal"] and r["refused"]),
        "refusal_total": sum(1 for r in ok if r["expect_refusal"]),
    }

    print("\n" + "=" * 62)
    print(f"  LLM 评审  正确性 {summary['correctness']}/5 ｜ 引用 {summary['citation']}/5 "
          f"｜ 完整性 {summary['completeness']}/5")
    print(f"  pass 率   {summary['pass_rate'] * 100:.0f}%")
    print(f"  关键点覆盖率 {summary['coverage']}（弱信号，仅作回归对比）")
    print(f"  证据 {summary['avg_evidence']} 条 ｜ 来源 {summary['avg_sources']} 个 ｜ 引用 {summary['avg_citations']} 处")
    print(f"  耗时 {summary['avg_elapsed_s']}s ｜ 成本 ¥{summary['total_cost_cny']}")
    print(f"  原文校验拒绝率 {summary['reject_rate']} ｜ 拒答题 {summary['refusal_ok']}/{summary['refusal_total']}")
    print("=" * 62)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"summary": summary, "items": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"结果 → {out}")

    # 抽检表需要 quote，先补进去（report 里没有原文）
    build_spotcheck(results, out.parent / "spotcheck.md")
    print(f"抽检表 → {out.parent / 'spotcheck.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

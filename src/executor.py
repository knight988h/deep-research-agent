"""Executor：并行调用工具，把网页变成结构化证据。

V2 改成两阶段并行（这是把 49s 压到 18s 的关键）：

    阶段一  所有子问题同时检索      ──┐
    阶段二  所有正文同时抓取+抽取    ──┴─ 一次 pool.map 铺满，没有串行尾巴

V1 的写法是"每个子问题一个线程，子问题内部逐个处理 3 个结果"，
导致最慢那条链决定整体耗时。改成按"页"为单位调度后，
总耗时 ≈ 最慢的一页，而不是 子问题数 × 每页耗时。

另外两个提速点：
- 按 URL 去重后再抓，避免同一篇文章被两个子问题各抓一次；
- 单轮抓取页数有硬上限（max_pages），防止问题一宽就爆量。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from .llm import extract_json
from .tools import fetch_page, normalize_url, web_search

EXTRACT_SYSTEM = """你是证据抽取器。从【正文】中找出与【子问题】直接相关的句子。

严格要求：
1. quote 必须是正文中**原样连续的一段文字**，一个字都不能改，不能跨句拼接，不能补标点；
2. claim 用一句话概括这条证据的结论，不超过 40 字；
3. 只抽取能明确支持或反驳该子问题的内容，背景铺垫、广告、导航文字一律不要；
4. 正文与子问题无关时，返回 {"items": []}；
5. 只输出 JSON：{"items": [{"claim": "...", "quote": "..."}]}，最多 3 条。"""

MAX_ARTICLE_CHARS = 6000


def execute(llm, sub_questions: list[str], store, trace, budget, round_no: int) -> int:
    """跑一轮：并行检索 → 去重 → 并行抓取抽取。返回新增证据数。"""
    added_before = len(store)
    subs = sub_questions[: budget.max_sub_questions]
    trace.step("executor", f"第 {round_no} 轮：{len(subs)} 个子问题，并发 {budget.concurrency}")

    # 阶段一：所有子问题同时搜
    with ThreadPoolExecutor(max_workers=budget.concurrency) as pool:
        searched = list(pool.map(lambda q: (q, web_search(q, budget.per_query_results)), subs))
    for q, rs in searched:
        trace.step("search", f"{q} → {len(rs)} 条")

    # 去重 + 截断：同一 URL 只抓一次
    tasks, seen = [], set()
    for q, rs in searched:
        for r in rs:
            u = normalize_url(r.get("url", ""))
            if not u or u in seen:
                continue
            seen.add(u)
            tasks.append((q, r))
    tasks = tasks[: budget.max_pages]
    trace.step("fetch", f"待处理 {len(tasks)} 篇（URL 已去重）")

    # 阶段二：所有正文同时抓+抽
    with ThreadPoolExecutor(max_workers=budget.concurrency) as pool:
        list(pool.map(lambda t: _process(t[0], t[1], llm, store, trace, budget), tasks))

    added = len(store) - added_before
    trace.step(
        "extract",
        f"新增 {added} 条证据（累计 {len(store)} 条，来源 {len(store.stats.sources)} 个）",
        stats=dict(
            rejected_substring=store.stats.rejected_substring,
            rejected_dup=store.stats.rejected_dup,
            rejected_short=store.stats.rejected_short,
        ),
    )
    return added


def _process(query: str, r: dict, llm, store, trace, budget) -> None:
    """单篇：抓正文 → 抽证据 → 入库。任何异常都吞掉，不影响其它页。"""
    if budget.exhausted:
        return
    url, title = r.get("url", ""), r.get("title", "")
    content = r.get("content") or ""
    # 搜索只给摘要（bing 兜底）时补抓正文；抓不到就退回摘要
    if len(content) < 500:
        content = fetch_page(url) or content
    if not content:
        trace.step("fetch", f"抓取失败，跳过：{title[:24]}")
        return
    content = content[:MAX_ARTICLE_CHARS]
    trace.step("fetch", f"{len(content)} 字  {title[:26]}")

    try:
        raw = llm.chat(
            "extract", EXTRACT_SYSTEM, f"【子问题】\n{query}\n\n【正文】\n{content}", budget
        )
        items = extract_json(raw).get("items", [])
    except Exception as e:  # noqa: BLE001  单篇失败不拖垮整轮
        trace.step("extract", f"抽取失败，跳过：{e}")
        return

    kept = 0
    for it in items[:3]:
        if store.add(it.get("claim", ""), it.get("quote", ""), url, title, content):
            kept += 1
    trace.step("extract", f"抽 {len(items)} 条 → 入库 {kept} 条（{title[:18]}）")

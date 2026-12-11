"""连通性自检：配好 Key 后先跑这个，别直接跑完整任务。

第一次跑真实模式，90% 的问题出在这里：
- Key 没读到（.env 放错位置 / 名字拼错）
- base_url 少了 /v1
- 模型名不对
- 余额不足 / 区域限制
- 搜索额度用完

逐项 ping 一遍，把原始错误打出来，比在 agent 里报"抽取失败"好排查得多。
"""

from __future__ import annotations

import sys

from . import config
from .config import Budget, est_tokens
from .tools import web_search


def _line(ok: bool, title: str, detail: str = "") -> None:
    mark = "✓" if ok else "✗"
    print(f"  {mark} {title}" + (f"  {detail}" if detail else ""))


def diagnose() -> int:
    print("\n=== 环境自检 ===\n")

    print("配置：")
    _line(bool(config.LLM_API_KEY), "LLM_API_KEY", "已设置" if config.LLM_API_KEY else "缺失（必需）")
    if config.SEARCH_PROVIDER == "tavily":
        _line(bool(config.TAVILY_API_KEY), "TAVILY_API_KEY", "已设置")
    else:
        _line(True, "搜索源", "bing 免 Key 兜底（只有摘要，质量低于 Tavily）")
    print(f"    base_url = {config.LLM_BASE_URL}")
    print(f"    model    = {config.LLM_MODEL}")
    if config.EXTRACT_MODEL != config.LLM_MODEL:
        print(f"    抽取模型 = {config.EXTRACT_MODEL}（便宜档）")
    else:
        print("    抽取模型 = 与大模型相同（想省钱可设 EXTRACT_MODEL）")
    print(f"    provider = {config.SEARCH_PROVIDER}")

    from .budget_guard import check_limit, today_runs

    ok_daily, spent, limit = check_limit()
    if limit > 0:
        flag = "✓" if ok_daily else "✗"
        print(f"  {flag} 今日花费 ¥{spent:.2f} / 上限 ¥{limit:.2f}（{today_runs()} 次）")
    else:
        print(f"    今日花费 ¥{spent:.2f}（未设上限）")

    print(f"    模式     = {'MOCK（缺大模型 Key，跳过真实调用）' if config.MOCK else 'LIVE'}")

    if config.MOCK:
        print("\n结论：缺大模型 Key，当前会跑 mock 假数据。")
        print("      在 .env 里填 LLM_API_KEY 后重试；搜索没 Key 也能跑（自动走 bing）。")
        return 1

    print("\n[1/2] 测试大模型...")
    from .llm import LLMError, RealLLM

    llm = RealLLM()
    budget = Budget()
    try:
        reply = llm.chat(
            "ping",
            "你是连通性测试助手。",
            "只回复两个字：收到",
            budget,
        )
        _line(True, "大模型可用", f'返回「{reply.strip()[:20]}」 {budget.tokens_used} tokens')
    except LLMError as e:
        _line(False, "大模型调用失败")
        print(f"      原因：{e}")
        _suggest_llm(str(e))
        return 1
    except Exception as e:  # noqa: BLE001
        _line(False, "大模型调用异常", str(e))
        return 1

    print("\n[2/2] 测试搜索...")
    try:
        results = web_search("人工智能", max_results=1)
        if results:
            _line(True, f"搜索可用（{config.SEARCH_PROVIDER}）", f"拿到 {len(results)} 条：{results[0]['title'][:30]}")
            if config.SEARCH_PROVIDER == "bing" and len(results[0].get("content", "")) < 200:
                print("      提示：bing 兜底只返回摘要，正文要靠 fetch_page 抓。")
                print("      想要更稳的结果，配置 TAVILY_API_KEY 即可自动切换。")
        else:
            _line(False, "搜索返回空")
            print("      Key 无效、额度用完，或网络被拦。按 provider 排查。")
            return 1
    except Exception as e:  # noqa: BLE001
        _line(False, "搜索异常", str(e))
        return 1

    print("\n结论：全部通过，可以跑真实任务了。")
    print('      python run.py "你的问题"')
    return 0


def _suggest_llm(err: str) -> None:
    """按错误类型给具体建议，比让人自己猜快得多。"""
    low = err.lower()
    if "401" in err or "unauthorized" in low or "invalid api key" in low:
        print("      → Key 无效。去控制台重新复制，注意前后不要有空格或引号。")
    elif "402" in err or "insufficient" in low or "balance" in low:
        print("      → 余额不足。去 platform.deepseek.com 的「用量」页充值，")
        print("        或者换一个免费模型（见 README 的零成本方案）。")
    elif "404" in err:
        print("      → 路径或模型名不对。检查 LLM_BASE_URL 是否以 /v1 结尾，")
        print("        以及 LLM_MODEL 是否是该平台真实存在的模型 ID。")
    elif "429" in err or "rate" in low:
        print("      → 限流或余额不足。检查账户余额，或降低并发。")
    elif "timeout" in low or "timed out" in low:
        print("      → 超时。可能需要代理，或把 LLM_TIMEOUT 调大。")
    elif "certificate" in low or "ssl" in low:
        print("      → 证书问题。公司网络/代理拦截，试试换网络。")
    else:
        print("      → 把上面这行原始错误发给我。")

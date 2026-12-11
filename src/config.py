"""全局配置：环境变量加载 + 预算参数。

为什么不用 python-dotenv：零依赖是这个项目的第一原则，
标准库 20 行就能搞定 .env 解析。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"


def _load_env() -> None:
    """极简 .env 解析：KEY=VALUE，忽略注释与空行。已存在的真实环境变量优先。"""
    if not ENV_FILE.exists():
        return
    for raw in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


_load_env()

# ---- 模型 ----
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1").rstrip("/")
LLM_MODEL = os.getenv("LLM_MODEL", "deepseek-chat")
LLM_TIMEOUT = int(os.getenv("LLM_TIMEOUT", "60"))

# 抽取角色单独用便宜模型：抽取占全部调用量的 7 成，但它只需要"照原文摘句子"
EXTRACT_MODEL = os.getenv("EXTRACT_MODEL", "").strip() or LLM_MODEL

# ---- 搜索 ----
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "")

# 搜索源：tavily（推荐，需 Key） / bing（免 Key 兜底，只有摘要）
SEARCH_PROVIDER = (os.getenv("SEARCH_PROVIDER", "").strip().lower() or
                   ("tavily" if TAVILY_API_KEY else "bing"))

# ---- 计价（元 / 百万 token），改这里就能重算成本 ----
PRICE_IN = float(os.getenv("PRICE_IN", "2.0"))
PRICE_OUT = float(os.getenv("PRICE_OUT", "8.0"))
PRICE_IN_EXTRACT = float(os.getenv("PRICE_IN_EXTRACT", str(PRICE_IN)))
PRICE_OUT_EXTRACT = float(os.getenv("PRICE_OUT_EXTRACT", str(PRICE_OUT)))

# ---- 每日花费上限（元），0 = 不限制但照常记账 ----
DAILY_LIMIT = float(os.getenv("DAILY_LIMIT", "3.0"))

# 只要有大模型 Key 就能跑真实模式；搜索没 Key 时自动退到 bing
MOCK = not LLM_API_KEY


@dataclass
class Budget:
    """一次研究任务的硬预算。

    面试点：agent 和 demo 的分界线就是"有没有硬上限"。
    没有预算控制的 agent，遇到一个含糊的问题能烧掉几十块钱。

    内部流式界面的默认档是 Budget.fast()——演示要的是"几十秒出结果"，
    而不是"跑满三分钟"。**速度和质量是显式交换的，不是意外。**
    """

    max_rounds: int = 3          # 最多追几轮（初查 1 轮 + 补漏 2 轮）
    max_tokens: int = 40_000     # 整个任务的总 token 上限
    max_evidence: int = 40       # 证据条数上限，防止上下文爆炸
    per_query_results: int = 3   # 每个子问题取几条搜索结果
    concurrency: int = 4         # 并行检索路数
    max_pages: int = 20          # 单轮最多抓几篇正文
    max_sub_questions: int = 5   # Planner 产出超过就截断
    sufficient_evidence: int = 0  # 证据够这个数就不补漏（0 = 不启用）

    tokens_used: int = 0
    llm_calls: int = 0
    cost: float = 0.0
    trace: list = field(default_factory=list)

    @classmethod
    def fast(cls) -> "Budget":
        """演示档：约 15~20 秒出结果，质量略降。"""
        return cls(
            max_rounds=2,
            max_tokens=20_000,
            max_evidence=18,
            per_query_results=2,
            concurrency=8,
            max_pages=8,
            max_sub_questions=4,
            sufficient_evidence=15,
        )

    def spend(self, tokens_in: int, tokens_out: int, price_in: float | None = None,
              price_out: float | None = None) -> None:
        pin = price_in if price_in is not None else PRICE_IN
        pout = price_out if price_out is not None else PRICE_OUT
        self.llm_calls += 1
        self.tokens_used += tokens_in + tokens_out
        self.cost += tokens_in / 1e6 * pin + tokens_out / 1e6 * pout

    @property
    def exhausted(self) -> bool:
        return self.tokens_used >= self.max_tokens


def est_tokens(text: str) -> int:
    """粗略 token 估算：中文按 1 字 1 token，英文按 4 字符 1 token。

    精确计数要调 tokenizer，这里只用于预算控制，误差 20% 可接受。
    """
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return max(1, int(cjk + other / 4))

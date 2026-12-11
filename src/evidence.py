"""证据库：整个项目最核心的模块。

三条规则（面试时按这个顺序讲）：

1. **quote 必须是原文连续片段**——入库时用归一去空白后的子串匹配校验，
   对不上就丢弃。这一条直接消灭了"模型自己编一段话当证据"。
2. **去重**——同一句话从三个网站抄来，只留一条。否则证据很多、来源很少。
3. **有上限**——证据不是越多越好，超过预算的上下文会稀释检索效果，
   还会让 Writer 抓不住重点。
"""

from __future__ import annotations

import hashlib
import re
import threading
from dataclasses import asdict, dataclass, field


def _norm(text: str) -> str:
    """归一化：去掉所有空白和零宽字符。

    中文网页经常在句子中间插入换行或空格，直接 `quote in text` 会误判为不一致。
    """
    return re.sub(r"[\s\u200b\u200c\u200d\ufeff]+", "", text or "")


@dataclass
class Evidence:
    id: str
    claim: str      # 一句话结论
    quote: str      # 原文片段（用于校验与展示）
    url: str
    title: str

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class StoreStats:
    added: int = 0
    rejected_substring: int = 0   # quote 不在原文里
    rejected_short: int = 0       # 太短，没有信息量
    rejected_dup: int = 0         # 重复
    rejected_cap: int = 0         # 超过上限
    sources: set = field(default_factory=set)


class EvidenceStore:
    def __init__(self, max_evidence: int = 40, min_quote_len: int = 15):
        self.items: list[Evidence] = []
        self.max_evidence = max_evidence
        self.min_quote_len = min_quote_len
        self.stats = StoreStats()
        self._seen: set[str] = set()
        self._lock = threading.Lock()

    # ---- 写入 ----
    def add(self, claim: str, quote: str, url: str, title: str, source_text: str) -> Evidence | None:
        """返回 Evidence 表示入库成功，None 表示被拒（原因记在 stats）。"""
        claim, quote = (claim or "").strip(), (quote or "").strip()
        with self._lock:
            if len(quote) < self.min_quote_len:
                self.stats.rejected_short += 1
                return None
            if _norm(quote) not in _norm(source_text):
                # 关键校验：模型改写过的不算证据
                self.stats.rejected_substring += 1
                return None
            key = hashlib.md5(_norm(quote)[:80].encode()).hexdigest()
            if key in self._seen:
                self.stats.rejected_dup += 1
                return None
            if len(self.items) >= self.max_evidence:
                self.stats.rejected_cap += 1
                return None

            self._seen.add(key)
            ev = Evidence(id=f"e{len(self.items) + 1}", claim=claim or quote[:40], quote=quote, url=url, title=title)
            self.items.append(ev)
            self.stats.added += 1
            self.stats.sources.add(url)
            return ev

    # ---- 读取 ----
    def __len__(self) -> int:
        return len(self.items)

    def to_prompt_json(self, limit: int | None = None) -> str:
        """给 Writer 用的紧凑 JSON。只给 claim/quote/url/title，不给原始正文。"""
        import json

        items = self.items[: limit or self.max_evidence]
        return json.dumps([e.as_dict() for e in items], ensure_ascii=False)

    def digest(self, max_chars: int = 1200) -> str:
        """给 Reflector 看的摘要，比全量证据短得多，省 token。"""
        lines = [f"[{e.id}] {e.claim}" for e in self.items]
        text = "\n".join(lines)
        return text[:max_chars]

    def ids(self) -> set[str]:
        return {e.id for e in self.items}

    def by_id(self, eid: str) -> Evidence | None:
        return next((e for e in self.items if e.id == eid), None)

"""LLM 适配层。

设计要点（面试常问）：
1. **统一接口**：Mock 和真实模型实现同一个 `chat(role, system, user)`，
   上层代码完全不知道背后是谁——换供应商只改 .env。
2. **角色化调用**：每个 pipeline 节点传一个 role，方便 mock 时返回
   对应的假数据，也方便按 role 统计成本和延迟。
3. **JSON 容错**：模型经常把 JSON 包在 ```json ``` 里，或者前后加废话。
   `extract_json` 做三层兜底：直接解析 → 去代码块 → 正则截取第一个 {..}。
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from typing import Any

from . import config
from .config import est_tokens


class LLMError(RuntimeError):
    pass


def extract_json(text: str) -> Any:
    """从模型输出里挖出 JSON。三层兜底，失败抛异常由调用方重试。"""
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fenced:
        try:
            return json.loads(fenced.group(1).strip())
        except json.JSONDecodeError:
            pass

    for pattern in (r"\{.*\}", r"\[.*\]"):
        m = re.search(pattern, text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                continue
    raise LLMError(f"无法解析 JSON: {text[:200]}")


class BaseLLM:
    def chat(self, role: str, system: str, user: str, budget) -> str:
        raise NotImplementedError


class RealLLM(BaseLLM):
    """OpenAI 兼容协议（DeepSeek / Qwen / GLM / 豆包 都支持）。"""

    def chat(self, role: str, system: str, user: str, budget) -> str:
        """带一次重试：并发高时服务端偶尔直接断连，重试一次能救回大半。"""
        last: Exception | None = None
        for attempt in range(2):
            try:
                return self._request(role, system, user, budget)
            except LLMError as e:
                last = e
                if "HTTP 4" in str(e):  # 4xx 是参数/鉴权问题，重试没意义
                    raise
                time.sleep(0.6)
        raise last  # type: ignore[misc]

    @staticmethod
    def _model_for(role: str) -> str:
        """抽取走便宜模型：它只需要"照原文摘句子"，不需要强推理。"""
        return config.EXTRACT_MODEL if role == "extract" else config.LLM_MODEL

    def _request(self, role: str, system: str, user: str, budget) -> str:
        payload = {
            "model": self._model_for(role),
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0.3,
            "max_tokens": 2000,
            "stream": False,
        }
        req = urllib.request.Request(
            f"{config.LLM_BASE_URL}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {config.LLM_API_KEY}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=config.LLM_TIMEOUT) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:  # 4xx/5xx 都要带出 body，否则没法排查
            detail = e.read().decode("utf-8", "ignore")[:500]
            raise LLMError(f"HTTP {e.code}: {detail}") from e
        except Exception as e:
            raise LLMError(f"请求失败: {e}") from e

        try:
            content = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError) as e:
            raise LLMError(f"响应结构异常: {data}") from e

        usage = data.get("usage") or {}
        tin = usage.get("prompt_tokens") or est_tokens(system + user)
        tout = usage.get("completion_tokens") or est_tokens(content)
        if role == "extract":
            budget.spend(tin, tout, config.PRICE_IN_EXTRACT, config.PRICE_OUT_EXTRACT)
        else:
            budget.spend(tin, tout)
        return content


class MockLLM(BaseLLM):
    """离线假模型：让整条流水线在没有任何 Key 的情况下也能跑通。

    注意：mock 只验证**流程正确性**，不产生任何真实研究结果。
    评测必须在真实模式下跑——这一点 README 里写清楚了。
    """

    def chat(self, role: str, system: str, user: str, budget) -> str:
        handler = getattr(self, f"_mock_{role}", None)
        out = handler(user) if handler else "（mock 无此角色）"
        budget.spend(est_tokens(system + user), est_tokens(out))
        return out

    # ---- 各角色 ----
    def _mock_planner(self, user: str) -> str:
        q = _extract_field(user, "问题") or "该主题"
        subs = [
            f"{q} 的背景与现状",
            f"{q} 的关键数据与时间线",
            f"{q} 的不同观点",
            f"{q} 的结论与影响",
        ]
        return json.dumps({"sub_questions": subs}, ensure_ascii=False)

    def _mock_extract(self, user: str) -> str:
        # 从给到的正文里挑真句子，保证 quote 是原文连续片段
        body = _extract_field(user, "正文") or ""
        sentences = [s.strip() for s in re.split(r"[。！？\n]", body) if len(s.strip()) > 12]
        items = []
        for s in sentences[:2]:
            # claim 取前两个分句，避免把句子拦腰截断
            parts = s.split("，")
            claim = "，".join(parts[:2])
            if len(claim) > 45:
                claim = parts[0]
            items.append({"claim": claim, "quote": s})
        return json.dumps({"items": items}, ensure_ascii=False)

    def _mock_reflect(self, user: str) -> str:
        rnd = int(_extract_field(user, "轮次") or "1")
        if rnd >= 2:
            return json.dumps({"gaps": []}, ensure_ascii=False)
        return json.dumps(
            {"gaps": [{"reason": "缺少更早期的对比数据", "query": "2024 年 大模型 API 价格 对比"}]},
            ensure_ascii=False,
        )

    def _mock_write(self, user: str) -> str:
        evidence = json.loads(_extract_field(user, "证据") or "[]")
        if not evidence:
            return "没有找到足够的资料来回答这个问题，建议转人工。"
        lines = ["## 结论", ""]
        for e in evidence[:3]:
            lines.append(f"- {e['claim']} [{e['id']}]")
        lines.append("")
        lines.append("## 分点说明")
        lines.append("")
        for e in evidence:
            lines.append(f"{e['claim']}——{e['quote']} [{e['id']}]")
            lines.append("")
        lines.append("## 参考来源")
        for e in evidence:
            lines.append(f"[{e['id']}] {e['title']} — {e['url']}")
        return "\n".join(lines)


    def _mock_judge(self, user: str) -> str:
        return json.dumps(
            {"correctness": 3, "citation": 3, "completeness": 3, "verdict": "partial", "comment": "mock 评分"},
            ensure_ascii=False,
        )


def _extract_field(text: str, name: str) -> str | None:
    """从 prompt 里取【字段】段落，mock 靠它拿到真实输入。"""
    m = re.search(rf"【{name}】\s*\n?(.*?)(?=\n【|\Z)", text, re.S)
    return m.group(1).strip() if m else None


def build_llm() -> BaseLLM:
    return MockLLM() if config.MOCK else RealLLM()

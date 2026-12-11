"""工具层：search / fetch。

每个工具都必须具备（面试点）：
- **超时**：网络工具不设超时 = 一个慢请求拖垮整个 agent
- **重试 + 指数退避**：429/5xx 是常态，不是异常
- **失败返回空而不是抛异常**：一个子问题查不到，不该让整个任务崩
- **并发上限**：同时打 20 路搜索会被限流，也对目标站点不礼貌
"""

from __future__ import annotations

import base64
import html as html_lib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from . import config
from .fixtures import MOCK_PAGES

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
TIME_OUT = 12


def _http(url: str, data: bytes | None = None, headers: dict | None = None) -> bytes:
    req = urllib.request.Request(
        url, data=data, headers={"User-Agent": UA, "Accept": "*/*", **(headers or {})}, method="POST" if data else "GET"
    )
    with urllib.request.urlopen(req, timeout=TIME_OUT) as resp:
        return resp.read()


def _retry(fn, times: int = 3, base: float = 0.8):
    """指数退避重试。最后一次失败直接抛，由调用方降级。"""
    last: Exception | None = None
    for i in range(times):
        try:
            return fn()
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError) as e:
            last = e
            if isinstance(e, urllib.error.HTTPError) and e.code in (400, 401, 403, 404):
                raise  # 这类错误重试没用，快速失败
            time.sleep(base * (2**i) + 0.1)
    raise last  # type: ignore[misc]


def normalize_url(url: str) -> str:
    """URL 归一化：去 fragment、去常见追踪参数、统一小写域名。

    去重不做好，evidence 会大量重复，既浪费 token 又会让引用看起来很多其实只有 3 个来源。
    """
    p = urllib.parse.urlsplit(url.strip())
    query = [(k, v) for k, v in urllib.parse.parse_qsl(p.query) if not k.startswith("utm_")]
    return urllib.parse.urlunsplit(
        (p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/"), urllib.parse.urlencode(query), "")
    )


def web_search(query: str, max_results: int = 3) -> list[dict]:
    """返回 [{title, url, content}]。失败返回 []，绝不抛异常。

    按 provider 派发：
      - tavily：官方 API，稳定、带原文，推荐
      - bing  ：免 Key 兜底，解析搜索结果页，只有摘要（正文交给 fetch_page）
    """
    if config.MOCK:
        time.sleep(0.2)  # 模拟网络延迟，让 trace 看起来真实
        return [
            {"title": p["title"], "url": p["url"], "content": p["content"]}
            for p in MOCK_PAGES[:max_results]
        ]

    if config.SEARCH_PROVIDER == "bing":
        return _bing_search(query, max_results)
    return _tavily_search(query, max_results)


def _tavily_search(query: str, max_results: int) -> list[dict]:
    payload = json.dumps(
        {
            "api_key": config.TAVILY_API_KEY,
            "query": query,
            "max_results": max_results,
            "include_raw_content": True,
            "search_depth": "basic",
        }
    ).encode("utf-8")
    try:
        raw = _retry(
            lambda: _http(
                "https://api.tavily.com/search",
                data=payload,
                headers={"Content-Type": "application/json"},
            )
        )
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return []

    out = []
    for item in data.get("results", []):
        content = item.get("raw_content") or item.get("content") or ""
        if content:
            out.append({"title": item.get("title", ""), "url": item.get("url", ""), "content": content})
    return out


_DATE_PREFIX = re.compile(r"^\s*\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日\s*[·\-–]?\s*")


def _clean(text: str) -> str:
    """去标签 + 反转义 + 去 Bing 在摘要前塞的日期。"""
    text = re.sub(r"<[^>]+>", "", text)
    text = html_lib.unescape(text)
    text = text.replace("\u00a0", " ").replace("\u2002", " ").replace("\u2003", " ")
    text = _DATE_PREFIX.sub("", text)
    return re.sub(r"\s+", " ", text).strip()


def _unwrap_bing_url(url: str) -> str:
    """Bing 有时把结果包成 /ck/a?...&u=a1<base64>，需要还原成真实地址。"""
    if "bing.com/ck/a" not in url:
        return url
    try:
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        u = qs.get("u", [""])[0]
        if u.startswith("a1"):
            raw = u[2:]
            raw += "=" * (-len(raw) % 4)
            return base64.urlsafe_b64decode(raw).decode("utf-8", "ignore")
    except Exception:
        pass
    return url


def _bing_search(query: str, max_results: int) -> list[dict]:
    """免 Key 兜底：抓 cn.bing.com 结果页。

    ⚠️ 这是给「暂时拿不到搜索 API」的情况用的应急方案：
    - 只有摘要，没有正文（正文交给 fetch_page）
    - 页面结构一变就会失效，属于脆弱实现
    - 正式方案请用 Tavily / 博查 等官方 API
    """
    url = "https://cn.bing.com/search?" + urllib.parse.urlencode(
        {"q": query, "count": max(max_results, 5), "setlang": "zh-hans"}
    )
    try:
        raw = _retry(lambda: _http(url))
    except Exception:
        return []

    html = raw.decode("utf-8", "ignore")
    blocks = re.findall(r'<li class="b_algo".*?</li>', html, re.S)
    out: list[dict] = []
    for b in blocks:
        m = re.search(r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"', b)
        t = re.search(r"<h2[^>]*>(.*?)</h2>", b, re.S)
        p = re.search(r"<p[^>]*>(.*?)</p>", b, re.S)
        if not m:
            continue
        out.append(
            {
                "title": _clean(t.group(1)) if t else "",
                "url": _unwrap_bing_url(html_lib.unescape(m.group(1))),
                "content": _clean(p.group(1)) if p else "",
            }
        )
        if len(out) >= max_results:
            break
    return out


def fetch_page(url: str, max_chars: int = 8000) -> str:
    """抓正文并去标签。截断是有意的：长文进上下文会把预算烧光。"""
    if config.MOCK:
        for p in MOCK_PAGES:
            if normalize_url(p["url"]) == normalize_url(url):
                return p["content"]
        return ""

    try:
        raw = _retry(lambda: _http(url))
    except Exception:
        return ""
    html = raw.decode("utf-8", "ignore")
    text = _strip_html(html)
    return text[:max_chars]


def _strip_html(html: str) -> str:
    """不引 bs4 的极简正文抽取：去 script/style，替换块级标签为换行，剥标签。"""
    html = re.sub(r"(?is)<(script|style|nav|footer|header|noscript)[^>]*>.*?</\1>", " ", html)
    html = re.sub(r"(?is)<br\s*/?>", "\n", html)
    html = re.sub(r"(?is)</(p|div|li|h[1-6]|tr)>", "\n", html)
    text = re.sub(r"(?s)<[^>]+>", " ", html)
    text = text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()

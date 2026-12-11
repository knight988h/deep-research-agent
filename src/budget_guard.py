"""每日花费上限：防止调试时手滑烧钱。

思路很简单：每次任务结束记一笔，下一次开始前先看今天花了多少。
超过 `DAILY_LIMIT`（默认 3 元）就拒绝执行，并告诉用户怎么改。

为什么不做"实时中断"：
一次任务只有十几秒、几分钱，没必要在 token 级别拦。
**在任务边界上拦，简单、可预测、不会把跑到一半的任务打断。**

账本写在 runs/spend.json，跨天自动清零（按本机日期）。
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from . import config

SPEND_FILE = Path(__file__).resolve().parent.parent / "runs" / "spend.json"


class DailyLimitExceeded(RuntimeError):
    """今日花费超过上限。"""


def _load() -> dict:
    today = date.today().isoformat()
    try:
        data = json.loads(SPEND_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001  文件不存在/损坏都当作新的一天
        data = {}
    if data.get("date") != today:
        return {"date": today, "spent": 0.0, "runs": 0}
    return data


def today_spent() -> float:
    return float(_load().get("spent", 0.0))


def today_runs() -> int:
    return int(_load().get("runs", 0))


def check_limit() -> tuple[bool, float, float]:
    """返回 (是否允许, 今日已花, 上限)。上限 <= 0 表示不限制。"""
    spent = today_spent()
    limit = config.DAILY_LIMIT
    return (limit <= 0) or (spent < limit), spent, limit


def add_spend(cost: float) -> None:
    data = _load()
    data["spent"] = round(float(data.get("spent", 0.0)) + max(0.0, cost), 4)
    data["runs"] = int(data.get("runs", 0)) + 1
    SPEND_FILE.parent.mkdir(parents=True, exist_ok=True)
    SPEND_FILE.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def guard() -> None:
    """执行前调用；超限抛异常。"""
    ok, spent, limit = check_limit()
    if not ok:
        raise DailyLimitExceeded(
            f"今日已花费 ¥{spent:.2f}，超过上限 ¥{limit:.2f}。\n"
            f"调整 .env 里的 DAILY_LIMIT（0 表示不限制），或明天再试。"
        )

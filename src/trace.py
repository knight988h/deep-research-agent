"""全链路 trace。

为什么自己写而不用 Langfuse：
1. 零依赖，别人 clone 下来直接能跑；
2. 数据落在本地 JSONL，评测脚本可以直接读；
3. 面试时能讲清每一行是怎么记的——接第三方反而说不清。

记录粒度：每个 step 一行，包含 input 摘要、output 摘要、token、耗时、是否成功。
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

# Windows 控制台默认不开 ANSI，这行是个常见小开关
if os.name == "nt":
    os.system("")

RESET, DIM, BOLD = "\033[0m", "\033[2m", "\033[1m"
COLORS = {
    "planner": "\033[36m",
    "search": "\033[35m",
    "fetch": "\033[34m",
    "extract": "\033[33m",
    "reflect": "\033[96m",
    "write": "\033[32m",
    "verify": "\033[91m",
    "done": "\033[92m",
    "error": "\033[41m",
}


class Trace:
    """线程安全的 step 记录器。

    executor 是并发的，写文件和打印都要加锁，否则 trace 会串行错乱。
    """

    def __init__(self, run_id: str, log_dir: Path | None = None, verbose: bool = True):
        self.run_id = run_id
        self.t0 = time.time()
        self.records: list[dict] = []
        self._lock = threading.Lock()
        self.log_dir = log_dir
        self.verbose = verbose
        if log_dir:
            log_dir.mkdir(parents=True, exist_ok=True)
            self.path = log_dir / f"{run_id}.jsonl"
            self.path.write_text("", encoding="utf-8")

    def step(self, name: str, msg: str, **extra) -> None:
        with self._lock:
            elapsed = time.time() - self.t0
            rec = {"t": round(elapsed, 2), "step": name, "msg": msg, **extra}
            self.records.append(rec)
            color = COLORS.get(name, "")
            if self.verbose:
                print(
                    f"{DIM}[{elapsed:5.1f}s]{RESET} {color}{BOLD}{name:<8}{RESET} {msg}",
                    file=sys.stderr,
                )
            if self.log_dir:
                with self.path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def done(self, budget) -> dict:
        summary = {
            "run_id": self.run_id,
            "elapsed_s": round(time.time() - self.t0, 1),
            "llm_calls": budget.llm_calls,
            "tokens": budget.tokens_used,
            "cost_cny": round(budget.cost, 3),
        }
        self.step(
            "done",
            f"耗时 {summary['elapsed_s']}s ｜ {summary['llm_calls']} 次调用 "
            f"｜ {summary['tokens'] / 1000:.1f}k tokens ｜ ¥{summary['cost_cny']}",
        )
        return summary

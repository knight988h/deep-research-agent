"""安全地把 Key 写进 .env。

为什么需要它：
1. 手改 .env 很容易粘错行（把 DeepSeek 的 Key 粘到 TAVILY 后面，
   项目就一直是"大模型 Key 缺失"但搜索显示已配置，很难看出来）；
2. 粘贴时不回显，避免 Key 留在终端历史里；
3. 顺便做格式校验：sk- 开头的是大模型 Key，tvly- 开头的是 Tavily，
   放错位置直接拒绝。
"""

from __future__ import annotations

import getpass
import sys

from . import config

# 直接调用本模块时（不经过 run.py）控制台可能还是 GBK，这里兜一下
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

TARGETS = {"llm": "LLM_API_KEY", "tavily": "TAVILY_API_KEY"}


def _mask(key: str) -> str:
    return key[:6] + "***" + key[-4:] if len(key) > 12 else "***"


def set_key(target: str) -> int:
    name = TARGETS[target]
    path = config.ENV_FILE
    print(f"\n即将写入 {path}")
    print(f"目标字段：{name}\n")

    try:
        key = getpass.getpass("粘贴 Key 后回车（输入不回显）: ")
    except (EOFError, KeyboardInterrupt):
        print("\n已取消。")
        return 1

    key = key.strip().strip('"').strip("'").strip()
    if not key:
        print("没有输入内容，已取消。")
        return 1

    # 格式校验：最常见的就是把这俩 Key 弄反
    if name == "TAVILY_API_KEY" and key.startswith("sk-"):
        print("\n✗ 这看起来是 **DeepSeek/大模型的 Key**（以 sk- 开头）。")
        print("  Tavily 的 Key 以 tvly- 开头，请去 tavily.com 控制台复制。")
        return 1
    if name == "LLM_API_KEY" and key.startswith("tvly-"):
        print("\n✗ 这看起来是 **Tavily 的 Key**（以 tvly- 开头）。")
        print("  大模型的 Key 一般是 sk- 开头，请重新复制。")
        return 1
    if len(key) < 20:
        print(f"\n✗ Key 只有 {len(key)} 位，太短了，可能没复制完整。")
        return 1

    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    out, found = [], False
    for line in lines:
        if line.startswith(f"{name}="):
            out.append(f"{name}={key}")
            found = True
        else:
            out.append(line)
    if not found:
        out.append(f"{name}={key}")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")

    print(f"\n✓ 已写入 {name} = {_mask(key)}")
    print("  下一步：python run.py --doctor")
    return 0

"""一键启动：本地服务 + 公网隧道，自动把手机链接复制到剪贴板。

为什么要这个脚本：
日常使用要开两个窗口、从 ssh 输出里挑地址、手动拼访问码——三步里任何一步
出错就用不了。封成一个进程后，只需要双击一次。

它会做四件事：
1. 检查 8765 是否已在跑（在跑就不再启一个，避免端口冲突）；
2. 启动 web.py（HOST=0.0.0.0，带固定访问码）；
3. 启动 ssh -R 隧道，从输出里正则捞出公网地址；
4. 拼上 ?code=xxx，打印 + 复制到剪贴板 + 写进 phone-url.txt。

隧道断了会自动重连（地址会变，脚本会重新打印并复制）。

用法：python launch.py      或双击 start-phone.bat
"""

from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PORT = int(os.getenv("PORT", "8765"))
ACCESS_CODE = os.getenv("ACCESS_CODE", "").strip() or "r2026"
URL_FILE = ROOT / "phone-url.txt"

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
URL_RE = re.compile(r"https://[\w.-]+\.(?:serveousercontent\.com|serveo\.net|lhr\.life)")

SSH = [
    "ssh",
    "-o", "StrictHostKeyChecking=no",
    "-o", "UserKnownHostsFile=NUL",
    "-o", "ServerAliveInterval=30",
    "-o", "ExitOnForwardFailure=yes",
    "-R", f"80:localhost:{PORT}",
    "serveo.net",
]


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1.0)
        return s.connect_ex(("127.0.0.1", port)) == 0


def start_server() -> subprocess.Popen | None:
    if port_in_use(PORT):
        print(f"[i] 端口 {PORT} 已在运行，复用现有服务")
        return None
    env = os.environ.copy()
    env["HOST"] = "0.0.0.0"
    env["ACCESS_CODE"] = ACCESS_CODE
    env["PYTHONIOENCODING"] = "utf-8"
    p = subprocess.Popen([sys.executable, "web.py"], cwd=ROOT, env=env)
    # 等它真正起来再连隧道，否则第一次请求会 502
    for _ in range(40):
        if port_in_use(PORT):
            print(f"[i] 服务已启动：http://127.0.0.1:{PORT}")
            return p
        time.sleep(0.25)
    print("[!] 服务启动超时，请单独运行 python web.py 看报错")
    return p


def announce(url: str) -> None:
    full = f"{url}/?code={ACCESS_CODE}"
    line = "=" * 68
    print(f"\n{line}")
    print("  手机打开这个地址（不用连 WiFi，用流量也行）")
    print(f"\n  {full}\n")
    print(f"  访问码：{ACCESS_CODE}（如果页面要求输入）")
    print(f"{line}\n")
    try:
        subprocess.run("clip", input=full, text=True, shell=True, timeout=5)
        print("[i] 已复制到剪贴板，粘到微信/发送给自己即可")
    except Exception:
        pass
    URL_FILE.write_text(full + "\n", encoding="utf-8")
    print(f"[i] 同时写入 {URL_FILE.name}")


def tunnel_forever() -> None:
    while True:
        print("[i] 正在建立隧道…（首次可能要几秒）")
        proc = subprocess.Popen(
            SSH,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        found = False
        assert proc.stdout is not None
        for raw in proc.stdout:
            clean = ANSI.sub("", raw).strip()
            if clean:
                print("    " + clean)
            m = URL_RE.search(clean)
            if m and not found:
                found = True
                announce(m.group(0))
        proc.wait()
        print(f"\n[!] 隧道断开（退出码 {proc.returncode}），3 秒后重连，地址会变")
        time.sleep(3)


def main() -> int:
    print("研究助手 · 手机访问模式")
    server = start_server()
    try:
        tunnel_forever()
    except KeyboardInterrupt:
        print("\n正在关闭…")
    finally:
        if server:
            server.terminate()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n已停止")

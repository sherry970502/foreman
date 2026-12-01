#!/usr/bin/env python
"""待确认(tag=0)统一接单（2026-10-27 接入）。

每张待确认单后面的 接单(ACCEPT)/接受转交(EXECUTOR_TRANSFER_AGREE) 是**待办层 API 动作**
（不是表单提交），一次签名 POST 即可、超期也能接。拒单/拒绝转交永不自动。
接完单据从 tag=0 待确认 进入 tag=1 待完成，再由各表单契约/浏览器去办理。
由 scheduler.accept_pending_todos() 用 web2mcp 的 venv python 调（需 httpx + web2mcp.auth）。
"""
import json
import os
import subprocess
import sys
import time

# 路径收敛（2026-10-31 装机包地基）：根目录从 .env 的 FOREMAN_W2M_HOME 来，不再写死
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]


def _env(key):
    try:
        for line in (_ROOT / ".env").read_text().splitlines():
            line = line.strip()
            if line.startswith(key + "="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""


W2M_HOME = (os.environ.get("FOREMAN_W2M_HOME") or _env("FOREMAN_W2M_HOME")
            or os.path.expanduser("~/foreman-infra"))
W2M_SRC = f"{W2M_HOME}/outputs/web2mcp"
SS = f"{W2M_HOME}/work/web2mcp/login-refresh-20261026/shared-session.json"
CFG = str(_ROOT / "state" / "mcp-office.json")
sys.path.insert(0, W2M_SRC)
from web2mcp.auth import nd_mac_header  # noqa: E402
import httpx  # noqa: E402


def list_tag0():
    """拉待确认(tag=0)列表；经 office-local MCP，失败返回 []。"""
    spec = json.load(open(CFG))["mcpServers"]["office-local"]
    p = subprocess.Popen([spec["command"]] + spec["args"], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                         bufsize=1, env={**os.environ, **spec.get("env", {})})

    def s(o):
        p.stdin.write(json.dumps(o) + "\n")
        p.stdin.flush()

    try:
        s({"jsonrpc": "2.0", "id": 1, "method": "initialize",
           "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                      "clientInfo": {"name": "accept", "version": "0"}}})
        s({"jsonrpc": "2.0", "method": "notifications/initialized"})
        s({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
           "params": {"name": "office_list_todos", "arguments": {"query": {"$filter": "tag eq 0"}}}})
        t0 = time.time()
        while time.time() - t0 < 60:
            line = p.stdout.readline()
            if not line:
                break
            try:
                m = json.loads(line)
            except json.JSONDecodeError:
                continue
            if m.get("id") == 3:
                txt = "".join(c["text"] for c in m.get("result", {}).get("content", [])
                              if c.get("type") == "text")
                return json.loads(txt).get("data", {}).get("items", []) if txt else []
    finally:
        p.terminate()
    return []


def main():
    token = json.load(open(SS))["token"]
    items = list_tag0()
    done = 0
    unaccepted = []
    with httpx.Client(timeout=30, follow_redirects=False) as http:
        for it in items:
            agree = next((b for b in it.get("buttons", [])
                          if b.get("code") in ("ACCEPT", "EXECUTOR_TRANSFER_AGREE")), None)
            if not agree:
                print(f"无接单按钮，跳过: {it.get('title', '')[:34]}")
                unaccepted.append((it.get('title') or '')[:40])
                continue
            api = agree["api"]
            url, method = api["url"], api.get("method", "POST")
            headers = {"Authorization": nd_mac_header(method, url, token),
                       "Accept": "application/json", "Content-Type": "application/json"}
            for h in api.get("headers", []):
                headers[h["key"]] = h["value"]
            try:
                r = http.request(method, url, headers=headers, json=api.get("body"))
                if r.status_code in (200, 201):
                    done += 1
                    print(f"接单: {it.get('title', '')[:34]}")
                else:
                    print(f"未成(HTTP {r.status_code}): {it.get('title', '')[:34]}")
            except Exception as e:
                print(f"异常({type(e).__name__}): {it.get('title', '')[:34]}")
    print(f"ACCEPTED={done}")
    # 接不了的别静默（2026-11-20 盲区实测：无按钮单永远躺在"待确认"没人盘）——喊一声
    if unaccepted:
        import subprocess
        try:
            subprocess.run(["/usr/bin/python3", str(_ROOT / "bot.py"), "notify",
                            f"99U「待确认」区有 {len(unaccepted)} 张我接不了的单（没有接单按钮，"
                            f"要进详情页办）：\n" + "\n".join(f"- {t}" for t in unaccepted[:5])],
                           timeout=60, cwd=str(_ROOT))
        except Exception:
            pass


if __name__ == "__main__":
    main()

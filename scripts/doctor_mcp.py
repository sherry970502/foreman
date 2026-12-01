#!/usr/bin/env python3
"""MCP 基建体检（2026-10-31 装机包配套）：逐个 server 发 initialize 握手。

用法：python3 scripts/doctor_mcp.py [server名...]（缺省抽查三类代表）
退出码 0=全通过。只握手不调用业务工具，零副作用。
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CFG = ROOT / "state" / "mcp-office.json"
DEFAULT = ["office-local", "office-task-delay", "office_daily_reflect", "pinterest"]


def handshake(name, spec, timeout=25):
    p = subprocess.Popen([spec["command"]] + spec["args"], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         bufsize=1, env={**os.environ, **spec.get("env", {})})
    try:
        p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                       "clientInfo": {"name": "doctor", "version": "1"}}}) + "\n")
        p.stdin.flush()
        t0 = time.time()
        while time.time() - t0 < timeout:
            line = p.stdout.readline()
            if not line:
                break
            try:
                if json.loads(line).get("id") == 1:
                    return True, ""
            except json.JSONDecodeError:
                continue
        return False, (p.stderr.read() or "")[-200:]
    finally:
        p.kill()


def main():
    servers = json.load(open(CFG))["mcpServers"]
    names = sys.argv[1:] or [n for n in DEFAULT if n in servers]
    bad = 0
    for n in names:
        ok, err = handshake(n, servers[n])
        print(f"{'OK ' if ok else 'FAIL'} {n}" + (f"  {err.strip()[:120]}" if err and not ok else ""))
        bad += (not ok)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""确定性盘点（2026-10-28）：直连 office-local MCP 拉 tag 0/1 全量待办，写 tasks/today.json。

背景事故：此前盘点把"调接口→整理→落盘"整段交给 LLM，75 张概率性丢 8 张——
5 张次日到期的 IC 单从未入库。纯数据搬运不该过模型，这里用确定性代码一次拉全；
本脚本失败时调度器自动回退 LLM 整理通道，再退浏览器通道。
用法：python3 fetch_pool_mcp.py [列表页入口URL作为link兜底]
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CFG = ROOT / "state" / "mcp-office.json"


def list_todos(tag):
    """拉一个 tag 的全量待办；返回 items 列表，取不到抛异常。"""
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
                      "clientInfo": {"name": "fetch-pool", "version": "1"}}})
        s({"jsonrpc": "2.0", "method": "notifications/initialized"})
        s({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
           "params": {"name": "office_list_todos",
                      "arguments": {"query": {"$filter": f"tag eq {tag}"}}}})
        t0 = time.time()
        while time.time() - t0 < 90:
            line = p.stdout.readline()
            if not line:
                break
            try:
                m = json.loads(line)
            except json.JSONDecodeError:
                continue
            if m.get("id") == 3:
                # 错误必须响亮（10-30 事故：登录过期 401 被当成"0 张"的空成功，
                # 盘点静默空转一整夜）：isError / error 字段一律抛异常让调度器降级+报警
                if m["result"].get("isError"):
                    raise RuntimeError(f"tag={tag} 接口错误：{m['result']['content'][0]['text'][:160]}")
                data = json.loads(m["result"]["content"][0]["text"])
                if isinstance(data, str):
                    data = json.loads(data)
                if isinstance(data, dict) and data.get("error"):
                    raise RuntimeError(f"tag={tag} 接口错误：{str(data)[:160]}")
                d = data.get("data", data) if isinstance(data, dict) else {}
                items = d.get("items", data if isinstance(data, list) else [])
                count = d.get("count", len(items))
                if len(items) != count:
                    # 2026-11-20 幽灵误杀事故：残缺清单被当全量用了两轮——不齐就整轮作废，
                    # 宁可这轮没盘点，不可拿残缺清单当幽灵对账的证据
                    raise RuntimeError(f"tag={tag} 接口报 {count} 条只拿到 {len(items)} 条（分页截断），"
                                       f"清单不全，本轮作废")
                return items
    finally:
        p.kill()
    raise RuntimeError(f"tag={tag} 90 秒内未返回")


def main():
    entry = sys.argv[1] if len(sys.argv) > 1 else ""
    out = []
    for tag in (0, 1):
        for it in list_todos(tag):
            title = (it.get("title") or "").strip()
            if not title:
                continue
            over = (it.get("over_time") or "").replace(".000+0800", "")[:16]
            frm = it.get("from_user_name") or ""
            content = f"{'待确认' if tag == 0 else '待完成'}；截止 {over}；来自 {frm}"
            out.append({"title": title,
                        "link": it.get("url_https") or it.get("url") or entry,
                        "content": content,
                        "编号": str(it.get("code") or it.get("id") or "")})
    (ROOT / "tasks" / "today.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print(f"EXPORTED={len(out)}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Notion 情报值班（2026-12-02 接入目录扩容）：官方 API 只读，看最近编辑的页面。

令牌=用户自己在 notion.so/my-integrations 建的**内部集成**（只读权限），贴进向导后
存 state/notion_token.txt（0600，只在本机）。集成只能看到用户明确分享给它的页面——
这是 Notion 自己的权限模型，天然最小授权。
用法：notion_intel.py <输出md>；--verify 只验令牌（打印工作区与机器人名）。
"""
import json
import os
import stat
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOKEN_F = Path(os.environ.get("FOREMAN_STATE_DIR", str(ROOT / "state"))) / "notion_token.txt"
API = "https://api.notion.com/v1"
VER = "2022-06-28"


def token():
    t = os.environ.get("NOTION_TOKEN", "") or (TOKEN_F.read_text().strip() if TOKEN_F.exists() else "")
    if not t:
        sys.exit("没有 Notion 令牌：向导里贴，或写入 state/notion_token.txt")
    return t


def call(path, body=None):
    req = urllib.request.Request(API + path, headers={
        "Authorization": f"Bearer {token()}", "Notion-Version": VER,
        "Content-Type": "application/json"},
        data=json.dumps(body).encode() if body is not None else None,
        method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())


def page_title(p):
    for prop in (p.get("properties") or {}).values():
        if prop.get("type") == "title":
            return "".join(x.get("plain_text", "") for x in prop["title"]) or "（无题）"
    return (p.get("child_page") or {}).get("title") or "（无题）"


def main():
    if "--verify" in sys.argv:
        me = call("/users/me")
        print(json.dumps({"ok": True, "bot": me.get("name", ""),
                          "workspace": (me.get("bot") or {}).get("workspace_name", "")},
                         ensure_ascii=False))
        return
    notes = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    r = call("/search", {"sort": {"direction": "descending", "timestamp": "last_edited_time"},
                         "page_size": 12})
    rows = []
    for p in r.get("results", []):
        rows.append(f"### {page_title(p)}\n- 最近编辑: {p.get('last_edited_time', '')[:16]}"
                    f"\n- 链接: {p.get('url', '')}\n")
    text = (f"# Notion 最近动过的页面 {datetime.now():%Y-%m-%d %H:%M}\n\n" + "\n".join(rows)
            if rows else "无新内容\n（集成还没被分享任何页面：在 Notion 页面右上 ⋯ → 连接 → 选这个集成）")
    print(text[:500]) if not notes else notes.write_text(text)


def save_token(t):
    TOKEN_F.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_F.write_text(t.strip())
    TOKEN_F.chmod(stat.S_IRUSR | stat.S_IWUSR)


if __name__ == "__main__":
    main()

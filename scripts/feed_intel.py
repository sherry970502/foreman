#!/usr/bin/env python3
"""订阅源情报值班（2026-12-02 接入目录扩容）：YouTube 频道 / 任意 RSS·Atom 的新内容侦察。

纯标准库、零模型、只读公开抓取——不登录任何账号。订阅清单 state/订阅源.json
（[{url, label}]，首装向导或手工维护）；已读指纹 state/订阅源-seen.json。
用法：feed_intel.py <输出md>   （值班卡入口协议：脚本自己写 notes）
"""
import json
import os
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_STATE = Path(os.environ.get("FOREMAN_STATE_DIR", str(ROOT / "state")))  # 向导沙盒可重定向
FEEDS_F = _STATE / "订阅源.json"
SEEN_F = _STATE / "订阅源-seen.json"
UA = {"User-Agent": "Mozilla/5.0 (foreman feed_intel; read-only)"}


def fetch(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read()


def parse(data):
    """Atom 或 RSS 都吃：返回 [(id, 标题, 链接, 时间)]。"""
    root = ET.fromstring(data)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    out = []
    for e in root.findall(".//a:entry", ns):  # Atom（YouTube 用这个）
        link = next((l.get("href") for l in e.findall("a:link", ns) if l.get("href")), "")
        out.append(((e.findtext("a:id", "", ns) or link),
                    e.findtext("a:title", "", ns), link, e.findtext("a:published", "", ns)[:10]))
    if not out:
        for i in root.iter("item"):  # RSS 2.0
            link = i.findtext("link", "")
            out.append((i.findtext("guid", "") or link, i.findtext("title", ""),
                        link, (i.findtext("pubDate", "") or "")[:16]))
    return out


def main():
    notes = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    feeds = json.loads(FEEDS_F.read_text()) if FEEDS_F.exists() else []
    if not feeds:
        text = "无新内容\n（还没有订阅源：state/订阅源.json 为空，在向导或手机上加）"
        print(text) if not notes else notes.write_text(text)
        return
    seen = set(json.loads(SEEN_F.read_text())) if SEEN_F.exists() else set()
    sections, new_ids, errors = [], [], []
    for f in feeds[:30]:
        try:
            items = parse(fetch(f["url"]))
        except Exception as e:
            errors.append(f"- {f.get('label', f['url'])}: 取不到（{type(e).__name__}）")
            continue
        fresh = [(i, t, l, d) for i, t, l, d in items if i and i not in seen][:5]
        for i, t, l, d in fresh:
            new_ids.append(i)
            sections.append(f"### {t}\n- 来源: {f.get('label', f['url'])} · {d}\n- 链接: {l}\n")
    if not sections and not errors:
        text = "无新内容"
    else:
        text = (f"# 订阅源新内容 {datetime.now():%Y-%m-%d %H:%M}\n\n" + "\n".join(sections)
                + ("\n## 取不到的源（长嘴不静默）\n" + "\n".join(errors) if errors else ""))
    print(text[:500]) if not notes else notes.write_text(text)
    if new_ids:
        SEEN_F.parent.mkdir(parents=True, exist_ok=True)
        SEEN_F.write_text(json.dumps(sorted(seen | set(new_ids))[-2000:], ensure_ascii=False))


if __name__ == "__main__":
    main()

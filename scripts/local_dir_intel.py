#!/usr/bin/env python3
"""本地文件夹门的值班脚本（2026-11-01：本地目录与网站平级成门）。

前提：这个目录是用户在门地图上亲手勾选的——勾选即授权读内容做勘察。
扫最近 2 天有动静的文件（深度≤3），列文件名/大小/改动时间；纯文本类
（md/txt）带开头摘录供情报用。铁律：带密钥味的文件名一律跳过不碰；
读不到权限必须长嘴（写进产出，不静默）。
用法：local_dir_intel.py <目录> <输出md>
"""
import sys
from datetime import datetime, timedelta
from pathlib import Path

SECRET_PAT = ("password", "passwd", "secret", "token", "credential", "私钥",
              "密码", ".pem", ".key", ".p12", "id_rsa", "证书")
TEXT_EXT = (".md", ".txt")
SKIP_DIRS = {"node_modules", "venv", ".git", "__pycache__", "Library"}


def main():
    root = Path(sys.argv[1]).expanduser()
    out = Path(sys.argv[2])
    lines = [f"# 本地门 {root} · {datetime.now().strftime('%Y-%m-%d %H:%M')}", ""]
    if not root.exists():
        lines.append("目录不存在（可能被移动或删除，这扇门需要用户重新指路）。")
        out.write_text("\n".join(lines) + "\n")
        return
    cutoff = (datetime.now() - timedelta(days=2)).timestamp()
    found, denied = [], False
    try:
        stack = [(root, 0)]
        while stack:
            d, depth = stack.pop()
            if depth > 3 or d.name in SKIP_DIRS or d.name.startswith("."):
                continue
            try:
                for p in d.iterdir():
                    if p.is_dir():
                        stack.append((p, depth + 1))
                    elif p.is_file() and p.stat().st_mtime > cutoff:
                        if any(s in p.name.lower() for s in SECRET_PAT):
                            continue  # 密钥味的文件名绝不碰
                        found.append(p)
            except PermissionError:
                denied = True
    except PermissionError:
        denied = True
    found.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    if denied:
        lines.append("（有子目录没权限读——需要给终端开「完全磁盘访问权限」，"
                     "系统设置 → 隐私与安全性；这条要随卡告诉用户，不许静默）")
    if not found:
        lines.append("近 2 天无文件变动。")
    for p in found[:30]:
        ts = datetime.fromtimestamp(p.stat().st_mtime).strftime("%m-%d %H:%M")
        lines.append(f"- {ts} {p.relative_to(root)}（{p.stat().st_size // 1024}KB）")
        if p.suffix.lower() in TEXT_EXT and p.stat().st_size <= 200_000:
            try:
                head = p.read_text(errors="replace")[:300].replace("\n", " ")
                lines.append(f"  摘录: {head}")
            except OSError:
                pass
    out.write_text("\n".join(lines) + "\n")
    print(f"本地门扫描完成：{len(found)} 个近期文件" + ("（部分受限，已长嘴）" if denied else ""))


if __name__ == "__main__":
    main()

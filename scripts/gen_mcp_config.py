#!/usr/bin/env python3
"""从模板生成 state/mcp-office.json（2026-10-31 装机包地基）。

mcp-office.json 是 per-machine 运行时配置（git 忽略），里面 38 处绝对路径指向
web2mcp 基建。模板 config/mcp-office.template.json 用 ${W2M_HOME} 占位进 git；
装机/挪目录时跑本脚本按 .env 的 FOREMAN_W2M_HOME 现场生成。
用法：python3 scripts/gen_mcp_config.py [--check]（--check 只对比不写盘）
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "config" / "mcp-office.template.json"
TARGET = ROOT / "state" / "mcp-office.json"


def env_value(key):
    try:
        for line in (ROOT / ".env").read_text().splitlines():
            line = line.strip()
            if line.startswith(key + "="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""


def main():
    home = (os.environ.get("FOREMAN_W2M_HOME") or env_value("FOREMAN_W2M_HOME")
            or os.path.expanduser("~/foreman-infra"))
    rendered = TEMPLATE.read_text().replace("${W2M_HOME}", home)
    if "--check" in sys.argv:
        same = TARGET.exists() and TARGET.read_text() == rendered
        print("一致" if same else "不一致（跑一次本脚本重新生成）")
        sys.exit(0 if same else 1)
    TARGET.parent.mkdir(parents=True, exist_ok=True)  # 全新克隆没有 state/（2026-12-02 云上实测）
    TARGET.write_text(rendered)
    print(f"已生成 {TARGET}（W2M_HOME={home}）")


if __name__ == "__main__":
    main()

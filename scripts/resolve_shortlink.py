#!/usr/bin/env python3
"""审批短链解析器（2026-11-13，去 Codex/去浏览器）。

ND99U 待办列表常只给审批短链 w.cn.ndhy.com/xxx，而契约提交要的
dataId+nodeInstId+version 藏在它 302 跳转后的 BCS 页面地址里。本脚本用契约
自带的 cookie 通道跟一次 302，把四件套抠出来，回灌给 office_* 写契约。
零写入、只读；全程不打印任何凭据/cookie/header 值。

用法：
  resolve_shortlink.py <短码或短链>              # 直接解析短链
  resolve_shortlink.py --task <池子task_id 32位>  # 先查待办列表找短链再解析
输出：JSON {"data_id","node_inst_id","version","form_id","landing"} 或 {"error":...}
"""
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urljoin, urlsplit, parse_qs

# W2M 树定位，与 scheduler 同一口径（.env 的 FOREMAN_W2M_HOME 优先）
def _w2m_home():
    env = {}
    envf = Path(__file__).resolve().parent.parent / ".env"
    if envf.exists():
        for ln in envf.read_text().splitlines():
            if "=" in ln and not ln.strip().startswith("#"):
                k, _, v = ln.partition("=")
                env[k.strip()] = v.strip()
    return (env.get("FOREMAN_W2M_HOME") or os.environ.get("FOREMAN_W2M_HOME")
            or str(Path.home() / "foreman-infra"))

W2M = _w2m_home()
PKG = f"{W2M}/outputs/web2mcp"
PRESELECT_PROFILE = f"{W2M}/work/web2mcp/all-contracts-20261026/profiles/office_req_preselect"
OFFICE_PROFILE = f"{W2M}/work/web2mcp/private/office"
SHORT_HOST = "w.cn.ndhy.com"
sys.path.insert(0, PKG)


def _client(profile):
    from web2mcp.client import Client  # noqa: E402  延迟导入，依赖 W2M venv
    return Client(profile)


def resolve_short(short, profile=PRESELECT_PROFILE):
    """短链 → 四件套。带 cookie 跟 302（不带 MAC，与 meetings.resolve 同策略）。"""
    short = short.strip()
    if short.startswith("http"):
        cur = short
    else:
        short = short.replace(f"{SHORT_HOST}/", "").lstrip("/")
        cur = f"https://{SHORT_HOST}/{short}"
    c = _client(profile)
    try:
        for _ in range(6):
            r = c.http.get(cur)
            loc = r.headers.get("location")
            if r.status_code in (301, 302, 303, 307, 308) and loc:
                cur = urljoin(cur, loc)
                continue
            break
    finally:
        c.close()
    frag_q = urlsplit(cur).fragment.partition("?")[2]
    v = {k: val[0] for k, val in parse_qs(frag_q).items()}
    for k, val in parse_qs(urlsplit(cur).query).items():
        v.setdefault(k, val[0])
    out = {
        "data_id": v.get("dataId") or v.get("data_id"),
        "node_inst_id": v.get("nodeInstId") or v.get("node_inst_id"),
        "version": v.get("version"),
        "form_id": v.get("formId") or v.get("form_id"),
        "landing": cur.split("uckey")[0],  # 落地地址去掉含密段
    }
    if not (out["data_id"] and out["node_inst_id"] and out["version"]):
        out["error"] = "落地地址未带全四件套（可能非标准BCS审批页或短链失效）"
    return out


def shortlink_for_task(needle, limit=80):
    """从待办列表里找出目标单的审批短链。

    needle 可以是池子 task_id（直接子串命中 blob），也可以是单据标题——
    待办项不带池子 task_id，但带标题，按标题双向子串匹配兜底。
    """
    c = _client(OFFICE_PROFILE)
    try:
        resp = c.call("office_list_todos", {"query": {"$limit": limit}})
    finally:
        c.close()

    def findlist(o):
        if isinstance(o, list) and o and isinstance(o[0], dict):
            return o
        if isinstance(o, dict):
            for val in o.values():
                r = findlist(val)
                if r:
                    return r
        return None

    def norm(s):
        return re.sub(r"\s+", "", str(s or ""))

    key = norm(needle)
    for it in (findlist(resp) or []):
        blob = json.dumps(it, ensure_ascii=False)
        name = norm(it.get("name") or it.get("title") or it.get("task_name") or it.get("flow_name"))
        hit = (needle in blob) or (key and name and (key in name or name in key))
        if hit:
            m = re.search(r"w\.cn\.ndhy\.com/\w+", blob)
            if m:
                return m.group(0)
    return None


def main(argv):
    if len(argv) >= 2 and argv[0] == "--task":
        tid = argv[1]
        short = shortlink_for_task(tid)
        if not short:
            print(json.dumps({"error": f"待办列表里没找到 task_id={tid} 的短链"}, ensure_ascii=False))
            return 1
        out = resolve_short(short)
        out["short"] = short
    elif argv:
        out = resolve_short(argv[0])
    else:
        print(__doc__)
        return 2
    print(json.dumps(out, ensure_ascii=False))
    return 0 if not out.get("error") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

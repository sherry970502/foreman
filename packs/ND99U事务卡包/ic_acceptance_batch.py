#!/usr/bin/env python3
"""IC「版本验收发起」批量办理（2026-11-22 协议破解成果）。

协议（AI 项目经理平台，认证=ND MAC，与 office 同令牌）：
  GET  /api/flows/{IC编号}                         流程状态（currentStepKey=initiate 才办）
  GET  /api/projects?q=<项目名>                     查项目 pid
  GET  /api/projects/{pid}/stage-version-acceptances/preview?period_start=...   预览（can_initiate 门）
  POST /api/projects/{pid}/stage-version-acceptances {"period_start": ...}      发起
每张留痕 state/ic_acceptance_batch.jsonl；任何一张 can_initiate=false/报错即跳过不硬来。

用法：
  ic_acceptance_batch.py --dry-run        只读探明全部 72 张（flow+preview），不发起
  ic_acceptance_batch.py --limit 1        发起 1 张样本
  ic_acceptance_batch.py                  全量发起
"""
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
W2M = Path(os.environ.get("FOREMAN_W2M_HOME", str(Path.home() / "foreman-infra")))
sys.path.insert(0, str(W2M / "outputs" / "web2mcp"))
import httpx  # noqa: E402
from web2mcp.auth import nd_mac_header  # noqa: E402

BASE = "https://ai-native-pm-platform.ndhy.com"
APP = "b4fb92a0-af7f-49c2-b270-8f62afac1133"
LOG = ROOT / "state" / "ic_acceptance_batch.jsonl"
_PIDMAP = None


def _token():
    cred = json.load(open(W2M / "work/web2mcp/affairs-20261110/profiles/complete/credentials.json"))
    return next(e["token"] for e in cred["auth"].values() if e.get("token", {}).get("mac_key"))


def call(token, method, path, body=None):
    url = BASE + path
    h = {"Authorization": nd_mac_header(method, url, token), "Accept": "application/json",
         "sdp-app-id": APP}
    if body is not None:
        h["Content-Type"] = "application/json"
    r = httpx.request(method, url, headers=h, json=body, timeout=30)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, {"raw": r.text[:300]}


def log(rec):
    with LOG.open("a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"[{rec['ic']}] {rec['result']}: {rec.get('note','')[:90]}")


def main():
    dry = "--dry-run" in sys.argv
    limit = None
    if "--limit" in sys.argv:
        limit = int(sys.argv[sys.argv.index("--limit") + 1])
    token = _token()

    # 从 99U 池拉 72 张验收发起单的 IC 编号（标题形如 [IC-2026-8851] …）
    import re
    import sqlite3
    conn = sqlite3.connect(ROOT / "foreman.db")
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT id, title FROM tasks WHERE type='IC待办' AND title LIKE '%版本验收发起%' "
                        "AND status NOT IN ('完成','已归档') ORDER BY title").fetchall()
    print(f"待办 {len(rows)} 张{'（dry-run 只读）' if dry else ''}")
    done = 0
    for r in rows:
        if limit is not None and done >= limit:
            break
        m = re.search(r"\[(IC-\d{4}-\d+)\]", r["title"])
        if not m:
            log({"ic": r["title"][:20], "tid": r["id"], "result": "跳过", "note": "标题抠不出IC编号"})
            continue
        ic = m.group(1)
        rec = {"ic": ic, "tid": r["id"], "ts": time.strftime("%F %T")}
        # 1. flow 状态门
        c, flow = call(token, "GET", f"/api/flows/{ic}")
        if c != 200 or flow.get("currentStepKey") != "initiate":
            rec.update(result="跳过", note=f"flow {c} step={flow.get('currentStepKey')} status={flow.get('status')}")
            log(rec)
            continue
        step = flow["steps"][0]
        project = flow.get("projectName") or ""
        period = (step.get("snapshot") or {}).get("periodStart")
        # 2. 项目 pid（中文 query 会毁 MAC 签名——用全量列表本地映射）
        global _PIDMAP
        if _PIDMAP is None:
            c, pj = call(token, "GET", "/api/projects?limit=500")
            _PIDMAP = {p["name"]: p["pid"] for p in (pj.get("items") or [])} if c == 200 else {}
            print(f"项目映射 {len(_PIDMAP)} 条")
        pid = _PIDMAP.get(project)
        if not pid:
            rec.update(result="跳过", note=f"查不到项目pid（{project}）")
            log(rec)
            continue
        # 3. preview 门
        c, pv = call(token, "GET", f"/api/projects/{pid}/stage-version-acceptances/preview?period_start={period}")
        if c != 200 or not pv.get("can_initiate"):
            rec.update(result="跳过", note=f"preview {c} can_initiate={pv.get('can_initiate')} blocked={pv.get('blocked_reason')}")
            log(rec)
            continue
        rec.update(project=project, pid=str(pid), period_start=period,
                   goals=pv.get("goal_count"), viewer_is_lead=pv.get("viewer_is_lead"))
        if dry:
            rec.update(result="可发起")
            log(rec)
            done += 1
            continue
        # 4. 发起
        c, out = call(token, "POST", f"/api/projects/{pid}/stage-version-acceptances",
                      {"periodStart": period, "submission_key": __import__("uuid").uuid4().hex})
        if c in (200, 201):
            # 回查 flow 确认步进
            c2, flow2 = call(token, "GET", f"/api/flows/{ic}")
            rec.update(result="已发起", note=f"POST {c}; 回查 step={flow2.get('currentStepKey')} status={flow2.get('status')}",
                       acceptance=json.dumps(out, ensure_ascii=False)[:150])
            conn.execute("UPDATE tasks SET status='完成', summary=?, updated_at=? WHERE id=?",
                         (f"版本验收已发起（{ic}，MCP直连）；回查流程 step={flow2.get('currentStepKey')}",
                          time.strftime("%F %H:%M"), r["id"]))
            conn.commit()
        else:
            rec.update(result="失败", note=f"POST {c}: {json.dumps(out, ensure_ascii=False)[:150]}")
        log(rec)
        done += 1
        time.sleep(1)
    print(f"收尾：处理 {done} 张，留痕 {LOG}")


if __name__ == "__main__":
    main()

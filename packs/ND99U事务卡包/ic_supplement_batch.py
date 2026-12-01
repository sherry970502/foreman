#!/usr/bin/env python3
"""IC「完成情况补充」批量办理（2026-11-23，协议见 IC待办 卡）。零 AI token：
全程直连 API；文本按接口返回的事实判定程序化生成，绝不编造。

逐张流程（I=version_acceptance_id）：
  留痕/全量映射取 pid → GET current 取 I → GET /{I}/supplement（状态门+goals）
  → 每条 goal：无事务记录 → text=如实未开展句；有记录 → 收集进"需人工看"不自动写
  → POST /{I}/supplement/goals/{node_id}（multipart payload）
  → 全部目标写完且无人工项 → POST /{I}/supplement/submit
留痕 state/ic_supplement_batch.jsonl。

用法：--dry-run 只读 / --limit N / 全量
"""
import json
import os
import re
import sqlite3
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
W2M = Path(os.environ.get("FOREMAN_W2M_HOME", str(Path.home() / "foreman-infra")))
sys.path.insert(0, str(W2M / "outputs" / "web2mcp"))
import httpx  # noqa: E402
from web2mcp.auth import nd_mac_header  # noqa: E402

BASE = "https://ai-native-pm-platform.ndhy.com"
APP = "b4fb92a0-af7f-49c2-b270-8f62afac1133"
LOG = ROOT / "state" / "ic_supplement_batch.jsonl"
NO_RECORD_TEXT = ("本版本内未围绕该目标开展工作，无事务记录与交付物。"
                  "如实填报：该构想在本版本未动工，待后续版本安排。")


def _token():
    cred = json.load(open(W2M / "work/web2mcp/affairs-20261110/profiles/complete/credentials.json"))
    return next(e["token"] for e in cred["auth"].values() if e.get("token", {}).get("mac_key"))


def call(token, method, path, json_body=None, multipart=None):
    url = BASE + path
    h = {"Authorization": nd_mac_header(method, url, token), "Accept": "application/json",
         "sdp-app-id": APP}
    kw = {}
    if json_body is not None:
        h["Content-Type"] = "application/json"
        kw["json"] = json_body
    if multipart is not None:
        # 必须是 multipart/form-data（前端 FormData 同款）；(None, str) 为纯文本字段
        kw["files"] = {"payload": (None, json.dumps(multipart, ensure_ascii=False))}
    r = httpx.request(method, url, headers=h, timeout=40, **kw)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, {"raw": r.text[:300]}


def log(rec):
    with LOG.open("a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"[{rec.get('ic')}] {rec['result']}: {rec.get('note','')[:100]}")


def main():
    dry = "--dry-run" in sys.argv
    limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else None
    token = _token()

    # pid 映射：优先上一批留痕，兜底全量项目列表
    pidmap = {}
    prev = ROOT / "state" / "ic_acceptance_batch.jsonl"
    if prev.exists():
        for ln in prev.open():
            r = json.loads(ln)
            if r.get("project") and r.get("pid"):
                pidmap[r["project"]] = r["pid"]
    c, pj = call(token, "GET", "/api/projects?limit=500")
    if c == 200:
        for p in (pj.get("items") or []):
            pidmap.setdefault(p["name"], p["pid"])
    print(f"pid 映射 {len(pidmap)} 条")

    conn = sqlite3.connect(ROOT / "foreman.db")
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT id, title FROM tasks WHERE type='IC待办' AND title LIKE '%完成情况补充%' "
                        "AND status NOT IN ('完成','已归档') ORDER BY title").fetchall()
    print(f"待办 {len(rows)} 张{'（dry-run）' if dry else ''}")
    done = 0
    manual = []
    for row in rows:
        if limit is not None and done >= limit:
            break
        m = re.search(r"\[(IC-\d{4}-\d+)\]", row["title"])
        if not m:
            continue
        ic = m.group(1)
        rec = {"ic": ic, "tid": row["id"], "ts": time.strftime("%F %T")}
        # 1. flow → 项目名（补充卡的 flow 返回原验收 flow）
        c, flow = call(token, "GET", f"/api/flows/{ic}")
        if c != 200 or flow.get("currentStepKey") != "supplement":
            rec.update(result="跳过", note=f"flow {c} step={flow.get('currentStepKey')}")
            log(rec)
            continue
        project = flow.get("projectName") or ""
        pid = pidmap.get(project)
        if not pid:
            rec.update(result="跳过", note=f"无pid（{project}）")
            log(rec)
            continue
        # 2. current → acceptance id
        c, cur = call(token, "GET", f"/api/projects/{pid}/stage-version-acceptances/current")
        cur0 = cur[0] if isinstance(cur, list) and cur else (cur if isinstance(cur, dict) else {})
        aid = cur0.get("version_acceptance_id")
        if c != 200 or not aid:
            rec.update(result="跳过", note=f"current {c} 无id")
            log(rec)
            continue
        # 3. supplement 全文（状态门）
        c, sup = call(token, "GET", f"/api/stage-version-acceptances/{aid}/supplement")
        if c != 200 or not sup.get("can_edit"):
            rec.update(result="跳过", note=f"supplement {c} can_edit={sup.get('can_edit')} state={sup.get('state')}")
            log(rec)
            continue
        goals = sup.get("goals") or []
        plan = []
        has_record = []
        for g in goals:
            pre = g.get("preliminary") or {}
            no_record = ("没有事务记录" in (g.get("hint_text") or "")) or \
                        (not pre.get("done_items") and not pre.get("completion_pct"))
            if no_record:
                plan.append((g["node_id"], NO_RECORD_TEXT))
            else:
                has_record.append({"goal": g.get("title", "")[:50],
                                   "done": pre.get("done_items"), "pct": pre.get("completion_pct")})
        rec.update(project=project, aid=aid, goals=len(goals), auto=len(plan), manual=len(has_record))
        if has_record:
            manual.append({"ic": ic, "project": project, "aid": aid, "items": has_record})
        if dry:
            rec.update(result="已探明")
            log(rec)
            done += 1
            continue
        # 4. 逐目标写入（仅无记录的；有记录的留人工）
        werr = None
        goal_rev = {g["node_id"]: ((g.get("current") or {}).get("revision")) for g in goals}
        for node_id, text in plan:
            c, out = call(token, "POST", f"/api/stage-version-acceptances/{aid}/supplement/goals/{node_id}",
                          multipart={"text": text, "baseRevision": goal_rev.get(node_id),
                                     "submission_key": uuid.uuid4().hex})
            if c not in (200, 201):
                werr = f"goal{node_id} {c}: {json.dumps(out, ensure_ascii=False)[:150]}"
                break
            time.sleep(0.3)
        if werr:
            rec.update(result="失败", note=werr)
            log(rec)
            done += 1
            continue
        # 5. 全部无记录才提交；有人工项的不提交（留给用户后处理）
        if not has_record:
            c, out = call(token, "POST", f"/api/stage-version-acceptances/{aid}/supplement/submit",
                          json_body={"submission_key": uuid.uuid4().hex})
            if c in (200, 201):
                rec.update(result="已提交", note=f"写{len(plan)}目标+submit {c}")
                conn.execute("UPDATE tasks SET status='完成', summary=?, updated_at=? WHERE id=?",
                             (f"完成情况已补充提交（{ic}，全目标如实未开展，API直连）",
                              time.strftime("%F %H:%M"), row["id"]))
                conn.commit()
            else:
                rec.update(result="失败", note=f"submit {c}: {json.dumps(out, ensure_ascii=False)[:150]}")
        else:
            rec.update(result="部分写入", note=f"写{len(plan)}条如实句；{len(has_record)}条有记录待人工后提交")
        log(rec)
        done += 1
        time.sleep(0.5)
    print(f"收尾：处理 {done} 张")
    if manual:
        (ROOT / "state" / "ic_supplement_manual.json").write_text(
            json.dumps(manual, ensure_ascii=False, indent=1))
        print(f"需人工看的 {len(manual)} 张已存 state/ic_supplement_manual.json")


if __name__ == "__main__":
    main()

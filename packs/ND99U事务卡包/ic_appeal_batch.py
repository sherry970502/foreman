#!/usr/bin/env python3
"""IC 版本验收评级批量申诉（2026-11-23 用户拍板：13 张构想主张 B、示例项目甲 v4.0 主张 B+）。

依据：
- 构想类：主创如实申报未开展；平台补充页初评按过渡期规则给 B（原文："本版本没有事务……
  按过渡期规则评 B"），终评 C 与该口径不一致，申请按过渡期规则评 B。
- 示例项目甲 v4.0：版本窗口内持续产出（（真实产出举例）、季度绩效（示例分数）
  示例评级——台账有据），申请 B+。

端点：POST /api/stage-version-acceptances/{aid}/appeal（body 字段 422 自动校准）。
留痕 state/ic_appeal_batch.jsonl。用法：--limit N / 全量。
"""
import json
import os
import re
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
LOG = ROOT / "state" / "ic_appeal_batch.jsonl"

REASON_IDEA = ("项目主创已如实申报：本版本内该构想未开展、无事务记录。平台补充页的初步等级"
               "按过渡期规则给出 B（平台原文：本版本没有事务，也没有切换前已验收的周计划，"
               "按过渡期规则评 B），终评 C 与该口径不一致。申请按过渡期规则评定为 B。")
REASON_JMH = ("「AI生产线-以示例项目甲为样例的美术史课件快速迭代」在本版本窗口内持续实质产出："
              "（此处按版本窗口内的真实产出逐条列举）、季度绩效考核（示例分数）"
              "（示例评级）。版本目标实际工作有据可查，申请评定为 B+。")
GRADE = {"default": "B", "jmh": "B+"}


def _token():
    cred = json.load(open(W2M / "work/web2mcp/affairs-20261110/profiles/complete/credentials.json"))
    return next(e["token"] for e in cred["auth"].values() if e.get("token", {}).get("mac_key"))


def call(token, method, path, body=None):
    url = BASE + path
    h = {"Authorization": nd_mac_header(method, url, token), "Accept": "application/json", "sdp-app-id": APP}
    kw = {}
    if body is not None:
        h["Content-Type"] = "application/json"
        kw["json"] = body
    r = httpx.request(method, url, headers=h, timeout=40, **kw)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, {"raw": r.text[:300]}


def log(rec):
    with LOG.open("a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"[{rec.get('ic')}] {rec['result']}: {rec.get('note','')[:110]}")


def appeal(token, ic, reason, grade):
    """精确构造（前端 appealStageVersionAcceptance 原样）：读数→提交。"""
    c, d = call(token, "GET", f"/api/stage-version-acceptances/{ic}")
    if c != 200:
        return False, f"读数 {c}"
    goals = [g.get("node_id") for g in (d.get("goals") or []) if g.get("node_id")]
    body = {"versionAcceptanceId": d["version_acceptance_id"],
            "ratingRevision": d["rating_revision"],
            "expected_overall_grade": grade,
            "reason": reason,
            "goal_ids": goals,
            "attachments": [],
            "submission_key": uuid.uuid4().hex}
    c, out = call(token, "POST", f"/api/stage-version-acceptances/{ic}/appeal", body)
    if c in (200, 201):
        return True, f"{c} 当前评 {d.get('grade')}→主张 {grade}"
    return False, f"{c}: {json.dumps(out, ensure_ascii=False)[:200]}"


def main():
    limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else None
    token = _token()
    c, pj = call(token, "GET", "/api/projects?limit=500")
    pidmap = {p["name"]: p["pid"] for p in (pj.get("items") or [])}
    import sqlite3
    conn = sqlite3.connect(ROOT / "foreman.db")
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT id, title FROM tasks WHERE title LIKE '%验收结论确认%' "
                        "AND status NOT IN ('完成','已归档') ORDER BY title").fetchall()
    print(f"待申诉 {len(rows)} 张")
    done = 0
    for row in rows:
        if limit is not None and done >= limit:
            break
        m = re.search(r"\[(IC-\d{4}-\d+)\]", row["title"])
        if not m:
            continue
        ic = m.group(1)
        rec = {"ic": ic, "tid": row["id"], "ts": time.strftime("%F %T")}
        c, flow = call(token, "GET", f"/api/flows/{ic}")
        if c != 200 or flow.get("currentStepKey") != "confirm":
            rec.update(result="跳过", note=f"flow {c} step={flow.get('currentStepKey')}")
            log(rec)
            continue
        project = flow.get("projectName") or ""
        is_jmh = "示例项目甲" in project
        reason = REASON_JMH if is_jmh else REASON_IDEA
        grade = GRADE["jmh"] if is_jmh else GRADE["default"]
        ok, note = appeal(token, ic, reason, grade)
        if ok:
            rec.update(result="已申诉", project=project, grade=grade, note=note)
            conn.execute("UPDATE tasks SET status='完成', summary=?, updated_at=? WHERE id=?",
                         (f"评级申诉已提交（{ic}，主张 {grade}，API直连）", time.strftime("%F %H:%M"), row["id"]))
            conn.commit()
        else:
            rec.update(result="失败", project=project, note=note)
        log(rec)
        done += 1
        time.sleep(0.6)
    print(f"收尾：处理 {done} 张，留痕 {LOG}")


if __name__ == "__main__":
    main()

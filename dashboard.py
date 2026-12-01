"""领班陈列馆：本地只读看板（2026-11-03 用户拍板一二期一起做；11-03 晚按用户六条意见改版）。

定位（用户 2026-10-21/11-03 两次拍板的交集）：只看不摸——页面上没有任何能改变世界的
按钮，所有操作依然走手机；这是"可视化的存储看板"，不是操作面板。

安全边界（天花板 §5 人情内容绝不外泄）：
- 只绑 127.0.0.1，绝不部署公网/云、绝不发 Artifact；
- foreman.db 以只读模式连接（mode=ro），全站无写端点、只收 GET；
- 文件查看路由白名单锁根目录，拒绝一切越界路径。

用法：python3 dashboard.py [端口]   （缺省 3340；launchd com.foreman.dashboard 常驻）
"""
import html
import json
import plistlib
import re
import sqlite3
import subprocess
import sys
import urllib.parse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 3340
AGENTS = Path.home() / "Library" / "LaunchAgents"

# 实例人物代号从 .env 读（档3 去实例化）：BOSS=拍板人代号（图谱中心、目标出处），
# USER_NAME=装机人姓名（目标墙个人层的数据键）。缺省值兼容未配置的旧 .env。
_ENV = {}
if (ROOT / ".env").exists():
    for _ln in (ROOT / ".env").read_text().splitlines():
        if "=" in _ln and not _ln.strip().startswith("#"):
            _k, _v = _ln.split("=", 1)
            _ENV[_k.strip()] = _v.strip()
BOSS = _ENV.get("FOREMAN_BOSS_NAME", "老板")
USER_NAME = _ENV.get("FOREMAN_AUTHOR_NAME", "")

ALLOWED_ROOTS = [ROOT / "state" / "情报", ROOT / "state" / "思考",
                 ROOT / "memory" / "项目", ROOT / "memory" / "世界",
                 ROOT / "memory" / "me", ROOT / "memory" / "单据类型",
                 ROOT / "memory" / "工作流", ROOT / "memory" / "机会"]
ALLOWED_FILES = [ROOT / "memory" / "人物志.md", ROOT / "memory" / "偏好.md",
                 ROOT / "memory" / "角色.md", ROOT / "memory" / "纠正记录.md",
                 ROOT / "memory" / "skill清单.md"]

TABS = [("tasks", "单据执行态"), ("advice", "建议箱"), ("jobs", "值班任务"),
        ("intel", "事件库"), ("projects", "项目档案"), ("world", "世界地图"),
        ("people", "人际地图"), ("profile", "画像")]

STATUS_ORDER = ["待处理", "执行中", "交付中", "AI互验", "验收通过", "待你确认",
                "等你指导", "卡住", "完成", "跳过"]
STATUS_HUE = {"待处理": "#2f6fed", "执行中": "#2f6fed", "交付中": "#8a5cf6",
              "AI互验": "#8a5cf6", "验收通过": "#0ea5a0", "待你确认": "#d97706",
              "等你指导": "#d97706", "卡住": "#dc2626", "完成": "#16a34a",
              "跳过": "#6b7280"}

JOB_DESC = {  # launchd 任务的人话说明（调度时间从 plist 实时读）
    "runonce": "全流程一轮：备份→自检→盘点→接单→情报→晨会→处理→日报→归档",
    "report": "晚报：当天战报 PDF 推手机",
    "listen": "Telegram 监听：你的消息、例外卡回复、/do 派活",
    "nightshift": "夜班攻坚：白天没消化完的队列",
    "learnall": "学徒：无规则单据实地看单、拟类型卡等你确认",
    "ensuredaily": "看门狗：保证每日任务没被漏跑",
    "vfgal-refresh": "vf-gallery 登录令牌自动续期",
    "dashboard": "本看板（127.0.0.1:3340，只读）",
}

PROFILE_DESC = {  # 画像页每个文件的人话说明
    "人物志": "同事与关键人的侧写（最高隐私级，绝不外泄）",
    "偏好": "你的品味偏好库——创作类节点自动注入（如：写歌词少叙事多意象）",
    "角色": "领班的角色档案与授权阶梯（L1-L3 你放权到哪级）",
    "纠正记录": "你纠正过我的地方——同错不犯第二次的依据",
    "skill清单": "技能分层清单：适配器（绑具体事务池）与方法论（通用脚手架）",
    "standing": "当前站位：你在组织里的位置与近期态势",
    "quiet": "免打扰时段配置（什么时候不推手机）",
    "moments": "高光时刻流水：值得记住的瞬间（倒序展示）",
    "portfolio": "作品集：经领班之手交付的成果",
    "重要性基准": "AI 推算的你当下主战场（项目权重，每日刷新，你的「我的修正」最优先）",
    "我的需求": "你亲口提过、还没做完的需求",
}


def db():
    conn = sqlite3.connect(f"file:{ROOT / 'foreman.db'}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def esc(s):
    return html.escape(str(s or ""))


def md_lite(text):
    """极简 Markdown 渲染：先整体转义，再放行少量结构。只读展示，不求全。"""
    out = []
    for line in esc(text).split("\n"):
        if line.startswith("### "):
            out.append(f"<h4>{line[4:]}</h4>")
        elif line.startswith("## "):
            out.append(f"<h3>{line[3:]}</h3>")
        elif line.startswith("# "):
            out.append(f"<h2>{line[2:]}</h2>")
        elif re.match(r"^\s*[-*] ", line):
            item = re.sub(r"^\s*[-*] ", "", line)
            out.append(f"<div class='li'>• {item}</div>")
        elif line.strip() == "":
            out.append("<div class='gap'></div>")
        else:
            out.append(f"<div>{line}</div>")
    body = "\n".join(out)
    body = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", body)
    return body


def reverse_dated_blocks(text):
    """把 md 里连续的「## 2026-xx-xx …」日期块倒排（流水账是日志，最新在上）。
    非日期标题与前言保持原位原序。"""
    lines = text.split("\n")
    blocks, cur = [], []
    for ln in lines:
        if ln.startswith("## "):
            if cur:
                blocks.append(cur)
            cur = [ln]
        else:
            if not cur:
                blocks.append([ln])  # 前言行各自成块
                continue
            cur.append(ln)
    if cur:
        blocks.append(cur)
    dated = re.compile(r"^## 20\d\d-\d\d")
    out, run = [], []
    for b in blocks:
        if b and dated.match(b[0]):
            run.append(b)
        else:
            if run:
                out.extend(reversed(run))
                run = []
            out.append(b)
    if run:
        out.extend(reversed(run))
    return "\n".join("\n".join(b) for b in out)


STYLE = """
:root{color-scheme:light dark;
  --bg:#f4f5f8;--panel:#ffffff;--line:#e6e8ee;--line2:#eef0f4;
  --ink:#1a2130;--mut:#687183;--faint:#99a1b3;
  --acc:#3463e0;--acc-soft:#3463e01a;
  --shadow:0 1px 2px rgba(22,28,45,.05),0 1px 1px rgba(22,28,45,.03);
  --shadow-hover:0 2px 6px rgba(22,28,45,.08),0 8px 24px rgba(22,28,45,.07)}
@media(prefers-color-scheme:dark){:root{
  --bg:#101216;--panel:#191c22;--line:#272b33;--line2:#20242b;
  --ink:#e8eaf0;--mut:#9aa2b2;--faint:#6b7283;
  --acc:#5a82f0;--acc-soft:#5a82f026;
  --shadow:0 1px 2px rgba(0,0,0,.4);--shadow-hover:0 4px 18px rgba(0,0,0,.5)}}
*{box-sizing:border-box}
body{margin:0;font:14px/1.65 -apple-system,"SF Pro SC","PingFang SC",
  "Helvetica Neue",sans-serif;background:var(--bg);color:var(--ink);
  -webkit-font-smoothing:antialiased}
header{position:sticky;top:0;z-index:9;display:flex;align-items:center;gap:14px;
  padding:13px 26px;background:color-mix(in srgb,var(--panel) 86%,transparent);
  backdrop-filter:blur(12px);border-bottom:1px solid var(--line)}
h1{font-size:16px;font-weight:700;letter-spacing:.3px;margin:0}
h1::before{content:'◉';color:var(--acc);margin-right:8px;font-size:13px}
.muted{color:var(--mut);font-size:12px}
nav{display:flex;gap:2px;padding:10px 22px 2px;flex-wrap:wrap;max-width:1240px}
.tab{padding:7px 14px;border-radius:9px;text-decoration:none;color:var(--mut);
  font-size:13.5px;transition:all .15s}
.tab:hover{background:var(--acc-soft);color:var(--acc)}
.tab.on{background:var(--acc);color:#fff;font-weight:600;
  box-shadow:0 2px 8px color-mix(in srgb,var(--acc) 40%,transparent)}
main{padding:16px 26px 40px;max-width:1240px}
h2,h3,h4{margin:18px 0 6px;letter-spacing:.2px}
h3{font-size:15px}
a{color:inherit}
.cards{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:16px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:13px;
  padding:12px 18px 10px;min-width:92px;text-decoration:none;color:inherit;
  box-shadow:var(--shadow);transition:all .15s}
.card:hover{transform:translateY(-1px);box-shadow:var(--shadow-hover)}
.card b{font-size:22px;display:block;font-variant-numeric:tabular-nums;
  letter-spacing:-.5px;line-height:1.2}
.card{font-size:12px;color:var(--mut)}
table{border-collapse:separate;border-spacing:0;width:100%;background:var(--panel);
  border:1px solid var(--line);border-radius:13px;overflow:hidden;
  box-shadow:var(--shadow)}
th{font-size:11.5px;color:var(--faint);text-transform:uppercase;
  letter-spacing:.6px;padding:10px 12px;border-bottom:1px solid var(--line);
  text-align:left;background:color-mix(in srgb,var(--panel) 60%,var(--bg))}
td{padding:9px 12px;border-bottom:1px solid var(--line2);text-align:left;
  vertical-align:top;font-size:13px}
tr:last-child td{border-bottom:none}
tbody tr:hover td,tr:hover td{background:var(--acc-soft)}
.pill{display:inline-block;padding:2px 10px;border-radius:99px;color:#fff;
  font-size:11.5px;font-weight:600;white-space:nowrap;letter-spacing:.3px}
.tag{display:inline-block;padding:1px 9px;border-radius:99px;
  background:var(--acc-soft);color:var(--acc);font-size:11.5px;margin-left:8px;
  font-weight:600}
.row{display:block;background:var(--panel);border:1px solid var(--line);
  border-radius:12px;padding:11px 16px;margin-bottom:8px;text-decoration:none;
  color:inherit;box-shadow:var(--shadow);transition:all .15s}
.row:hover{border-color:var(--acc);transform:translateX(2px);
  box-shadow:var(--shadow-hover)}
.row .sub{color:var(--mut);font-size:12px;margin-top:2px}
.doc{background:var(--panel);border:1px solid var(--line);border-radius:13px;
  padding:22px 28px;max-width:900px;box-shadow:var(--shadow)}
.doc .li{margin-left:8px;padding:1px 0}
.gap{height:10px}
.cols{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:12px}
.mcard{background:var(--panel);border:1px solid var(--line);border-radius:12px;
  padding:14px 16px;box-shadow:var(--shadow);transition:box-shadow .15s}
.mcard:hover{box-shadow:var(--shadow-hover)}
.mcard h4{margin:0 0 8px;font-size:14px}
.mcard .fld{font-size:12.5px;margin-top:6px;color:var(--ink)}
.mcard .fld b{color:var(--faint);font-weight:600;font-size:11px;
  text-transform:uppercase;letter-spacing:.5px;margin-right:4px}
.chips{display:flex;gap:7px;flex-wrap:wrap;margin:8px 0 14px}
.chip{background:var(--panel);border:1px solid var(--line);border-radius:99px;
  padding:3px 12px;font-size:12px;color:var(--mut);text-decoration:none;
  box-shadow:var(--shadow);transition:all .15s}
.chip:hover{border-color:var(--acc);color:var(--acc)}
details.mcard summary{list-style:none;outline:none}
details.mcard summary::-webkit-details-marker{display:none}
details.mcard summary::after{content:'›';float:right;color:var(--faint);
  transition:transform .2s;font-size:16px}
details[open].mcard summary::after{transform:rotate(90deg)}
pre{background:color-mix(in srgb,var(--panel) 50%,var(--bg));border-radius:10px;
  padding:14px;overflow-x:auto;font-size:12.5px;line-height:1.5}
footer{padding:26px;color:var(--faint);font-size:12px;text-align:center}
.tl{border-left:2px solid var(--line);margin-left:6px;padding-left:18px;max-width:860px}
.tl-item{position:relative;margin-bottom:14px;background:var(--panel);
  border:1px solid var(--line);border-radius:12px;padding:10px 14px;
  box-shadow:var(--shadow)}
.tl-item::before{content:'';position:absolute;left:-24px;top:16px;width:9px;
  height:9px;border-radius:99px;background:var(--acc);
  box-shadow:0 0 0 3px var(--acc-soft)}
.tl-head{display:flex;gap:8px;align-items:center;margin-bottom:4px}
.tl-body{font-size:13px}
.sec-panel{display:none}
.sec-panel.on{display:block}
.chip.sec-tab.on{background:var(--acc);color:#fff;border-color:var(--acc);font-weight:600}
"""


def _supply_chip():
    """供应链红条（2026-11-10）：哨兵状态文件里有断线就在头部亮红，四线全通不占位。"""
    f = ROOT / "state" / "供应链.json"
    try:
        lines = json.loads(f.read_text()).get("lines", {})
    except Exception:
        return ""
    down = [n for n, s in lines.items() if not s.get("up")]
    if not down:
        return ""
    return ("<span class='pill' style='background:#dc2626'>⚠ 供应链断线: "
            + "、".join(esc(d) for d in down) + "</span>")


def page(tab, inner):
    nav = "".join(
        f"<a class='tab{' on' if t == tab else ''}' href='/?tab={t}'>{label}</a>"
        for t, label in TABS)
    refresh = "<meta http-equiv='refresh' content='60'>" if tab in ("tasks", "jobs") else ""
    return f"""<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">{refresh}
<title>领班陈列馆</title><style>{STYLE}</style></head><body>
<header><h1>领班陈列馆</h1>
<span class="muted">只读陈列 · 仅本机 · {datetime.now().strftime('%m-%d %H:%M')}</span>{_supply_chip()}</header>
<nav>{nav}</nav><main>{inner}</main>
<footer>只看不摸 —— 看板不承载任何操作，处理单据请回 Telegram</footer></body></html>"""


# ---------- 单据执行态 ----------

def view_advice(q):
    """建议箱（2026-11-13 用户拍板）：AI 主动给你的建议/任务/机会的收口——起点是 AI，
    不是事务池接来的活。聚合 state/AI建议.json（孵化/自发投递）+ memory/机会/（AI 发现的机会）。
    让建议不随日报蒸发，你有空进来看、回、采纳。"""
    out = ["<p class='muted'>AI 主动给你的建议、要你看/想/答的任务、发现的机会——"
           "起点是 AI，不是你的事务池。不随日报过期，有空进来看。</p>"]
    # ① AI 建议/任务
    adv = ROOT / "state" / "AI建议.json"
    items = []
    try:
        items = json.loads(adv.read_text()) if adv.exists() else []
    except Exception:
        items = []
    pending = [i for i in items if i.get("状态") == "待你"]
    out.append(f"<h3>待你看/回（{len(pending)}）</h3>")
    if not pending:
        out.append("<p class='muted'>暂无待处理建议。</p>")
    hue = {"了解": "#3463e0", "思考": "#8a5cf6", "回答": "#d97706",
           "已做待反馈": "#0ea5a0", "建议": "#3463e0"}
    for it in reversed(pending[-20:]):
        c = hue.get(it.get("类型"), "#667")
        out.append(f"<div class='mcard' style='border-left:3px solid {c}'>"
                   f"<div style='display:flex;gap:8px;align-items:center'>"
                   f"<span class='pill' style='background:{c}'>{esc(it.get('类型','建议'))}</span>"
                   f"<b>{esc(it.get('标题',''))}</b>"
                   f"<span class='muted' style='margin-left:auto'>{esc(it.get('日期',''))}</span></div>"
                   f"<div style='margin-top:6px;font-size:13px'>{md_lite(it.get('内容',''))}</div>"
                   + (f"<div class='fld'><b>为什么</b> {esc(it.get('为什么',''))}</div>"
                      if it.get("为什么") else "") + "</div>")
    # ② AI 发现的机会
    opp = ROOT / "memory" / "机会"
    opps = sorted((p for p in opp.glob("*.md") if not p.stem.startswith("_")),
                  key=lambda p: -p.stat().st_mtime) if opp.exists() else []
    if opps:
        out.append(f"<h3>AI 发现的机会（{len(opps)}）</h3>")
        for p in opps:
            rel = urllib.parse.quote(str(p.relative_to(ROOT)))
            st = re.search(r"^- 状态[:：]\s*(.+)$", p.read_text()[:500], re.M)
            tag = f"<span class='tag'>{esc(st.group(1)[:16])}</span>" if st else ""
            out.append(f"<a class='row' href='/view?f={rel}'><b>{esc(p.stem)}</b>{tag}</a>")
    return "".join(out)


def view_tasks(q):
    conn = db()
    counts = dict(conn.execute(
        "SELECT status, COUNT(*) FROM tasks GROUP BY status").fetchall())
    want = q.get("status", [None])[0]
    cards = ["<div class='cards'>"]
    for st in STATUS_ORDER:
        n = counts.get(st, 0)
        if not n:
            continue
        hue = STATUS_HUE.get(st, "#667")
        on = "outline:2px solid " + hue if want == st else ""
        cards.append(f"<a class='card' style='{on}' href='/?tab=tasks&status="
                     f"{urllib.parse.quote(st)}'><b style='color:{hue}'>{n}</b>{st}</a>")
    cards.append(f"<a class='card' href='/?tab=tasks'><b>{sum(counts.values())}</b>全部</a></div>")
    sql = "SELECT * FROM tasks"
    args = ()
    if want:
        sql += " WHERE status=?"
        args = (want,)
    sql += " ORDER BY updated_at DESC LIMIT 200"
    rows = ["<table><tr><th>单据</th><th>类型</th><th>状态</th><th>截止</th>"
            "<th>失败</th><th>更新</th><th>一句话近况</th></tr>"]
    for r in conn.execute(sql, args):
        hue = STATUS_HUE.get(r["status"], "#667")
        rows.append(
            f"<tr><td style='min-width:180px'><b>{esc(r['id'])}</b><br>"
            f"<span style='font-size:12px'>{esc(r['title'])}</span></td>"
            f"<td>{esc(r['type'])}</td>"
            f"<td><span class='pill' style='background:{hue}'>{esc(r['status'])}</span></td>"
            f"<td>{esc((r['deadline'] or '')[:16])}</td>"
            f"<td>{r['fail_count'] or 0}</td>"
            f"<td class='muted'>{esc((r['updated_at'] or '')[5:16])}</td>"
            f"<td class='muted' style='min-width:260px;max-width:460px'>"
            f"{esc(r['summary'] or '')}</td></tr>")
    rows.append("</table>")
    conn.close()
    return "".join(cards) + "".join(rows)


# ---------- 值班任务（launchd） ----------

def _plist_schedule(p):
    try:
        with open(p, "rb") as f:
            d = plistlib.load(f)
    except Exception:
        return "?"
    cal = d.get("StartCalendarInterval")
    if cal:
        if isinstance(cal, dict):
            cal = [cal]
        return "、".join(f"{c.get('Hour', 0):02d}:{c.get('Minute', 0):02d}" for c in cal) + " 每天"
    if d.get("StartInterval"):
        return f"每 {d['StartInterval'] // 60} 分钟"
    if d.get("KeepAlive"):
        return "常驻（崩了自动拉起）"
    return "手动"


def view_jobs(q):
    status = {}
    try:
        out = subprocess.run(["launchctl", "list"], capture_output=True,
                             text=True, timeout=10).stdout
        for ln in out.splitlines():
            parts = ln.split("\t")
            if len(parts) == 3 and parts[2].startswith("com.foreman."):
                status[parts[2]] = (parts[0], parts[1])  # (pid 或 -, 上次退出码)
    except Exception:
        pass
    rows = ["<p class='muted'>领班的 launchd 值班表（实时读系统）：谁在岗、几点上班、最近活动。</p>",
            "<table><tr><th>任务</th><th>排班</th><th>现在</th><th>上次退出</th>"
            "<th>最近日志活动</th><th>干什么</th></tr>"]
    for p in sorted(AGENTS.glob("com.foreman.*.plist")):
        label = p.stem
        short = label.replace("com.foreman.", "")
        pid, lastexit = status.get(label, ("未加载", "?"))
        running = pid not in ("-", "未加载") and str(pid).isdigit()
        now_txt = (f"<span class='pill' style='background:#16a34a'>在跑 pid {pid}</span>"
                   if running else
                   ("<span class='pill' style='background:#6b7280'>待命</span>"
                    if pid == "-" else
                    "<span class='pill' style='background:#dc2626'>未加载</span>"))
        log = ROOT / "logs" / f"launchd-{short}.log"
        if not log.exists() and short == "dashboard":
            log = ROOT / "logs" / "dashboard.log"
        act = (datetime.fromtimestamp(log.stat().st_mtime).strftime("%m-%d %H:%M")
               if log.exists() else "—")
        exit_txt = lastexit if lastexit not in ("0", "?") else ("正常" if lastexit == "0" else "?")
        rows.append(f"<tr><td><b>{esc(short)}</b></td><td>{esc(_plist_schedule(p))}</td>"
                    f"<td>{now_txt}</td><td>{esc(exit_txt)}</td>"
                    f"<td class='muted'>{act}</td><td>{esc(JOB_DESC.get(short, ''))}</td></tr>")
    rows.append("</table>")
    return "".join(rows)


# ---------- 事件库 ----------

def _file_rows(root, title, note="", limit=80, subs=None):
    files = sorted((p for p in root.glob("*.md")), key=lambda p: p.stat().st_mtime,
                   reverse=True) if root.exists() else []
    out = [f"<h3>{title}（{len(files)}）</h3>"]
    if note:
        out.append(f"<p class='muted'>{note}</p>")
    for p in files[:limit]:
        rel = urllib.parse.quote(str(p.relative_to(ROOT)))
        mtime = datetime.fromtimestamp(p.stat().st_mtime).strftime("%m-%d %H:%M")
        sub = f"<div class='sub'>{esc(subs(p))}</div>" if subs else ""
        out.append(f"<a class='row' href='/view?f={rel}'><b>{esc(p.stem)}</b>"
                   f" <span class='muted'>{mtime}</span>{sub}</a>")
    return "".join(out)


def view_intel(q):
    left = _file_rows(
        ROOT / "state" / "情报", "外部情报（值班采回的世界动静）",
        note="情报值班每天出门看世界带回来的（看什么由值班卡决定，文件名即栏目）。")
    right = _file_rows(
        ROOT / "state" / "思考", "日报（发给你的那份）",
        note="每天 18:00 推到你手机的日报在这里存底（网页版原稿，PDF 同内容）。")
    return f"<div class='cols'><div>{left}</div><div>{right}</div></div>"


# ---------- 项目档案 ----------

def _importance():
    """从 memory/me/重要性基准.md 解析项目权重分：{项目名: 分}。"""
    f = ROOT / "memory" / "me" / "重要性基准.md"
    scores = {}
    if f.exists():
        for m in re.finditer(r"^- (.+?)：([\d.]+) 分", f.read_text(), re.M):
            scores[m.group(1).strip()] = float(m.group(2))
    return scores


def view_projects(q):
    scores = _importance()

    def score_of(p):
        for name, s in scores.items():
            if name in p.stem or p.stem in name:
                return s
        return -1.0

    root = ROOT / "memory" / "项目"
    files = sorted(root.glob("*.md"), key=lambda p: (-score_of(p), -p.stat().st_mtime))
    out = ["<h3>项目档案（按重要性排序）</h3>",
           f"<p class='muted'>排序 = 重要性基准的项目权重分（近14天活跃×4 + {BOSS}近期提及×3 + 存量×0.2，"
           "每日刷新；你在基准文件「我的修正」里写的最优先）。点进档案后，流水账已按日志习惯倒排、最新在上。</p>"]
    if scores:
        top = sorted(scores.items(), key=lambda kv: -kv[1])[:10]
        mx = top[0][1] or 1
        bars = [f"<svg viewBox='0 0 760 {len(top) * 30 + 6}' style='width:100%;max-width:780px;margin-bottom:12px'>"]
        for i, (name, s) in enumerate(top):
            y = i * 30 + 4
            w = max(4, int(560 * s / mx))
            bars.append(f"<text x='96' y='{y + 15}' text-anchor='end' font-size='12' "
                        f"fill='#889'>{esc(name[:8])}</text>"
                        f"<rect x='104' y='{y}' width='{w}' height='20' rx='4' "
                        f"fill='#2f6fed' opacity='{0.95 - i * 0.07}'/>"
                        f"<text x='{108 + w}' y='{y + 15}' font-size='12' "
                        f"fill='#889'>{s:.0f}</text>")
        bars.append("</svg>")
        out.append("".join(bars))
    for p in files:
        rel = urllib.parse.quote(str(p.relative_to(ROOT)))
        s = score_of(p)
        badge = (f"<span class='tag' style='background:#2f6fed22'>权重 {s:.0f}</span>"
                 if s >= 0 else "<span class='tag'>未入基准</span>")
        mtime = datetime.fromtimestamp(p.stat().st_mtime).strftime("%m-%d %H:%M")
        out.append(f"<a class='row' href='/view?f={rel}'><b>{esc(p.stem)}</b>{badge}"
                   f" <span class='muted'>{mtime}</span></a>")
    opp = ROOT / "memory" / "机会"
    opps = sorted((p for p in opp.glob("*.md") if not p.stem.startswith("_")),
                  key=lambda p: -p.stat().st_mtime) if opp.exists() else []
    if opps:
        out.append("<h3>机会流水线（孵化建档，等验证/验证中）</h3>"
                   f"<p class='muted'>从{BOSS}思路与外部市场挖出的净新机会——一案一档，"
                   "带成败手筋与预登记读数，不再随日报蒸发。规则见 _规则.md。</p>")
        for p in opps:
            rel = urllib.parse.quote(str(p.relative_to(ROOT)))
            st = re.search(r"^- 状态[:：]\s*(.+)$", p.read_text()[:600], re.M)
            tag = f"<span class='tag'>{esc(st.group(1)[:18])}</span>" if st else ""
            out.append(f"<a class='row' href='/view?f={rel}'><b>{esc(p.stem)}</b>{tag}</a>")
    return "".join(out)


# ---------- 世界地图 ----------

def _load_cards_brief():
    """单据类型卡速览：名称 / 放权等级 / 处理路线 / MCP 档位 / 规则第一句。"""
    cards = []
    for p in sorted((ROOT / "memory" / "单据类型").glob("*.md")):
        txt = p.read_text(errors="replace")

        def field(name):
            m = re.search(rf"^- {name}[:：]\s*(.+)$", txt, re.M)
            return m.group(1).strip() if m else ""
        cards.append({
            "名称": p.stem, "rel": str(p.relative_to(ROOT)),
            "放权": field("放权等级"), "路线": field("处理路线"),
            "契约": field("MCP契约"), "档位": field("MCP提交"),
            "规则": field("处理规则")[:72],
        })
    return cards


def view_world(q):
    # 能力面板：实时从配置与卡库计算，回答"它现在到底会干什么"
    out = ["<h3>能力面板（实时计算）</h3>"]
    try:
        import json as _json
        servers = list(_json.load(open(ROOT / "state" / "mcp-office.json"))
                       ["mcpServers"].keys())
    except Exception:
        servers = []
    out.append(f"<p class='muted'>MCP 服务 {len(servers)} 个（不开浏览器就能读/办的通道）：</p>"
               "<div class='chips'>"
               + "".join(f"<span class='chip'>{esc(s)}</span>" for s in servers)
               + "</div>")
    wf = sorted((ROOT / "memory" / "工作流").glob("*.md"))
    out.append(f"<p class='muted'>工作流卡 {len(wf)} 张（/do 一句话就能跑的多节点流程，"
               "含 Suno 出歌、网站转MCP 等）：</p><div class='chips'>"
               + "".join(
                   f"<a class='chip' href='/view?f={urllib.parse.quote(str(p.relative_to(ROOT)))}'>"
                   f"{esc(p.stem)}</a>" for p in wf) + "</div>")
    cards = _load_cards_brief()
    armed = [c for c in cards if c["契约"]]
    out.append(f"<p class='muted'>单据类型卡 {len(cards)} 张——每张是一类单的完整处理规则；"
               f"其中 {len(armed)} 张已接 MCP 契约。放权等级：1=按规则直办，2=办完报备。点名称看全文规则。</p>")
    out.append("<table><tr><th>类型</th><th>放权</th><th>处理路线</th>"
               "<th>MCP</th><th>规则（开头）</th></tr>")
    for c in sorted(cards, key=lambda c: (not c["契约"], c["名称"])):
        mcp = (f"<span class='pill' style='background:#0ea5a0'>{esc(c['契约'])}·{esc(c['档位'] or '—')}</span>"
               if c["契约"] else "<span class='muted'>浏览器</span>")
        rel = urllib.parse.quote(c["rel"])
        out.append(f"<tr><td><a href='/view?f={rel}'><b>{esc(c['名称'])}</b></a></td>"
                   f"<td>{esc(c['放权'])}</td><td>{esc(c['路线'][:26])}</td>"
                   f"<td>{mcp}</td><td class='muted'>{esc(c['规则'])}</td></tr>")
    out.append("</table>")
    out.append(_file_rows(ROOT / "memory" / "世界",
                          "世界档案（工具册 / 公司图谱 / 市场地图 / 目标树）",
                          note="市场地图已做成赛道卡片、最新在上。"))
    return "".join(out)


def render_project_file(text, score=None):
    """项目档案详情：上半区六节结构板块→卡片网格；下半区流水账→时间线（最新在上，
    角色标签区分 用户/领班，前 12 条展开、更早的收进折叠）。"""
    m = re.search(r"^## 流水账.*$", text, re.M)
    struct, ledger = (text[:m.start()], text[m.end():]) if m else (text, "")
    out = []
    # 头部：标题 + 标签行 + 权重
    title = re.search(r"^# (.+)$", struct, re.M)
    tags = re.search(r"^- 标签[:：]\s*(.+)$", struct, re.M)
    head = f"<h2 style='margin-top:4px'>{esc(title.group(1)) if title else ''}"
    if score is not None and score >= 0:
        head += f"<span class='tag'>权重 {score:.0f}</span>"
    head += "</h2>"
    if tags:
        chips = "".join(f"<span class='chip'>{esc(t.strip())}</span>"
                        for t in re.split(r"[、,，]", tags.group(1)) if t.strip())
        head += f"<div class='chips'>{chips}</div>"
    out.append(head)
    # 结构板块：章节筛选器（2026-11-04 用户反馈竖列太长屏效差）——点什么看什么，首屏铺开
    secs = [(n.strip(), b.strip()) for n, b in
            re.findall(r"^## (.+?)$([\s\S]*?)(?=^## |\Z)", struct, re.M) if b.strip()]
    if secs:
        out.append("<div class='chips sec-tabs'>")
        for i, (name, _) in enumerate(secs):
            on = " on" if i == 0 else ""
            out.append(f"<a class='chip sec-tab{on}' onclick='showSec({i})'"
                       f" style='cursor:pointer'>{esc(name)}</a>")
        out.append("</div>")
        for i, (name, body) in enumerate(secs):
            on = " on" if i == 0 else ""
            out.append(f"<div class='sec-panel{on}' id='sec-{i}'>"
                       f"<div class='doc' style='max-width:none'>{md_lite(body)}</div></div>")
        out.append("""<script>function showSec(i){
  document.querySelectorAll('.sec-panel').forEach((p,j)=>p.classList.toggle('on',j===i));
  document.querySelectorAll('.sec-tab').forEach((t,j)=>t.classList.toggle('on',j===i));
}</script>""")
    # 流水账时间线
    entries = re.findall(r"^## (20\d\d-\d\d-\d\d[^\n·]*)·\s*(.+?)$([\s\S]*?)(?=^## |\Z)",
                         ledger, re.M)
    if entries:
        out.append(f"<h3>流水账 · {len(entries)} 条（最新在上）</h3><div class='tl'>")

        def tl_item(when, actor, body):
            who = actor.strip()
            hue = "#d97706" if who.startswith("用户") else "#3463e0"
            b = md_lite(body.strip()) if body.strip() else ""
            return (f"<div class='tl-item'><div class='tl-head'>"
                    f"<span class='tag' style='margin-left:0'>{esc(when.strip())}</span>"
                    f"<span class='pill' style='background:{hue}'>{esc(who[:22])}</span>"
                    f"</div><div class='tl-body'>{b}</div></div>")
        recent, older = entries[::-1][:12], entries[::-1][12:]
        for when, actor, body in recent:
            out.append(tl_item(when, actor, body))
        if older:
            out.append(f"<details><summary class='muted' style='cursor:pointer;"
                       f"padding:8px 0'>更早的 {len(older)} 条…</summary>")
            for when, actor, body in older:
                out.append(tl_item(when, actor, body))
            out.append("</details>")
        out.append("</div>")
    return "".join(out)


def render_goal_tree(text):
    """目标树可视化：公司→项目→个人三层，每层的加粗句是节点卡（点开看全文）。"""
    # 只认行首的节标题——正文说明句里也会出现「## 我的修正」字样（11-03 实翻车）
    text = re.split(r"^## 我的修正", text, flags=re.M)[0]
    layers = []
    for m in re.finditer(r"^## (.+?)$([\s\S]*?)(?=^## |\Z)", text, re.M):
        name, body = m.group(1).strip(), m.group(2)
        nodes = []
        for para in re.split(r"\n\s*\n", body):
            para = para.strip().lstrip("- ").strip()
            bm = re.match(r"\*\*(.+?)\*\*", para)
            if not bm:
                continue
            title = bm.group(1).strip().rstrip("。：:")
            rest = para[bm.end():].strip()
            nodes.append((title, rest))
        if nodes:
            layers.append((name, nodes))
    # 层名来自数据文件标题（实例数据），配色按层序给，不写死任何人名
    palette = ["#2f6fed", "#8a5cf6", "#0ea5a0"]
    out = [f"<p class='muted'>三层目标树：公司 → 项目 → 你。每张节点卡可点开看依据原文"
           f"（出处都是{BOSS}会议原话或单据口径）。</p>"]
    for i, (name, nodes) in enumerate(layers):
        c = palette[i] if i < len(palette) else "#667"
        if i:
            out.append("<div style='text-align:center;color:#99a;font-size:18px'>↓</div>")
        out.append(f"<div style='margin:6px 0 14px'>"
                   f"<span class='pill' style='background:{c}'>{esc(name)}</span>"
                   f"<div class='cols' style='margin-top:8px'>")
        for title, rest in nodes:
            body = md_lite(rest) if rest else ""
            out.append(f"<details class='mcard' style='border-left:3px solid {c}'>"
                       f"<summary style='cursor:pointer'><b>{esc(title)}</b></summary>"
                       f"<div style='margin-top:6px;font-size:13px'>{body}</div></details>")
        out.append("</div></div>")
    return "".join(out)


def render_org_map(text):
    """公司图谱可视化：谁管什么 → 放射状人物图（拍板人 BOSS 居中），下面跟人物卡与其风格。"""
    who = re.search(r"## 谁管什么\n([\s\S]*?)(?=^## )", text, re.M)
    people = []
    if who:
        for ln in who.group(1).split("\n"):
            m = re.match(r"- (.+?)[:：](.+)", ln.strip())
            if m:
                people.append((m.group(1).strip(), m.group(2).strip()))
    style = re.search(r"## " + re.escape(BOSS) + r" 风格\n([\s\S]*?)(?=^## |\Z)", text, re.M)
    out = []
    center = next((p for p in people if p[0] == BOSS), None)
    ring = [p for p in people if p[0] != BOSS]
    if ring:
        import math
        W, H, CX, CY = 920, 520, 460, 260
        RX, RY = 360, 195
        svg = [f"<svg viewBox='0 0 {W} {H}' style='width:100%;max-width:960px'>"]
        pos = []
        for i, (name, duty) in enumerate(ring):
            a = 2 * math.pi * i / len(ring) - math.pi / 2
            x, y = CX + RX * math.cos(a), CY + RY * math.sin(a)
            pos.append((x, y, name, duty))
            svg.append(f"<line x1='{CX}' y1='{CY}' x2='{x:.0f}' y2='{y:.0f}' "
                       f"stroke='#8886' stroke-width='1'/>")
        svg.append(f"<circle cx='{CX}' cy='{CY}' r='34' fill='#2f6fed'/>"
                   f"<text x='{CX}' y='{CY + 5}' text-anchor='middle' fill='#fff' "
                   f"font-size='16' font-weight='700'>{esc(BOSS[:4])}</text>")
        for x, y, name, duty in pos:
            svg.append(f"<a href='#p-{esc(name)}'><circle cx='{x:.0f}' cy='{y:.0f}' r='26' "
                       f"fill='#0ea5a0' opacity='0.92'><title>{esc(duty)}</title></circle>"
                       f"<text x='{x:.0f}' y='{y + 4:.0f}' text-anchor='middle' fill='#fff' "
                       f"font-size='12'>{esc(name[:4])}</text></a>")
        svg.append("</svg>")
        out.append(f"<p class='muted'>放射图：{esc(BOSS)}居中（唯一拍板人），圈上是关键人——"
                   "悬停看职责，点头像跳到下面的人物卡。</p>" + "".join(svg))
    out.append("<div class='cols'>")
    if center:
        out.append(f"<div class='mcard' id='p-{esc(BOSS)}' style='border-left:3px solid #2f6fed'>"
                   f"<h4>{esc(BOSS)}</h4><div class='fld'>{esc(center[1])}</div></div>")
    for name, duty in ring:
        out.append(f"<div class='mcard' id='p-{esc(name)}' style='border-left:3px solid #0ea5a0'>"
                   f"<h4>{esc(name)}</h4><div class='fld'>{esc(duty)}</div></div>")
    out.append("</div>")
    if style:
        out.append(f"<h3>{esc(BOSS)} 风格</h3><div class='doc'>" + md_lite(style.group(1)) + "</div>")
    return "".join(out)


def render_market_map(text):
    """市场地图专用渲染：每个赛道一张卡，标日期，倒排（最新在上）。"""
    pre = []
    cards = []
    date = ""
    for ln in text.split("\n"):
        m = re.match(r"^## (20\d\d-\d\d-\d\d)", ln)
        if m:
            date = m.group(1)
            continue
        if ln.startswith("- 赛道："):
            body = ln[2:]
            parts = body.split("｜")
            name = parts[0].replace("赛道：", "").strip()
            flds = []
            for seg in parts[1:]:
                if "：" in seg:
                    k, v = seg.split("：", 1)
                    flds.append((k.strip(), v.strip()))
                else:
                    flds.append(("", seg.strip()))
            cards.append((date, name, flds))
        elif not date and ln.strip() and not ln.startswith("# "):
            pre.append(ln)
    out = [f"<p class='muted'>{esc(' '.join(pre))}</p>", "<div class='cols'>"]
    for date, name, flds in reversed(cards):
        rows = "".join(
            f"<div class='fld'><b>{esc(k) or '·'}</b> {esc(v)}</div>" for k, v in flds)
        out.append(f"<div class='mcard'><h4>{esc(name)}"
                   f"<span class='tag'>{esc(date)}</span></h4>{rows}</div>")
    out.append("</div>")
    return "".join(out)


# ---------- 人际 / 画像 ----------

def view_people(q):
    p = ROOT / "memory" / "人物志.md"
    inner = (md_lite(reverse_dated_blocks(p.read_text()))
             if p.exists() else "<i>人物志还没有内容。</i>")
    g = ROOT / "memory" / "世界" / "公司图谱.md"
    link = (f"<a class='row' href='/view?f={urllib.parse.quote(str(g.relative_to(ROOT)))}'>"
            "<b>公司图谱</b>（谁管什么 / 关键人 / 风格）</a>" if g.exists() else "")
    return (f"{link}<p class='muted'>人物志按时间倒排，最新观察在上。此页内容属最高隐私级，"
            f"只存在这台电脑上。</p><div class='doc'>{inner}</div>")


def view_profile(q):
    out = ["<h3>画像与偏好</h3>",
           "<p class='muted'>这是「领班眼中的你」的全部构成，每个文件都标了它是干什么的。</p>"]

    def row(p, label=None):
        rel = urllib.parse.quote(str(p.relative_to(ROOT)))
        name = label or p.stem
        desc = PROFILE_DESC.get(p.stem, "")
        return (f"<a class='row' href='/view?f={rel}'><b>{esc(name)}</b>"
                f"<div class='sub'>{esc(desc)}</div></a>")
    for f in ALLOWED_FILES:
        if f.exists():
            out.append(row(f))
    me = ROOT / "memory" / "me"
    if me.exists():
        for p in sorted(me.iterdir()):
            if p.is_file():
                out.append(row(p, f"me / {p.name}"))
    return "".join(out)


# ---------- 文件查看 ----------

def view_file(q):
    rel = q.get("f", [""])[0]
    target = (ROOT / rel).resolve()
    ok = any(target == f for f in ALLOWED_FILES) or any(
        str(target).startswith(str(r.resolve()) + "/") for r in ALLOWED_ROOTS)
    if not ok or not target.is_file():
        return None
    text = target.read_text(errors="replace")
    if target.name == "市场地图.md":
        body = render_market_map(text)
    elif target.name == "目标树.md":
        body = render_goal_tree(text)
    elif target.name == "公司图谱.md":
        body = render_org_map(text)
    elif target.parent == ROOT / "memory" / "项目":
        sc = next((s for n, s in _importance().items()
                   if n in target.stem or target.stem in n), None)
        body = render_project_file(text, sc)
    elif target.suffix == ".md":
        if target.name == "人物志.md":
            text = reverse_dated_blocks(text)
        body = md_lite(text)
    elif target.suffix in (".log",):
        lines = text.rstrip("\n").split("\n")
        body = ("<p class='muted'>日志倒排，最新在上。</p><pre>"
                + esc("\n".join(reversed(lines))) + "</pre>")
    else:
        body = f"<pre>{esc(text)}</pre>"
    return (f"<a href='javascript:history.back()'>← 返回</a>"
            f"<h2>{esc(target.stem)}</h2><div class='doc'>{body}</div>")


VIEWS = {"tasks": view_tasks, "advice": view_advice, "jobs": view_jobs, "intel": view_intel,
         "projects": view_projects, "world": view_world,
         "people": view_people, "profile": view_profile}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path == "/view":
            inner = view_file(q)
            if inner is None:
                self.send_error(403, "Forbidden (whitelist)")
                return
            html_doc = page("", inner)
        elif u.path == "/":
            tab = q.get("tab", ["tasks"])[0]
            fn = VIEWS.get(tab, view_tasks)
            html_doc = page(tab, fn(q))
        else:
            self.send_error(404)
            return
        data = html_doc.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    print(f"领班陈列馆：http://127.0.0.1:{PORT}  （只读，仅本机）")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()

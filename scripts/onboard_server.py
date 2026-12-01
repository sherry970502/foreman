#!/usr/bin/env python3
"""首装向导（批次1+2，2026-11-29 用户拍板五幕设计）：一次性本地网页。

第①幕 授权页：packs/接入目录.json 的占位卡勾选 → state/脚手架.json；
第②幕 情景访谈：足迹扫描（footprint_scan，只看去向不读内容）→ AI 带着扫描
结果出 3-5 问（不空问）→ 用户作答 → AI 综合成 memory/情景清单.md
（每类日常事一行：事 → 建议交 AI 与否 → 模型档 → 频率）。

架构决策（2026-11-28 批次拆解）：一次性本地网页 :3343，签完退休；
dashboard 只读铁律不破——写入动作全归本向导自己。只绑 127.0.0.1。
批次3（就位+探索+预算器）、批次4（签约页）在此骨架上续建。

用法：python3 scripts/onboard_server.py [端口]
测试：ONBOARD_OUT=/tmp/x 重定向全部产出；ONBOARD_STUB_AI=1 跳过真模型调用。
"""
import html
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from adapters import claude as claude_adapter  # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 3343
OUT = Path(os.environ.get("ONBOARD_OUT", "")) if os.environ.get("ONBOARD_OUT") else None
STUB = os.environ.get("ONBOARD_STUB_AI") == "1"
CATALOG_F = ROOT / "packs" / "接入目录.json"
SCAFFOLD_F = (OUT or ROOT / "state") / "脚手架.json"
STATE_DIR = (OUT or ROOT / "state") / "onboard"
QINGJING_F = (OUT or ROOT / "memory") / "情景清单.md"
ITV_F = STATE_DIR / "访谈.json"
EXP_F = STATE_DIR / "探索.json"
MEM_DIR = (OUT or ROOT) / "memory" if OUT else ROOT / "memory"


def _env():
    vals = {}
    f = ROOT / ".env"
    if f.exists():
        for ln in f.read_text().splitlines():
            if "=" in ln and not ln.strip().startswith("#"):
                k, v = ln.split("=", 1)
                vals[k.strip()] = v.strip()
    return vals


def catalog_sites():
    sites = json.loads(CATALOG_F.read_text())["sites"]
    if _env().get("FOREMAN_PROFILE") != "colleague":
        sites = [s for s in sites if s.get("可见") != "colleague"]
    return sites


def itv_load():
    if ITV_F.exists():
        try:
            return json.loads(ITV_F.read_text())
        except json.JSONDecodeError:
            pass
    return {"stage": "none"}


def itv_save(d):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    ITV_F.write_text(json.dumps(d, ensure_ascii=False, indent=1))


def exp_load():
    if EXP_F.exists():
        try:
            return json.loads(EXP_F.read_text())
        except json.JSONDecodeError:
            pass
    return {"stage": "none", "进度": []}


def exp_save(d):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    EXP_F.write_text(json.dumps(d, ensure_ascii=False, indent=1))


def scaffold_sites():
    if not SCAFFOLD_F.exists():
        return []
    return json.loads(SCAFFOLD_F.read_text()).get("sites", [])


def build_plan():
    """探索预算器（批次3 信任件）：从脚手架算出步骤清单与成本估计。
    内置情报件=确定性脚本零模型；维度表综合=真烧钱的部分，明码标出。"""
    steps = []
    for s in scaffold_sites():
        pk = s.get("接入包", "")
        if pk == "builtin:local_dir_intel":
            ps = (s.get("参数") or {}).get("路径列表") or [x for x in [(s.get("参数") or {}).get("路径", "")] if x]
            for p in ps:
                steps.append({"步骤": f"勘察本地目录 {p}（只列文件名，密钥味文件跳过）", "类型": "脚本", "site": s["id"], "路径": p})
        elif pk == "builtin:github_intel":
            steps.append({"步骤": "读取 GitHub 近况（只读 API，token 在你钥匙串）", "类型": "脚本", "site": s["id"]})
        elif pk == "builtin:feed_intel":
            n = len((s.get("参数") or {}).get("订阅源列表") or [])
            steps.append({"步骤": f"抓一轮订阅源新内容（{n} 个源，公开抓取零模型）", "类型": "脚本feed",
                          "订阅源列表": (s.get("参数") or {}).get("订阅源列表") or []})
        elif pk == "builtin:notion_intel":
            steps.append({"步骤": "读取 Notion 最近动过的页面（官方只读 API）", "类型": "脚本notion"})
        elif pk.startswith("pack:"):
            steps.append({"步骤": f"登记预制接入包 {pk[5:]}（现成能力，零成本）", "类型": "登记", "site": s["id"]})
        else:
            steps.append({"步骤": f"登记内置能力 {s['名称']}（即开即用，零成本）", "类型": "登记", "site": s["id"]})
    steps.append({"步骤": "综合维度表①：你的角色 + 偏好（模型调用）", "类型": "模型"})
    steps.append({"步骤": "综合维度表②：你的世界 + 人物关系（模型调用）", "类型": "模型"})
    n_model = sum(1 for x in steps if x["类型"] == "模型")
    n_script = sum(1 for x in steps if x["类型"] == "脚本")
    unit = float(_env().get("FOREMAN_EST_CALL_COST", "0.2"))
    return {"steps": steps, "模型调用": n_model, "预计分钟": round(n_model * 1.5 + n_script * 0.3 + 0.5),
            "预计元": round(n_model * unit, 2), "单价说明": f"按单次调用约¥{unit}估（.env FOREMAN_EST_CALL_COST 可校准），花的是你自己的 key"}


def _mem_write(name, content):
    """维度表落盘：目标已存在绝不覆盖——旁写「.首装草稿.md」由用户自己合并。"""
    MEM_DIR.mkdir(parents=True, exist_ok=True)
    target = MEM_DIR / name
    if target.exists():
        target = MEM_DIR / (target.stem + ".首装草稿.md")
    target.write_text(content.strip() + "\n")
    return str(target)


def worker_explore():
    """后台：按预算器的步骤清单逐步执行，进度随步落盘供 /explore 轮询。"""
    st = exp_load()
    st.update(stage="running", 开始=time.strftime("%F %T"), 产出=[])
    intel = {}
    try:
        for i, step in enumerate(st["计划"]["steps"]):
            st["进度"] = st.get("进度", [])
            st["进度"].append({"步骤": step["步骤"], "状态": "进行中"})
            exp_save(st)
            ok, note = True, ""
            if step["类型"] == "脚本" and "路径" in step:
                out_f = STATE_DIR / f"intel-目录-{i}.md"
                r = subprocess.run([sys.executable, str(ROOT / "scripts" / "local_dir_intel.py"),
                                    os.path.expanduser(step["路径"]), str(out_f)],
                                   capture_output=True, text=True, timeout=120)
                ok = r.returncode == 0 and out_f.exists()
                note = "" if ok else (r.stderr or r.stdout or "")[:120]
                if ok:
                    intel[f"目录 {step['路径']}"] = out_f.read_text()[:2000]
            elif step["类型"] == "脚本":
                out_f = STATE_DIR / "intel-github.md"
                r = subprocess.run([sys.executable, str(ROOT / "scripts" / "github_intel.py"), str(out_f)],
                                   capture_output=True, text=True, timeout=120)
                ok = r.returncode == 0 and out_f.exists()
                note = "" if ok else "钥匙串没有 GitHub token，先跳过（不影响后面）"
                if ok:
                    intel["GitHub 近况"] = out_f.read_text()[:2000]
            elif step["类型"] == "脚本feed":
                sdir = (OUT or ROOT) / "state"
                sdir.mkdir(parents=True, exist_ok=True)
                (sdir / "订阅源.json").write_text(json.dumps(step.get("订阅源列表") or [],
                                                             ensure_ascii=False, indent=1))
                out_f = STATE_DIR / "intel-feeds.md"
                r = subprocess.run([sys.executable, str(ROOT / "scripts" / "feed_intel.py"), str(out_f)],
                                   capture_output=True, text=True, timeout=180,
                                   env=dict(os.environ, FOREMAN_STATE_DIR=str(sdir)))
                ok = r.returncode == 0 and out_f.exists()
                note = "" if ok else (r.stderr or "")[:120]
                if ok:
                    intel["订阅源新内容"] = out_f.read_text()[:2000]
            elif step["类型"] == "脚本notion":
                out_f = STATE_DIR / "intel-notion.md"
                r = subprocess.run([sys.executable, str(ROOT / "scripts" / "notion_intel.py"), str(out_f)],
                                   capture_output=True, text=True, timeout=120,
                                   env=dict(os.environ, FOREMAN_STATE_DIR=str((OUT or ROOT) / "state")))
                ok = r.returncode == 0 and out_f.exists()
                note = "" if ok else "Notion 令牌缺失或失效，先跳过（在授权页重新粘贴）"
                if ok:
                    intel["Notion 最近页面"] = out_f.read_text()[:2000]
            elif step["类型"] == "模型":
                itv = itv_load()
                ctx = f"""【足迹摘要】{json.dumps(itv.get('scan', {}), ensure_ascii=False)[:2200]}
【情景清单】{QINGJING_F.read_text()[:2200] if QINGJING_F.exists() else '（无）'}
【勘察所得】{json.dumps({k: v[:900] for k, v in intel.items()}, ensure_ascii=False)[:2600]}
【已授权站点】{'、'.join(s['名称'] for s in scaffold_sites())}"""
                if "角色" in step["步骤"]:
                    md = _ai(f"""根据材料给刚装机的用户写两份**草稿**（他没自我介绍过，一切从环境推断）。
每个论断后带（依据：…）；拿不准就写"可能"；**绝不编造**没有线索的事。
只输出两段，用分隔行连接，别的都不要：
# 角色（AI 推断 · 待你纠正）
……他像是做什么的、工作重心、对接面（10 行内）
===分隔===
# 偏好（AI 推断 · 待你纠正）
……他大概喜欢怎么被协助：打扰节奏/交付口味/哪些事别碰（8 行内）
{ctx}""", timeout=420)
                    a, _, b = md.partition("===分隔===")
                    st["产出"].append(_mem_write("角色.md", a))
                    st["产出"].append(_mem_write("偏好.md", b or "# 偏好（AI 推断 · 待你纠正）\n（材料不足，待补）"))
                else:
                    md = _ai(f"""根据材料给刚装机的用户写两份**草稿**。每个论断带（依据：…），绝不编造。
只输出两段，用分隔行连接：
# 世界概览（AI 推断 · 待你纠正）
……他的工作世界由哪几块组成（系统/平台/项目，10 行内）
===分隔===
# 人物志（AI 推断 · 待你纠正）
……从材料里真实出现过的人/组织（## 谁管什么 列表体；没有线索就只写"（暂无线索）"）
{ctx}""", timeout=420)
                    a, _, b = md.partition("===分隔===")
                    (MEM_DIR / "世界").mkdir(parents=True, exist_ok=True)
                    w = MEM_DIR / "世界" / "概览.md"
                    if w.exists():
                        w = MEM_DIR / "世界" / "概览.首装草稿.md"
                    w.write_text(a.strip() + "\n")
                    st["产出"].append(str(w))
                    st["产出"].append(_mem_write("人物志.md", b or "# 人物志（AI 推断 · 待你纠正）\n（暂无线索）"))
            st["进度"][-1]["状态"] = "完成" if ok else f"跳过（{note}）"
            exp_save(st)
        st["stage"] = "done"
    except Exception as e:
        st["stage"] = "error"
        st["错误"] = f"{type(e).__name__}: {e}"
    exp_save(st)


def _ai(prompt, timeout=300):
    """调执行模型，剥 ```json 围栏。STUB 模式给固定答案（测 HTTP 流程不烧钱）。"""
    if STUB:
        if '"cards"' in prompt:
            return json.dumps({"cards": [
                {"kind": "值班卡", "名称": "GitHub情报", "人话": "我每天早上替你看一眼 GitHub 动态，只读不碰仓库。",
                 "卡体": "# GitHub情报\n- 类型: 情报\n- 入口: 脚本: scripts/github_intel.py\n- 触发: 每天 09:00\n- 动作: 读近24h仓库动态写入当日情报\n- 边界: 只读 API，绝不写操作"},
                {"kind": "规则卡", "名称": "测试规则", "人话": "占位规则卡，提交前会先问你。",
                 "卡体": "# 测试规则\n- 识别特征: STUB占位\n- 放权等级: 2\n- 处理规则: 占位\n- 处理路线: 采集→方案→停点\n- 验收标准: 占位"}]}, ensure_ascii=False)
        if "只输出 JSON" in prompt:
            return json.dumps({"questions": [
                {"q": "你每天固定要处理的事里，最花时间的是哪一类？", "why": "占位问题（STUB）"},
                {"q": "哪类事你绝不想让 AI 碰？", "why": "占位问题（STUB）"},
                {"q": "你一般什么时间段集中处理杂事？", "why": "占位问题（STUB）"}]}, ensure_ascii=False)
        if "===分隔===" in prompt:
            return "# 草稿A（AI 推断 · 待你纠正）\n占位（STUB）\n===分隔===\n# 草稿B（AI 推断 · 待你纠正）\n占位（STUB）"
        return "# 情景清单\n- 整理于: STUB\n\n| 日常事 | 交给 AI? | 模型档 | 频率 |\n|---|---|---|---|\n| 占位 | 建议交 | 执行档 | 每日 |\n"
    code, out = claude_adapter.run(prompt, timeout=timeout)
    if code != 0:
        raise RuntimeError(f"AI 调用失败({code}): {(out or '')[:200]}")
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", out)
    return (m.group(1) if m else out).strip()


def run_scan():
    """足迹扫描：只看去向不读内容（footprint_scan 铁律）。失败返回空摘要，访谈转通用问。"""
    try:
        p = subprocess.run([sys.executable, str(ROOT / "scripts" / "footprint_scan.py")],
                           capture_output=True, text=True, timeout=120)
        d = json.loads(p.stdout or "{}")
    except Exception:
        d = {}
    # footprint_scan 输出中文键：浏览器={profile:{域名:次数}}、书签=[{folder,domain}]、
    # 常用目录={目录:次数}、受限=[提示]、文件类型={后缀:次数}
    merged = {}
    for prof in (d.get("浏览器") or {}).values():
        for dom, n in prof.items():
            merged[dom] = merged.get(dom, 0) + n
    top = sorted(merged.items(), key=lambda kv: -kv[1])[:25]
    digest = {"常去域名(按访问量)": [f"{dom}×{n}" for dom, n in top],
              "书签": [f"{b.get('folder','')}:{b.get('domain','')}" for b in (d.get("书签") or [])[:15]],
              "常用目录": list((d.get("常用目录") or {}).keys())[:12],
              "常见文件类型": list((d.get("文件类型") or {}).keys())[:10],
              "受限": d.get("受限") or []}
    return digest


def worker_questions(selected):
    """后台：扫足迹 → AI 出 3-5 问。"""
    try:
        itv_save({"stage": "scanning", "开始": time.strftime("%F %T")})
        digest = run_scan()
        itv_save({"stage": "thinking", "scan": digest})
        raw = _ai(f"""你是「领班」——用户刚装机，你要通过一次 3-5 问的小访谈理解他每天的工作情景。
下面是他的足迹扫描摘要（只有去向、没有内容）和他勾选授权的站点。**带着线索问，不空问**：
每个问题都要能从扫描/勾选里看出你为什么问它；扫描为空就问最通用的工作情景问题。
问题要口语、一句话能答；绝不问隐私（收入/健康/关系）。

【足迹摘要】{json.dumps(digest, ensure_ascii=False)[:3000]}
【已授权站点】{"、".join(selected) or "（无）"}

只输出 JSON（无其他文字）：{{"questions": [{{"q": "问题", "why": "一句话：为什么问"}}]}}，3-5 条。""")
        qs = json.loads(raw)["questions"][:5]
        assert qs and all(q.get("q") for q in qs)
        itv_save({"stage": "questions_ready", "scan": digest, "questions": qs})
    except Exception as e:
        itv_save({"stage": "error", "错误": f"{type(e).__name__}: {e}"})


def worker_compose(answers):
    """后台：AI 把 扫描+问答 综合成情景清单，服务端确定性落盘（AI 不直接写文件）。"""
    st = itv_load()
    try:
        st["stage"] = "composing"
        st["答卷"] = answers
        itv_save(st)
        qa = "\n".join(f"问：{q['q']}\n答：{answers.get(f'a{i}', '（未答）')}"
                       for i, q in enumerate(st.get("questions", [])))
        md = _ai(f"""把下面材料综合成用户的「情景清单」——他每天的日常事盘点，给领班当派工底册。
格式（只输出 markdown，不要围栏不要多余解释）：
第一行 `# 情景清单`，第二行 `- 整理于: {time.strftime("%F %H:%M")}（首装访谈产出，可随时手改——你改的最优先）`，
然后一张表：`| 日常事 | 交给 AI? | 模型档 | 频率 |`。
「交给 AI?」三选一：建议交（AI 可代办）/ 协作（AI 起草你拍板）/ 自己来（AI 不碰）；
「模型档」：意图档（分类提醒级）/ 执行档（干活级）/ 战略档（判断级）。
事要具体到能认出来（"回复渠道合作邮件"而不是"处理邮件"）；5-12 行；没把握的事标（推断）。
表后加一节 `## 依据`：两三行说清单怎么来的（引用他的原话或足迹线索）。

【足迹摘要】{json.dumps(st.get("scan", {}), ensure_ascii=False)[:2500]}
【访谈问答】
{qa}""", timeout=420)
        assert md.lstrip().startswith("# 情景清单")
        QINGJING_F.parent.mkdir(parents=True, exist_ok=True)
        QINGJING_F.write_text(md.strip() + "\n")
        st["stage"] = "done"
        itv_save(st)
    except Exception as e:
        st.update(stage="error", 错误=f"{type(e).__name__}: {e}")
        itv_save(st)


SIGN_F_NAME = "签约.json"


def sign_load():
    f = STATE_DIR / SIGN_F_NAME
    if f.exists():
        try:
            return json.loads(f.read_text())
        except json.JSONDecodeError:
            pass
    return {"stage": "none"}


def sign_save(d):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    (STATE_DIR / SIGN_F_NAME).write_text(json.dumps(d, ensure_ascii=False, indent=1))


def _card_valid(kind, body):
    need = ("- 入口", "- 边界", "- 类型") if kind == "值班卡" else ("- 识别特征", "- 放权等级", "- 处理规则")
    return all(k in body for k in need)


def _card_write(kind, name, body):
    """签约落卡：值班卡→memory/值班/，规则卡→memory/单据类型/。同名已存在=跳过不覆盖。"""
    name = re.sub(r"[/\\.]+", "", name).strip() or "未命名卡"
    d = MEM_DIR / ("值班" if kind == "值班卡" else "单据类型")
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{name}.md"
    if f.exists():
        return None
    f.write_text(body.strip() + "\n")
    return str(f)


def worker_draft():
    """批次4：AI 从探索产出起草任务卡（值班卡/规则卡），格式按调度器真实语法约束。"""
    st = sign_load()
    try:
        st.update(stage="drafting")
        sign_save(st)
        exp = exp_load()
        dims = ""
        for p in exp.get("产出", []):
            try:
                dims += Path(p).read_text()[:1200] + "\n\n"
            except OSError:
                pass
        raw = _ai(f"""你是「领班」，刚探索完新用户的世界。现在起草 3-6 张任务卡向他提案——每张卡=一件你能替他持续干的事。
两种卡（格式必须一字不差地照模板，调度器按这个语法解析）：

【值班卡模板】（定时去一个地方看，适合情报/盯梢类）
# <卡名>
- 类型: 情报
- 入口: <五选一：「脚本: scripts/github_intel.py」「脚本: scripts/local_dir_intel.py <已授权目录>」「脚本: scripts/feed_intel.py」（订阅源/YouTube）「脚本: scripts/notion_intel.py」或「WebSearch（公开网络检索：看什么写清楚）」>
- 触发: 每天 09:00（随 run-once 例行）
- 动作: <具体干什么、产出写到哪、对他有什么用，两三句>
- 边界: <只读边界+绝不做的事，必须写>

【规则卡模板】（某类反复出现的事该怎么办）
# <卡名>
- 识别特征: <一眼认出这类事的字面特征>
- 放权等级: <1=只提醒 2=办到停点等拍板 3=直接办完>
- 处理规则: <步骤与判断口径>
- 处理路线: <如：采集→方案→停点等拍板>
- 验收标准: <怎么算办好了>

铁律：①只提案材料里有依据的事，绝不编造；②涉及对外提交/花钱/发消息的，放权等级最高 2 并在人话里说清停点；
③「人话」一句式：「我能帮你干X，到Y这步会先问你」（等级3可写「全程不用你管」）；④脚本入口只准用上面列的真实脚本。

【他的情景清单】{QINGJING_F.read_text()[:2000] if QINGJING_F.exists() else '（无）'}
【维度表草稿】{dims[:3500]}
【已授权站点】{'、'.join(s['名称'] for s in scaffold_sites())}

只输出 JSON：{{"cards": [{{"kind": "值班卡|规则卡", "名称": "...", "人话": "...", "卡体": "完整markdown"}}]}}""",
                  timeout=480)
        cards = json.loads(raw)["cards"][:6]
        cards = [c for c in cards if c.get("卡体") and _card_valid(c.get("kind", ""), c["卡体"])]
        assert cards, "起草结果为空或全部格式不合格"
        st.update(stage="cards_ready", cards=cards)
    except Exception as e:
        st.update(stage="error", 错误=f"{type(e).__name__}: {e}")
    sign_save(st)


def worker_sign(decisions):
    """逐卡落地：同意→写入；改一句→AI 按修正重写该卡再写入；不要→跳过。"""
    st = sign_load()
    st.update(stage="signing", 结果=[])
    sign_save(st)
    try:
        for i, c in enumerate(st.get("cards", [])):
            d = decisions.get(str(i), {})
            act = d.get("act", "skip")
            if act == "skip":
                st["结果"].append({"名称": c["名称"], "结局": "你说不要，没建"})
            elif act in ("ok", "fix"):
                body = c["卡体"]
                if act == "fix" and d.get("note"):
                    body = _ai(f"""按用户的修正意见重写这张卡。只输出重写后的完整卡体 markdown，
格式字段保持原语法（- 字段: 值），别的都不要。
【原卡】\n{c['卡体']}\n【用户修正】{d['note']}""", timeout=300)
                    if not _card_valid(c.get("kind", ""), body):
                        st["结果"].append({"名称": c["名称"], "结局": "修正后格式不合格，没写（原话已留档可重试）"})
                        sign_save(st)
                        continue
                path = _card_write(c.get("kind", "值班卡"), c["名称"], body)
                st["结果"].append({"名称": c["名称"],
                                   "结局": f"已生效 → {path}" if path else "已有同名卡，没动（去卡里手改）"})
            sign_save(st)
        st["stage"] = "done"
    except Exception as e:
        st.update(stage="error", 错误=f"{type(e).__name__}: {e}")
    sign_save(st)


# 设计语言（2026-12-02 用户打回 emoji 卡片风后重做）：对齐行业连接器页惯例——
# 列表行 + 字母标 + 右侧连接状态/开关，灰白细线零 emoji，状态即时反馈。
STYLE = """<style>
:root{--ink:#16181d;--muted:#6b7280;--line:#e6e7ea;--soft:#f7f7f8;--ok:#15803d}
*{box-sizing:border-box}
body{font:14px/1.65 -apple-system,"PingFang SC",system-ui,sans-serif;color:var(--ink);
 background:#fff;max-width:680px;margin:0 auto;padding:56px 20px 80px}
h1{font-size:21px;font-weight:650;margin:0 0 6px}
.lede{color:var(--muted);margin:0 0 26px;font-size:14px}
.list{border:1px solid var(--line);border-radius:10px;overflow:hidden;margin:18px 0}
.row{display:flex;align-items:center;gap:14px;padding:13px 16px;border-bottom:1px solid var(--line)}
.row:last-child{border-bottom:none}
.row.off{opacity:.45}
.mono{flex:none;width:34px;height:34px;border:1px solid var(--line);border-radius:8px;
 display:flex;align-items:center;justify-content:center;font-size:12.5px;font-weight:650;
 color:#3f4450;background:var(--soft)}
.ttl{font-weight:600;font-size:14px}
.sub{color:var(--muted);font-size:12.5px;line-height:1.5}
.grow{flex:1;min-width:0}
.right{flex:none;display:flex;align-items:center;gap:10px}
.soon{font-size:11.5px;color:var(--muted);border:1px solid var(--line);border-radius:999px;padding:2px 9px;white-space:nowrap}
.dot{display:inline-block;width:7px;height:7px;border-radius:50%;background:var(--ok);margin-right:5px}
.state{font-size:12.5px;color:var(--ok);white-space:nowrap}
.chip{display:inline-flex;align-items:center;gap:6px;border:1px solid var(--line);border-radius:6px;
 padding:2px 8px;font-size:12px;color:#3f4450;background:var(--soft);margin:4px 6px 0 0}
.chip a{color:var(--muted);text-decoration:none}
button{font:inherit;cursor:pointer}
.primary{background:#16181d;color:#fff;border:none;border-radius:8px;padding:10px 22px;font-size:14px}
.primary:hover{background:#000}
.ghost{display:inline-block;background:#fff;border:1px solid var(--line);border-radius:7px;padding:5px 12px;
 font-size:12.5px;color:#3f4450;white-space:nowrap;text-decoration:none}
.ghost:hover{border-color:#c9ccd3}
.sw{appearance:none;-webkit-appearance:none;width:36px;height:21px;border-radius:999px;background:#d7dae0;
 position:relative;outline:none;cursor:pointer;transition:background .15s;flex:none;margin:0}
.sw:checked{background:#16181d}
.sw::after{content:"";position:absolute;width:17px;height:17px;border-radius:50%;background:#fff;top:2px;left:2px;
 transition:left .15s;box-shadow:0 1px 2px rgba(0,0,0,.2)}
.sw:checked::after{left:17px}
.note{color:var(--muted);font-size:12.5px}
.muted{color:var(--muted);font-size:12.5px}
input[type=text],textarea{font:inherit;border:1px solid var(--line);border-radius:7px;padding:8px 10px;width:100%}
textarea{min-height:56px}
pre{background:var(--soft);border:1px solid var(--line);border-radius:8px;padding:14px;overflow-x:auto;
 font-size:12.5px;line-height:1.7;white-space:pre-wrap}
.steps{list-style:none;padding:0;margin:14px 0;border:1px solid var(--line);border-radius:10px}
.steps li{display:flex;gap:12px;align-items:baseline;padding:10px 14px;border-bottom:1px solid var(--line);font-size:13.5px}
.steps li:last-child{border:none}
.st{flex:none;width:44px;font-size:12px}
.st.done{color:var(--ok)} .st.run{color:#b45309} .st.warn{color:#b91c1c}
</style>"""


DRAFT_F_NAME = "草稿.json"


def draft_load():
    d = {"folders": [], "github": {}, "feeds": [], "notion": {}}
    f = STATE_DIR / DRAFT_F_NAME
    if f.exists():
        try:
            d.update(json.loads(f.read_text()))
        except json.JSONDecodeError:
            pass
    for k, v in (("folders", []), ("github", {}), ("feeds", []), ("notion", {})):
        d.setdefault(k, v)
    return d


def draft_save(d):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    (STATE_DIR / DRAFT_F_NAME).write_text(json.dumps(d, ensure_ascii=False, indent=1))


def github_check():
    """本机凭据直连检测：git 钥匙串 token → GET /user 拿登录名。
    和行业 OAuth 的区别就在这：凭据只在你钥匙串，不经过任何中间服务器。"""
    try:
        out = subprocess.run(["git", "credential-osxkeychain", "get"],
                             input="protocol=https\nhost=github.com\n",
                             capture_output=True, text=True, timeout=10).stdout
        tok = next((ln.split("=", 1)[1] for ln in out.splitlines()
                    if ln.startswith("password=")), "")
        if not tok:
            return {"ok": False, "why": "本机 git 没存 GitHub 凭据——跑一次 gh auth login（或任意 git push）后点重新检测"}
        import urllib.request
        req = urllib.request.Request("https://api.github.com/user",
                                     headers={"Authorization": f"token {tok}",
                                              "User-Agent": "foreman-onboard"})
        with urllib.request.urlopen(req, timeout=12) as r:
            login = json.loads(r.read().decode()).get("login", "")
        return {"ok": True, "login": login}
    except Exception as e:
        return {"ok": False, "why": f"连不上 GitHub（{type(e).__name__}）——多半是网络/代理，开好后重新检测"}


def resolve_feed(url):
    """任何 YouTube 频道/视频/@handle 链接 → 官方 Atom 源；其余当 RSS 直收。
    返回 (feed_url, label, err)。会实际抓一次验证能解析。"""
    import urllib.request
    url = url.strip()
    feed, label = url, url
    try:
        if "youtube.com" in url or "youtu.be" in url:
            if "/feeds/videos.xml" not in url:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                page = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "ignore")
                m = re.search(r'"channelId":"(UC[\w-]{18,})"', page)
                if not m:
                    return None, None, "没在这个页面里找到频道 ID——贴频道主页或任意视频链接试试"
                feed = f"https://www.youtube.com/feeds/videos.xml?channel_id={m.group(1)}"
                t = re.search(r"<title>([^<]{1,80})</title>", page)
                label = (t.group(1).replace(" - YouTube", "").strip() if t else m.group(1))
        req = urllib.request.Request(feed, headers={"User-Agent": "Mozilla/5.0"})
        data = urllib.request.urlopen(req, timeout=20).read()
        import xml.etree.ElementTree as ET
        root = ET.fromstring(data)
        t = root.findtext(".//{http://www.w3.org/2005/Atom}title") or root.findtext(".//channel/title")
        if t and label == url:
            label = t.strip()[:60]
        return feed, label, None
    except Exception as e:
        return None, None, f"抓不到这个源（{type(e).__name__}）——检查链接或网络"


def small_page(title, body):
    return f"""<!doctype html><meta charset="utf-8"><title>领班</title>{STYLE}
<h1>{title}</h1>{body}<p><a class="ghost" href="/">← 返回</a></p>"""


def page_connect_youtube(msg=""):
    d = draft_load()
    chips = "".join(f"<span class='chip'>{html.escape(f.get('label', f['url']))}<a href='/unfeed?i={i}'>✕</a></span>"
                    for i, f in enumerate(d["feeds"]))
    note = f"<p class='note' style='color:#b91c1c'>{html.escape(msg)}</p>" if msg else ""
    return small_page("添加频道或 RSS 源", f"""
<p class="lede">贴 YouTube 频道/视频链接（自动转成官方订阅源），或任意 RSS/Atom 链接。公开抓取，不登录账号。</p>
<form method="post" action="/connect/youtube" style="display:flex;gap:8px">
<input type="text" name="url" placeholder="https://www.youtube.com/@xxx 或 RSS 链接" autofocus>
<button class="primary" style="flex:none">添加</button></form>{note}
<div style="margin-top:12px">{chips or "<span class='note'>还没加源</span>"}</div>""")


def page_connect_notion(msg=""):
    d = draft_load()
    st = d.get("notion") or {}
    if st.get("ok"):
        body = f"<p class='state'><span class='dot'></span>已连上工作区「{html.escape(st.get('workspace', ''))}」（机器人 {html.escape(st.get('bot', ''))}）</p>"
    else:
        note = f"<p class='note' style='color:#b91c1c'>{html.escape(msg)}</p>" if msg else ""
        body = f"""<p class="lede">三步：① 打开 notion.so/my-integrations 新建「内部集成」，权限只勾读取；
② 复制令牌（ntn_ 开头）贴到下面；③ 回 Notion，在想让我看的页面右上 ⋯ → 连接 → 选这个集成。
令牌只存这台电脑（state/notion_token.txt，仅本用户可读）。</p>
<form method="post" action="/connect/notion" style="display:flex;gap:8px">
<input type="text" name="token" placeholder="ntn_… 或 secret_…" autofocus>
<button class="primary" style="flex:none">验证并保存</button></form>{note}"""
    return small_page("连接 Notion", body)


def page_connect_folder(msg=""):
    d = draft_load()
    chips = "".join(f"<span class='chip'>{html.escape(p)}<a href='/unpick?i={i}'>✕</a></span>"
                    for i, p in enumerate(d["folders"]))
    note = f"<p class='note' style='color:#b91c1c'>{html.escape(msg)}</p>" if msg else ""
    return small_page("添加文件夹", f"""
<p class="lede">输入允许勘察的目录路径（本系统没有原生选择器时的后备入口）。</p>
<form method="post" action="/connect/folder" style="display:flex;gap:8px">
<input type="text" name="p" placeholder="~/Documents/work" autofocus>
<button class="primary" style="flex:none">添加</button></form>{note}
<div style="margin-top:12px">{chips or "<span class='note'>还没加目录</span>"}</div>""")


def page_scaffold():
    d = draft_load()
    rows = []
    for s in catalog_sites():
        off = s.get("状态") != "可用"
        sub = html.escape(s["安全说明"])
        right = ""
        extra = ""
        if off:
            right = "<span class='soon'>即将开放</span>"
        else:
            right = f"<input class='sw' type='checkbox' name='site' value='{s['id']}'>"
            if s["id"] == "github":
                gh = d.get("github") or {}
                if gh.get("ok"):
                    right = (f"<span class='state'><span class='dot'></span>已连上 @{html.escape(gh.get('login', ''))}</span> "
                             + right)
                else:
                    right = "<a class='ghost' href='/connect/github'>检测本机凭据</a> " + right
                    if gh.get("why"):
                        extra = f"<div class='note'>{html.escape(gh['why'])}</div>"
                sub += "（用本机 git 凭据直连，不经过任何中间服务器）"
            if s["id"] == "local-folder":
                chips = "".join(f"<span class='chip'>{html.escape(p)}<a href='/unpick?i={i}'>✕</a></span>"
                                for i, p in enumerate(d.get("folders", [])))
                extra = f"<div>{chips}</div>" if chips else ""
                right = "<a class='ghost' href='/pick/folder'>选择文件夹…</a> " + right
            if s["id"] == "youtube":
                chips = "".join(f"<span class='chip'>{html.escape(f.get('label', ''))}<a href='/unfeed?i={i}'>✕</a></span>"
                                for i, f in enumerate(d.get("feeds", [])))
                extra = f"<div>{chips}</div>" if chips else ""
                right = "<a class='ghost' href='/connect/youtube'>添加频道…</a> " + right
            if s["id"] == "notion":
                nt = d.get("notion") or {}
                if nt.get("ok"):
                    right = (f"<span class='state'><span class='dot'></span>已连上「{html.escape(nt.get('workspace', ''))}」</span> "
                             + right)
                else:
                    right = "<a class='ghost' href='/connect/notion'>粘贴令牌…</a> " + right
        rows.append(f"""<div class="row{' off' if off else ''}">
<span class="mono">{html.escape(s.get('缩写', s['名称'][0]))}</span>
<span class="grow"><div class="ttl">{html.escape(s['名称'])}</div>
<div class="sub">{sub}</div>{extra}</span>
<span class="right">{right}</span></div>""")
    return f"""<!doctype html><meta charset="utf-8"><title>领班</title>{STYLE}
<h1>接入你的工作面</h1>
<p class="lede">打开右侧开关，授权我看这些地方。数据都留在这台电脑；要登录的你自己来，我不碰密码；
没有你的点头，我不向任何系统提交任何东西。</p>
<form method="post" action="/scaffold"><div class="list">{''.join(rows)}</div>
<p><button class="primary">继续</button> &nbsp;<span class="note">之后随时能加减</span></p></form>"""


def page_situation():
    st = itv_load()
    if st["stage"] in ("scanning", "thinking"):
        return f"""<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="3">
<title>领班 · 首次见面</title>{STYLE}<h1>我先看一眼……</h1>
<p>{'正在扫你的足迹（只看去向，不读任何内容）' if st['stage'] == 'scanning' else '看完了，正在想问你哪几件事'}……
这页会自己刷新。</p>"""
    if st["stage"] == "questions_ready":
        qs = "".join(f"""<p><b>{i + 1}. {html.escape(q['q'])}</b><br>
<span class="muted">（{html.escape(q.get('why', ''))}）</span><br>
<textarea name="a{i}" placeholder="随便说，口语就行"></textarea></p>"""
                     for i, q in enumerate(st["questions"]))
        return f"""<!doctype html><meta charset="utf-8"><title>领班 · 首次见面</title>{STYLE}
<h1>问你几件小事</h1><p class="muted">我扫了你的足迹才问的——不是问卷模板。</p>
<form method="post" action="/situation">{qs}<p><button>说完了 →</button></p></form>"""
    if st["stage"] == "composing":
        return f"""<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="4">
<title>领班 · 首次见面</title>{STYLE}<h1>在整理了……</h1><p>把你说的和我看到的合成一份情景清单。这页会自己刷新。</p>"""
    if st["stage"] == "done":
        md = QINGJING_F.read_text() if QINGJING_F.exists() else "（清单缺失）"
        return f"""<!doctype html><meta charset="utf-8"><title>领班 · 首次见面</title>{STYLE}
<h1>这是我理解的你的日常</h1><pre>{html.escape(md)}</pre>
<p>清单存在 <code>{html.escape(str(QINGJING_F))}</code>，你随时手改——你改的最优先。</p>
<p><a href="/ready"><button>下一步：让我去看看你的世界 →</button></a></p>"""
    if st["stage"] == "error":
        return f"""<!doctype html><meta charset="utf-8"><title>领班 · 首次见面</title>{STYLE}
<h1>卡住了</h1><pre>{html.escape(st.get('错误', ''))}</pre>
<p><a href="/situation?retry=1">重试这一步</a>（会重新扫描出题）</p>"""
    return """<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url=/">"""


def page_ready():
    cat = {s["id"]: s for s in catalog_sites()}
    logins, direct = [], []
    for s in scaffold_sites():
        c = cat.get(s["id"], {})
        if c.get("需登录"):
            logins.append(f"""<div class="row">
<span class="mono">{html.escape(c.get('缩写', s['名称'][0]))}</span>
<span class="grow"><div class="ttl">{html.escape(s['名称'])}</div>
<div class="sub">{html.escape(c.get('安全说明', ''))}</div></span>
<span class="right"><a class="ghost" href="/open?site={s['id']}">打开登录页</a>
<label class="note"><input type="checkbox" name="ok-{s['id']}"> 已登录</label></span></div>""")
        else:
            direct.append(html.escape(s["名称"]))
    body = (f"<p class='lede'>这几个地方要你自己登录（扫码或账号都行，我不看也不碰）。</p>"
            f"<form method='post' action='/ready'><div class='list'>{''.join(logins)}</div>"
            if logins else
            "<form method='post' action='/ready'><p class='lede'>你开的都是免登录能力，直接就绪。</p>")
    return f"""<!doctype html><meta charset="utf-8"><title>领班</title>{STYLE}
<h1>把门都打开</h1>{body}
<p class="note">免登录直接就绪：{('、'.join(direct)) or '（无）'}</p>
<p><button class="primary">就位了，看预算</button></p></form>"""


def page_budget():
    st = exp_load()
    if st.get("stage") not in ("budget", "running", "done", "error"):
        st = {"stage": "budget", "计划": build_plan(), "进度": []}
        exp_save(st)
    if st["stage"] != "budget":
        return """<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url=/explore">"""
    p = st["计划"]
    rows = "".join(f"<li>{html.escape(x['步骤'])}</li>" for x in p["steps"])
    return f"""<!doctype html><meta charset="utf-8"><title>领班 · 首次见面</title>{STYLE}
<h1>探索前，先报价</h1>
<p>接下来我要自己跑一轮，把你的世界看一遍。要做的事和代价全摆在这，你点头我才烧：</p>
<ol>{rows}</ol>
<p><b>预计：{p['模型调用']} 次大模型调用 · 约 {p['预计分钟']} 分钟 · 约 ¥{p['预计元']}</b><br>
<span class="muted">{html.escape(p['单价说明'])}；全程只读，产出全部写在这台电脑上。</span></p>
<form method="post" action="/budget"><button>可以，开跑 →</button></form>"""


def page_explore():
    st = exp_load()
    if st["stage"] == "running":
        def mark(x):
            if x["状态"] == "完成":
                return "<span class='st done'>完成</span>"
            if x["状态"] == "进行中":
                return "<span class='st run'>进行中</span>"
            return f"<span class='st warn'>{html.escape(x['状态'][:6])}</span>"
        items = "".join(f"<li>{mark(x)}<span>{html.escape(x['步骤'])}</span></li>" for x in st.get("进度", []))
        return f"""<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="4">
<title>领班</title>{STYLE}<h1>我在你的世界里走一圈</h1><ul class="steps">{items}</ul>
<p class="note">这页会自己刷新；你可以先去倒杯水。</p>"""
    if st["stage"] == "done":
        outs = "".join(f"<li><code>{html.escape(o)}</code></li>" for o in st.get("产出", []))
        return f"""<!doctype html><meta charset="utf-8"><title>领班 · 首次见面</title>{STYLE}
<h1>看完了。这是 AI 眼里的你</h1>
<p>四张维度表草稿已写好（都标着「AI 推断 · 待你纠正」，已有同名文件的旁写成 .首装草稿.md，绝不覆盖）：</p>
<ul>{outs}</ul>
<p><a href="/draft"><button>最后一步：看我能帮你干什么 →</button></a></p>"""
    if st["stage"] == "error":
        return f"""<!doctype html><meta charset="utf-8"><title>领班 · 首次见面</title>{STYLE}
<h1>探索中途卡住了</h1><pre>{html.escape(st.get('错误', ''))}</pre>
<p>已完成的步骤不用重跑。<a href="/explore?retry=1">从头再试</a></p>"""
    return """<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url=/budget">"""


def page_draft():
    st = sign_load()
    if st["stage"] == "none":
        sign_save({"stage": "drafting"})
        threading.Thread(target=worker_draft, daemon=True).start()
    if sign_load()["stage"] in ("none", "drafting"):
        return f"""<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="4">
<title>领班 · 首次见面</title>{STYLE}<h1>在起草提案……</h1>
<p>我把看到的一切变成几张任务卡——每张=一件我能替你持续干的事。这页会自己刷新。</p>"""
    if sign_load()["stage"] == "error":
        return f"""<!doctype html><meta charset="utf-8"><title>领班 · 首次见面</title>{STYLE}
<h1>起草卡住了</h1><pre>{html.escape(sign_load().get('错误', ''))}</pre>
<p><a href="/draft?retry=1">重新起草</a></p>"""
    return """<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url=/sign">"""


def page_sign():
    st = sign_load()
    if st["stage"] == "signing":
        return f"""<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="3">
<title>领班 · 首次见面</title>{STYLE}<h1>在落卡……</h1><p>按你的决定逐张生效。这页会自己刷新。</p>"""
    if st["stage"] == "done":
        rows = "".join(f"<li><b>{html.escape(r['名称'])}</b>：{html.escape(r['结局'])}</li>" for r in st.get("结果", []))
        return f"""<!doctype html><meta charset="utf-8"><title>领班</title>{STYLE}
<h1>签完了，开工</h1><ul>{rows}</ul>
<p>生效的卡下一轮值班就开始转（每天 09:00 例行，手动试跑：<code>python3 scheduler.py inventory</code>）。
以后想教新规则，在 Telegram 说 /teach 就行。<a href="/quit">关掉向导</a>，去跟我说第一句话吧。</p>"""
    if st["stage"] != "cards_ready":
        return """<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url=/draft">"""
    blocks = []
    for i, c in enumerate(st["cards"]):
        kind = c.get("kind", "")
        blocks.append(f"""<div class="row" style="align-items:flex-start">
<span class="mono">{'值' if kind == '值班卡' else '规'}</span>
<span class="grow"><div class="ttl">{html.escape(c['名称'])} <span class="soon">{html.escape(kind)}</span></div>
<div style="margin:4px 0 8px;font-size:13.5px">{html.escape(c.get('人话', ''))}</div>
<details><summary class="note" style="cursor:pointer">看完整卡</summary><pre>{html.escape(c['卡体'])}</pre></details>
<div style="margin-top:8px;display:flex;gap:16px;align-items:center;flex-wrap:wrap;font-size:13px">
<label><input type="radio" name="act{i}" value="ok" checked> 同意</label>
<label><input type="radio" name="act{i}" value="fix"> 改一句</label>
<label><input type="radio" name="act{i}" value="skip"> 不要</label></div>
<input type="text" name="note{i}" placeholder="选了「改一句」就在这说怎么改" style="margin-top:6px">
</span></div>""")
    return f"""<!doctype html><meta charset="utf-8"><title>领班</title>{STYLE}
<h1>我能帮你干这些</h1>
<p class="lede">每张卡都写明了到哪一步会停下问你。同意的立刻生效；以后随时可改可撤。</p>
<form method="post" action="/sign"><div class="list">{''.join(blocks)}</div>
<p><button class="primary">就按这个来</button></p></form>"""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, body, code=200):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _redirect(self, loc):
        self.send_response(303)
        self.send_header("Location", loc)
        self.end_headers()

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        if path == "/":
            self._send(page_scaffold())
        elif path == "/situation":
            if q.get("retry") and itv_load()["stage"] == "error":
                sel = [s["名称"] for s in json.loads(SCAFFOLD_F.read_text())["sites"]] if SCAFFOLD_F.exists() else []
                threading.Thread(target=worker_questions, args=(sel,), daemon=True).start()
                itv_save({"stage": "scanning"})
            self._send(page_situation())
        elif path == "/connect/github":
            d = draft_load()
            d["github"] = github_check()
            draft_save(d)
            self._redirect("/")
        elif path == "/connect/youtube":
            self._send(page_connect_youtube())
        elif path == "/connect/notion":
            self._send(page_connect_notion())
        elif path == "/connect/folder":
            self._send(page_connect_folder())
        elif path == "/unfeed":
            d = draft_load()
            i = int((q.get("i") or ["-1"])[0])
            if 0 <= i < len(d["feeds"]):
                d["feeds"].pop(i)
                draft_save(d)
            self._redirect("/connect/youtube")
        elif path == "/pick/folder":
            if sys.platform != "darwin":
                self._redirect("/connect/folder")
                return
            # 系统原生选择器（本地服务的特权：osascript 弹真对话框，不要用户手敲路径）
            try:
                r = subprocess.run(["osascript", "-e",
                                    'tell application "System Events" to activate',
                                    "-e", 'POSIX path of (choose folder with prompt "选择允许领班勘察的文件夹")'],
                                   capture_output=True, text=True, timeout=120)
                p = r.stdout.strip().rstrip("/")
                if r.returncode == 0 and p:
                    d = draft_load()
                    if p not in d["folders"]:
                        d["folders"].append(p)
                    draft_save(d)
            except subprocess.TimeoutExpired:
                pass
            self._redirect("/")
        elif path == "/unpick":
            d = draft_load()
            i = int((q.get("i") or ["-1"])[0])
            if 0 <= i < len(d.get("folders", [])):
                d["folders"].pop(i)
                draft_save(d)
            self._redirect("/")
        elif path == "/ready":
            self._send(page_ready())
        elif path == "/open":
            sid = (q.get("site") or [""])[0]
            cat = {s["id"]: s for s in catalog_sites()}
            url = cat.get(sid, {}).get("登录页", "")
            if url:
                if sys.platform == "darwin":
                    subprocess.Popen(["open", "-a", "ego lite", url],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                else:  # Linux/WSL：无 ego，交给系统默认浏览器
                    opener = "wslview" if shutil.which("wslview") else "xdg-open"
                    subprocess.Popen([opener, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self._redirect("/ready")
        elif path == "/budget":
            self._send(page_budget())
        elif path == "/explore":
            if q.get("retry") and exp_load().get("stage") == "error":
                st = exp_load()
                st.update(stage="running", 进度=[], 产出=[], 错误="")
                exp_save(st)
                threading.Thread(target=worker_explore, daemon=True).start()
            self._send(page_explore())
        elif path == "/draft":
            if q.get("retry") and sign_load().get("stage") == "error":
                sign_save({"stage": "drafting"})
                threading.Thread(target=worker_draft, daemon=True).start()
            self._send(page_draft())
        elif path == "/sign":
            self._send(page_sign())
        elif path == "/quit":
            self._send(f"<!doctype html><meta charset='utf-8'>{STYLE}<h1>向导已退休 👋</h1><p>随时想重跑：python3 scripts/onboard_server.py</p>")
            threading.Thread(target=self.server.shutdown, daemon=True).start()
        else:
            self._send("<h1>404</h1>", 404)

    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path
        ln = int(self.headers.get("Content-Length") or 0)
        form = urllib.parse.parse_qs(self.rfile.read(ln).decode())
        if path == "/connect/youtube":
            url = (form.get("url") or [""])[0]
            feed, label, err = resolve_feed(url) if url.strip() else (None, None, "先贴个链接")
            if err:
                self._send(page_connect_youtube(err))
                return
            d = draft_load()
            if all(f["url"] != feed for f in d["feeds"]):
                d["feeds"].append({"url": feed, "label": label})
                draft_save(d)
            self._send(page_connect_youtube())
            return
        if path == "/connect/notion":
            tok = (form.get("token") or [""])[0].strip()
            env = dict(os.environ, NOTION_TOKEN=tok)
            r = subprocess.run([sys.executable, str(ROOT / "scripts" / "notion_intel.py"), "--verify"],
                               capture_output=True, text=True, timeout=40, env=env)
            d = draft_load()
            if r.returncode == 0 and '"ok": true' in r.stdout:
                info = json.loads(r.stdout)
                tf = (OUT or ROOT) / "state" / "notion_token.txt"
                tf.parent.mkdir(parents=True, exist_ok=True)
                tf.write_text(tok)
                tf.chmod(0o600)
                d["notion"] = {"ok": True, "workspace": info.get("workspace", ""), "bot": info.get("bot", "")}
                draft_save(d)
                self._send(page_connect_notion())
            else:
                self._send(page_connect_notion("令牌没验通（Notion 拒了或网络不通）——确认是集成令牌、权限含读取"))
            return
        if path == "/connect/folder":
            p = (form.get("p") or [""])[0].strip()
            if p:
                d = draft_load()
                if p not in d["folders"]:
                    d["folders"].append(p.rstrip("/"))
                    draft_save(d)
            self._send(page_connect_folder())
            return
        if path == "/scaffold":
            chosen = form.get("site", [])
            by_id = {s["id"]: s for s in catalog_sites()}
            sites = []
            d = draft_load()
            for sid in chosen:
                s = by_id.get(sid)
                if not s or s.get("状态") != "可用":
                    continue
                entry = {"id": sid, "名称": s["名称"], "接入包": s["接入包"]}
                if sid == "local-folder" and d.get("folders"):
                    entry["参数"] = {"路径列表": d["folders"]}
                if sid == "youtube" and d.get("feeds"):
                    entry["参数"] = {"订阅源列表": d["feeds"]}
                sites.append(entry)
            SCAFFOLD_F.parent.mkdir(parents=True, exist_ok=True)
            SCAFFOLD_F.write_text(json.dumps(
                {"确认于": time.strftime("%F %T"), "sites": sites}, ensure_ascii=False, indent=1))
            itv_save({"stage": "scanning"})
            threading.Thread(target=worker_questions,
                             args=([s["名称"] for s in sites],), daemon=True).start()
            self._redirect("/situation")
        elif path == "/situation":
            answers = {k: v[0].strip() for k, v in form.items() if k.startswith("a")}
            threading.Thread(target=worker_compose, args=(answers,), daemon=True).start()
            self._redirect("/situation")
        elif path == "/ready":
            st = exp_load()
            st["就位"] = {k[3:]: True for k in form if k.startswith("ok-")}
            st["stage"] = "budget"
            st["计划"] = build_plan()
            exp_save(st)
            self._redirect("/budget")
        elif path == "/budget":
            st = exp_load()
            if st.get("stage") == "budget":
                st["stage"] = "running"
                exp_save(st)
                threading.Thread(target=worker_explore, daemon=True).start()
            self._redirect("/explore")
        elif path == "/sign":
            st = sign_load()
            if st.get("stage") == "cards_ready":
                decisions = {}
                for i in range(len(st.get("cards", []))):
                    decisions[str(i)] = {"act": (form.get(f"act{i}") or ["skip"])[0],
                                         "note": (form.get(f"note{i}") or [""])[0].strip()}
                threading.Thread(target=worker_sign, args=(decisions,), daemon=True).start()
            self._redirect("/sign")
        else:
            self._send("<h1>404</h1>", 404)


if __name__ == "__main__":
    print(f"首装向导 http://127.0.0.1:{PORT}（签完约这个进程就退休）")
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()

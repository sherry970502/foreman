"""卡包（workspace pack）：工作区定义的校验 / 导出 / 导入。

市场化的分发单位：一个卡包 = 类型卡 + 工作流卡 + skill清单 + 偏好 + 卡里引用的 skills。
别人导入你的卡包，改两行（事务池地址、自己的账号）就能驱动自己桌面上的 AI。

铁律：卡包绝不包含个人数据——.env、state/、tasks/、foreman.db、项目档案、纠正记录
一律不进包。导出前校验、导入前校验，坏卡不能让调度器死掉。

用法（经 scheduler.py 转发）：
  python3 scheduler.py check-cards            校验当前工作区所有卡
  python3 scheduler.py pack-export <名称>     导出到 packs/<名称>/
  python3 scheduler.py pack-import <路径>     导入一个卡包目录
"""
import json
import re
import shutil
from datetime import datetime
from pathlib import Path

import ceiling

# 类型卡字段规则：识别特征空了分类器永远匹配不上，是死卡；
# 处理路线决定流水线怎么走，值错了整张卡作废；
# 会推进到交付的路线必须有验收标准和交付位置，否则互验和交付两步无依据。
# 卡包格式版本：卡的字段/语义变了就 +1，import 遇到更新的包会明说"升级后再导"而不是静默坏掉
FORMAT_VERSION = 1

ROUTES = ("方案", "采集", "直接交付", "延期", "跳过")
FIELD_RE = re.compile(r"^- (\S+?)[:：]\s*(.+)$", re.M)
NODE_RE = re.compile(r"^\s*\d+[.、]\s*\S+\s*[|｜]", re.M)


def parse_fields(text):
    return {m.group(1): m.group(2).strip() for m in FIELD_RE.finditer(text)}


def validate_type_card(text, name):
    f = parse_fields(text)
    problems = []
    if not f.get("识别特征"):
        problems.append("缺识别特征：分类器永远匹配不上，死卡")
    route = f.get("处理路线", "")
    if not route:
        problems.append("缺处理路线")
    elif not any(r in route for r in ROUTES):
        problems.append(f"处理路线「{route}」不含任何已知路线（{'/'.join(ROUTES)}）")
    if not f.get("放权等级"):
        problems.append("缺放权等级")
    needs_accept = route and not any(r in route for r in ("跳过", "延期"))
    if needs_accept and not f.get("验收标准"):
        problems.append("会走到交付但没有验收标准，互验无依据")
    if needs_accept and not f.get("交付位置"):
        problems.append("会走到交付但没有交付位置")
    problems += [f"疑似越线指令（天花板）：{h}" for h in ceiling.screen(text)]
    return [f"[类型卡 {name}] {p}" for p in problems]


def validate_workflow_card(text, name):
    f = parse_fields(text)
    problems = []
    if not f.get("识别特征"):
        problems.append("缺识别特征：/do 匹配不上，只能靠语义兜底")
    # 脚本能力卡（入口指向 scripts/ 的，如 BD侦察）直达脚本、不走节点引擎，无需「## 节点」段
    script_cap = (f.get("入口") or "").strip().startswith("scripts/")
    if script_cap:
        pass  # 脚本能力卡直达脚本、不走节点引擎，无需节点段
    elif "## 节点" not in text:
        problems.append("缺「## 节点」段，节点引擎跑不了")
    elif not NODE_RE.search(text.split("## 节点", 1)[1]):
        problems.append("「## 节点」段里没有一行能解析的节点（格式：1. 名称 | 执行=xx | 停点=xx）")
    problems += [f"疑似越线指令（天花板）：{h}" for h in ceiling.screen(text)]
    return [f"[工作流卡 {name}] {p}" for p in problems]


def validate_duty_card(text, name):
    f = parse_fields(text)
    problems = []
    if not f.get("入口"):
        problems.append("缺入口：不知道该去哪上班")
    if not f.get("边界"):
        problems.append("缺边界：值班是定时无人值守的，必须写明只读/不碰什么")
    problems += [f"疑似越线指令（天花板）：{h}" for h in ceiling.screen(text)]
    return [f"[值班卡 {name}] {p}" for p in problems]


# 三类卡：值班卡=定时去哪收义务；类型卡=收回来的某类事怎么办；工作流卡=临时交办的事怎么办
CARD_KINDS = (("值班", validate_duty_card),
              ("单据类型", validate_type_card),
              ("工作流", validate_workflow_card))


def check_cards(root):
    """校验工作区所有卡，返回问题列表（空 = 全部健康）。"""
    problems = []
    for d, validator in CARD_KINDS:
        p = root / "memory" / d
        if p.is_dir():
            for f in sorted(p.glob("*.md")):
                problems += validator(f.read_text(), f.stem)
    return problems


def referenced_skills(root):
    """收集卡片 skill 字段引用、且本工作区确实存在的 skill 目录。"""
    names = set()
    for d in ("单据类型", "工作流"):
        p = root / "memory" / d
        if not p.is_dir():
            continue
        for f in p.glob("*.md"):
            s = parse_fields(f.read_text()).get("skill", "")
            for part in re.split(r"[、,，+\s]+", s):
                if part and part != "无":
                    names.add(part)
    skills_dir = root / ".claude" / "skills"
    have = {n for n in names if (skills_dir / n).is_dir()}
    return have, names - have


def export_pack(root, name):
    """导出卡包到 packs/<名称>/。个人数据绝不进包（见模块 docstring 铁律）。"""
    problems = check_cards(root)
    if problems:
        print("先修好这些卡再导出（坏卡不出门）：")
        for p in problems:
            print(" ·", p)
        return None
    dest = root / "packs" / name
    if dest.exists():
        shutil.rmtree(dest)
    counts = {}
    for d, _ in CARD_KINDS:
        src = root / "memory" / d
        if src.is_dir() and any(src.glob("*.md")):
            shutil.copytree(src, dest / d, ignore=shutil.ignore_patterns(".*"))
            counts[d] = len(list((dest / d).glob("*.md")))
    for f in ("skill清单.md", "偏好.md"):
        if (root / "memory" / f).exists():
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root / "memory" / f, dest / f)
    skills, missing = referenced_skills(root)
    for s in sorted(skills):
        shutil.copytree(root / ".claude" / "skills" / s, dest / "skills" / s,
                        ignore=shutil.ignore_patterns(".*", "__pycache__"))
    manifest = {"名称": name, "格式版本": FORMAT_VERSION,
                "导出时间": datetime.now().strftime("%Y-%m-%d %H:%M"),
                "值班卡": counts.get("值班", 0),
                "类型卡": counts.get("单据类型", 0), "工作流卡": counts.get("工作流", 0),
                "skills": sorted(skills), "缺失skills": sorted(missing)}
    (dest / "pack.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1))
    (dest / "README.md").write_text(
        f"# 卡包：{name}\n\n导入方法：python3 scheduler.py pack-import <本目录路径>\n\n"
        f"- 值班卡 {manifest['值班卡']} 张、类型卡 {manifest['类型卡']} 张、"
        f"工作流卡 {manifest['工作流卡']} 张、随包 skills {len(skills)} 个\n"
        + (f"- ⚠️ 卡里引用但没随包的 skills：{'、'.join(sorted(missing))}（需另行安装）\n" if missing else "")
        + "- 导入后把值班卡的「入口」和 .env 的 Telegram 配置换成你自己的即可运行\n"
        + "- 本包不含任何账号、凭证或个人数据\n")
    print(f"已导出 → packs/{name}/（值班卡 {manifest['值班卡']}、类型卡 {manifest['类型卡']}、"
          f"工作流卡 {manifest['工作流卡']}、skills {len(skills)}）")
    if missing:
        print(f"⚠️ 卡里引用但工作区没有的 skills：{'、'.join(sorted(missing))}，没进包")
    return dest


def import_pack(root, src):
    """导入卡包：坏卡跳过、同名同内容跳过、同名不同内容存入 memory/导入冲突/ 由人裁决
    （不能混在卡目录里——load_cards 会把它当真卡加载）。
    绝不覆盖现有卡——卡是用户教出来的资产，导入只能添不能冲。"""
    src = Path(src)
    if not (src / "pack.json").exists():
        print(f"{src} 不是卡包（缺 pack.json）")
        return
    ver = json.loads((src / "pack.json").read_text()).get("格式版本", 0)
    if ver > FORMAT_VERSION:
        print(f"这个卡包是格式版本 {ver}，本机只认到 {FORMAT_VERSION}——先升级领班再导入，"
              f"硬导可能静默丢字段")
        return
    imported, skipped, conflicted, bad = 0, 0, 0, []
    for d, validator in CARD_KINDS:
        for f in sorted((src / d).glob("*.md")) if (src / d).is_dir() else []:
            text = f.read_text()
            problems = validator(text, f.stem)
            if problems:
                bad += problems
                continue
            dest = root / "memory" / d / f.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                if dest.read_text() == text:
                    skipped += 1
                else:
                    cdir = root / "memory" / "导入冲突" / d
                    cdir.mkdir(parents=True, exist_ok=True)
                    (cdir / f.name).write_text(text)
                    conflicted += 1
                continue
            dest.write_text(text)
            imported += 1
    sk_imported = 0
    if (src / "skills").is_dir():
        for s in sorted((src / "skills").iterdir()):
            dest = root / ".claude" / "skills" / s.name
            if s.is_dir() and not dest.exists():
                shutil.copytree(s, dest)
                sk_imported += 1
    print(f"导入完成：新卡 {imported} 张、已有相同 {skipped} 张、冲突待裁决 {conflicted} 张、"
          f"skills {sk_imported} 个")
    if conflicted:
        print("冲突卡存在 memory/导入冲突/ 下，和你现有的卡对比后手动取舍")
    for p in bad:
        print(" · 坏卡没导：", p)

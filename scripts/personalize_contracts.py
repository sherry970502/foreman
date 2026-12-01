#!/usr/bin/env python3
"""契约个性化器（装机侧，2026-11-14，长尾 #3 闭环）。

pack_contracts.py 出的包里，manifest 的 per-user 身份件（_nd_identity_probe 的
URL/expected、_pending 的 URL、html identity expected）是 {{USER_ID}} 占位符。
本脚本在装机后按登录人回填：
  1. manifest.json：'{{USER_ID:int}}' → int(工号)，字符串内 '{{USER_ID}}' → 工号；
  2. 有 _nd_identity_probe 操作的 profile，runtime.json 补身份钉
     identity_probe = {operation, pointer: /data/user_id, expected: int(工号)}
     （分发时被剥掉的每用户字段，health/登录续期都依赖它）；
  3. 被回填操作（如 _pending）有契约/pack 引用时，其 operations_hash 会因 manifest
     变化而失配报废——按引擎同款公式重算 contracts/*.json 与 packs/*.json 的
     operations_hash（pack 级 + pack 内每份契约）。

工号来源优先级：--uid 参数 > state/identity.json（whoami 权威认出）> .env USER_ID。
用法：
  personalize_contracts.py [--uid 123456] [--w2m-work PATH] [--dry-run]
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLACEHOLDER = "{{USER_ID}}"
PLACEHOLDER_INT = "{{USER_ID:int}}"
PROBE_OP = "_nd_identity_probe"


def _w2m_home():
    env = {}
    envf = ROOT / ".env"
    if envf.exists():
        for ln in envf.read_text().splitlines():
            if "=" in ln and not ln.strip().startswith("#"):
                k, _, v = ln.partition("=")
                env[k.strip()] = v.strip()
    return (env.get("FOREMAN_W2M_HOME") or os.environ.get("FOREMAN_W2M_HOME")
            or str(Path.home() / "foreman-infra"))


def resolve_uid(argv):
    for i, a in enumerate(argv):
        if a == "--uid" and i + 1 < len(argv):
            return argv[i + 1].strip()
    try:
        uid = json.loads((ROOT / "state" / "identity.json").read_text()).get("user_id")
        if uid:
            return str(uid)
    except Exception:
        pass
    envf = ROOT / ".env"
    if envf.exists():
        for ln in envf.read_text().splitlines():
            ln = ln.strip()
            if ln.startswith("USER_ID=") and not ln.startswith("#"):
                return ln.split("=", 1)[1].strip()
    return None


def substitute(v, uid):
    """逆 pack_contracts.depersonalize_value：返回 (新值, 命中数)。"""
    if v == PLACEHOLDER_INT:
        return (int(uid) if uid.isdigit() else uid), 1
    if isinstance(v, str) and PLACEHOLDER in v:
        return v.replace(PLACEHOLDER, uid), v.count(PLACEHOLDER)
    if isinstance(v, list):
        out, n = [], 0
        for x in v:
            nx, h = substitute(x, uid)
            out.append(nx)
            n += h
        return out, n
    if isinstance(v, dict):
        out, n = {}, 0
        for k, x in v.items():
            nx, h = substitute(x, uid)
            out[k] = nx
            n += h
        return out, n
    return v, 0


def repair(manifest, uid, needle):
    """纠偏模式（装机实测：.env 占位文字"你的工号"被当真工号回填过一次）：
    整棵 manifest 递归把 needle 子串换成真工号（URL/html identity/任意嵌层都盖住），
    然后把 session_validation 的 expected 归位成 int（引擎按类型严格比对）。"""
    n = 0

    def walk(v):
        nonlocal n
        if isinstance(v, str) and needle in v:
            n += 1
            return v.replace(needle, uid)
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        return v

    manifest = walk(manifest)
    for op in manifest.get("operations", []):
        for check in op.get("session_validation") or []:
            if isinstance(check.get("expected"), str) and check["expected"].isdigit():
                check["expected"] = int(check["expected"])
    return manifest, n


def main(argv):
    uid = resolve_uid(argv)
    dry = "--dry-run" in argv
    work = None
    needle = None
    for i, a in enumerate(argv):
        if a == "--w2m-work" and i + 1 < len(argv):
            work = Path(argv[i + 1])
        if a == "--from" and i + 1 < len(argv):
            needle = argv[i + 1]
    work = work or Path(_w2m_home()) / "work" / "web2mcp"
    if not uid:
        print("❌ 认不出工号：先登录跑 whoami.py，或 --uid 指定，或 .env 填 USER_ID")
        return 1
    if not str(uid).isdigit():
        print(f"❌ 工号必须是纯数字，拿到的是「{uid}」——.env 的占位文字别当真工号用")
        return 1
    if not work.is_dir():
        print(f"❌ 找不到契约树: {work}")
        return 1

    # 引擎同款 fingerprint（operations_hash 公式）。优先直接加载 evidence.py 模块文件
    # （纯标准库），避免 web2mcp 包初始化拉起 httpx/jsonschema 等运行时依赖；
    # outputs 源码树不在时退回 import（装机侧应已用 venv python 跑本脚本）。
    ev_path = Path(_w2m_home()) / "outputs" / "web2mcp" / "web2mcp" / "evidence.py"
    if ev_path.exists():
        import importlib.util
        spec = importlib.util.spec_from_file_location("w2m_evidence", ev_path)
        ev = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ev)
        fingerprint = ev.fingerprint
    else:
        from web2mcp.evidence import fingerprint

    profiles = sorted({m.parent for m in work.glob("*/profiles/*/manifest.json")}
                      | {m.parent for m in work.glob("*/*/profiles/*/manifest.json")})
    touched = rehashed = pinned = 0
    for prof in profiles:
        mani_path = prof / "manifest.json"
        manifest = json.load(open(mani_path))
        if needle:
            manifest, hits = repair(manifest, uid, needle)
        else:
            manifest, hits = substitute(manifest, uid)
        ops = {op["name"]: op for op in manifest["operations"]}
        if hits:
            touched += 1
            print(f"· {prof.relative_to(work)}: 回填 {hits} 处身份件")
            if not dry:
                json.dump(manifest, open(mani_path, "w"), ensure_ascii=False, indent=1)

        # 身份钉：分发剥掉的 runtime identity_probe 按本人回填
        if PROBE_OP in ops:
            rt_path = prof / "runtime.json"
            rt = json.load(open(rt_path)) if rt_path.exists() else {}
            bad_pin = (rt.get("identity_probe") or {}).get("expected")
            if needle and bad_pin is not None and not str(bad_pin).isdigit():
                rt["identity_probe"]["expected"] = int(uid)
                pinned += 1
                print(f"· {prof.relative_to(work)}: 身份钉纠偏（{bad_pin!r}→{uid}）")
                if not dry:
                    json.dump(rt, open(rt_path, "w"), ensure_ascii=False, indent=1)
            elif not rt.get("identity_probe"):
                rt["identity_probe"] = {"operation": PROBE_OP, "pointer": "/data/user_id",
                                        "expected": int(uid) if uid.isdigit() else uid}
                pinned += 1
                print(f"· {prof.relative_to(work)}: 补身份钉 identity_probe")
                if not dry:
                    json.dump(rt, open(rt_path, "w"), ensure_ascii=False, indent=1)

        # operations_hash 重算（manifest 身份件回填会改被引用操作的定义）
        def op_hash(names):
            missing = [n for n in names if n not in ops]
            if missing:
                raise SystemExit(f"❌ {prof}: 契约引用了 manifest 没有的操作 {missing}")
            return fingerprint({n: ops[n] for n in names})

        for cpath in sorted((prof / "contracts").glob("*.json")) if (prof / "contracts").is_dir() else []:
            c = json.load(open(cpath))
            names = {s["operation"] for s in c["preflight"] + c["verify"]} | {c["write"]["operation"]}
            h = op_hash(names)
            if c.get("operations_hash") != h:
                c["operations_hash"] = h
                rehashed += 1
                print(f"  ↻ {cpath.name}: operations_hash 重算")
                if not dry:
                    json.dump(c, open(cpath, "w"), ensure_ascii=False, indent=1)
        for ppath in sorted((prof / "packs").glob("*.json")) if (prof / "packs").is_dir() else []:
            pk = json.load(open(ppath))
            changed = False
            h = op_hash(pk["operations"])
            if pk.get("operations_hash") != h:
                pk["operations_hash"] = h
                changed = True
            for c in pk.get("contracts", []):
                names = {s["operation"] for s in c["preflight"] + c["verify"]} | {c["write"]["operation"]}
                ch = op_hash(names)
                if c.get("operations_hash") != ch:
                    c["operations_hash"] = ch
                    changed = True
            if changed:
                rehashed += 1
                print(f"  ↻ {ppath.name}: operations_hash 重算")
                if not dry:
                    json.dump(pk, open(ppath, "w"), ensure_ascii=False, indent=1)
                # trial 回执同步：身份件回填是机械替换，trial 验过的语义没变；
                # 不同步的话 autopilot capabilities() 会把 pack 判为"回执过期"。
                rpath = prof / "pack_trials" / (pk["name"] + ".json")
                if rpath.exists():
                    receipt = json.load(open(rpath))
                    if receipt.get("operations_hash") != pk["operations_hash"]:
                        receipt["operations_hash"] = pk["operations_hash"]
                        print(f"  ↻ pack_trials/{rpath.name}: 回执哈希同步")
                        if not dry:
                            json.dump(receipt, open(rpath, "w"), ensure_ascii=False, indent=1)

    # 收尾自检：树里不得再有占位符
    marker = needle or PLACEHOLDER
    leftovers = [str(p.relative_to(work)) for p in work.rglob("*.json")
                 if p.is_file() and marker in p.read_text()[:2_000_000]]
    print(f"\n{'[dry-run] ' if dry else ''}工号 {uid}：回填 {touched} 个 manifest、"
          f"补 {pinned} 个身份钉、重算 {rehashed} 个文件的 operations_hash")
    if leftovers:
        print(f"⚠️ 仍有占位符未回填: {leftovers[:5]}")
        return 2
    print("✓ 占位符清零")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

#!/usr/bin/env python3
"""契约分发打包器（2026-11-14）：把去个人化后的契约定义打成干净包，给新同事装机用。

只收可分发件，剥离一切私密/个人数据：
  收：contracts/（契约定义）、manifest.json（操作面）、packs/（已装 pack）、
      pack_trials/（trial 回执，只有哈希与用例数，无个人数据——autopilot
      capabilities() 需要它，缺了新机直接报 Missing receipt）、
      runtime.json（剥掉 identity_probe 等每用户字段后）
  剥：credentials.json（登录态）、audit/、contract_plans/、contract_submissions/、
      diagnostics/、read-pack.source.json（采集源，可能含作者数据）
产物自检：不得含 credentials、不得含作者工号；含作者姓名只告警不阻断。
每个新用户装机后各自登录生成自己的 credentials，契约定义通用。
manifest 里的 per-user 身份件（_nd_identity_probe 的 URL/expected、_pending 的 URL、
html identity expected）打包时换 {{USER_ID}} 占位符；装机侧跑
scripts/personalize_contracts.py 按登录人回填并重算 operations_hash。
bcs_approve（form_snapshot 整块作者数据，长尾#4）人工审完前整 profile 不出包。

用法：
  pack_contracts.py                      打到 ~/foreman-infra/dist/contracts-<时间>.tgz
  pack_contracts.py --out <路径.tgz>     指定产物
  作者工号/姓名从 .env 读（FOREMAN_AUTHOR_ID / FOREMAN_AUTHOR_NAME），打包据此清零作者痕迹
"""
import json
import os
import shutil
import sys
import tarfile
import tempfile
import time
from pathlib import Path

W2M = Path(os.environ.get("FOREMAN_W2M_HOME", str(Path.home() / "foreman-infra")))
WORK = W2M / "work" / "web2mcp"
INCLUDE_DIRS = {"contracts", "packs", "pack_trials"}
INCLUDE_FILES = {"manifest.json"}
# 每用户/每机字段，分发时剥掉：identity_probe=身份钉（装机回填）；
# nd_mac_auto_refresh=共享续期 broker（含作者机绝对路径 session_file，装机实测炸全部调用）
RUNTIME_STRIP_KEYS = {"identity_probe", "nd_mac_auto_refresh"}
_ROOT = Path(__file__).resolve().parents[1]
_ENV = {}
if (_ROOT / ".env").exists():
    for _ln in (_ROOT / ".env").read_text().splitlines():
        if "=" in _ln and not _ln.strip().startswith("#"):
            _k, _v = _ln.split("=", 1)
            _ENV[_k.strip()] = _v.strip()
AUTHOR_ID = (os.environ.get("FOREMAN_AUTHOR_ID") or _ENV.get("FOREMAN_AUTHOR_ID", "")).strip()
AUTHOR_NAME = (os.environ.get("FOREMAN_AUTHOR_NAME") or _ENV.get("FOREMAN_AUTHOR_NAME", "")).strip()
if not AUTHOR_ID or not AUTHOR_NAME:
    sys.exit("请在 .env 配 FOREMAN_AUTHOR_ID / FOREMAN_AUTHOR_NAME（打包据此清零作者痕迹，空值会误伤全量替换）")
# 长尾 #4：bcs_approve 的 form_snapshot 整块是作者数据，人工审完前不出包
EXCLUDE_PROFILES = {"office_bcs_approve"}
# manifest 里的 per-user 身份件（_nd_identity_probe 的 URL/expected、_pending 的 URL、
# html identity expected）打包时换占位符，装机时 personalize_contracts.py 按登录人回填
PLACEHOLDER = "{{USER_ID}}"
PLACEHOLDER_INT = "{{USER_ID:int}}"


def depersonalize_value(v):
    """typed 占位：int 工号→'{{USER_ID:int}}'，字符串内工号段→'{{USER_ID}}'。返回 (新值, 是否命中)。"""
    if isinstance(v, int) and str(v) == AUTHOR_ID:
        return PLACEHOLDER_INT, True
    if isinstance(v, str) and AUTHOR_ID in v:
        return v.replace(AUTHOR_ID, PLACEHOLDER), True
    if isinstance(v, list):
        hit = False
        out = []
        for x in v:
            nx, h = depersonalize_value(x)
            out.append(nx)
            hit = hit or h
        return out, hit
    if isinstance(v, dict):
        hit = False
        out = {}
        for k, x in v.items():
            nx, h = depersonalize_value(x)
            out[k] = nx
            hit = hit or h
        return out, hit
    return v, False


def batch_profiles():
    """所有批次下的 profiles/*（含 private/office）。"""
    out = []
    for mani in WORK.glob("*/profiles/*/manifest.json"):
        out.append(mani.parent)
    for mani in WORK.glob("*/*/profiles/*/manifest.json"):
        out.append(mani.parent)
    return sorted(set(out))


def copy_clean(profile, dest):
    dest.mkdir(parents=True, exist_ok=True)
    for name in INCLUDE_FILES:
        src = profile / name
        if src.exists():
            if name == "manifest.json":
                data, hit = depersonalize_value(json.load(open(src)))
                json.dump(data, open(dest / name, "w"), ensure_ascii=False, indent=1)
            else:
                shutil.copy2(src, dest / name)
    for d in INCLUDE_DIRS:
        src = profile / d
        if src.is_dir():
            shutil.copytree(src, dest / d)
    # runtime.json 剥掉每用户字段后带上
    rt = profile / "runtime.json"
    if rt.exists():
        try:
            data = json.load(open(rt))
            for k in RUNTIME_STRIP_KEYS:
                data.pop(k, None)
            json.dump(data, open(dest / "runtime.json", "w"), ensure_ascii=False, indent=1)
        except Exception:
            pass
    # 凭据头模板（首登建档件）：从作者 credentials.json 只抽 headers（公开请求头，
    # sdp-app-id/user-agent 等，服务端校验需要）。auth/令牌/cookie 值一律不随包；
    # 新机登录后 refresh_office_token.seed_missing 用它 + 新鲜令牌从零建档。
    cred = profile / "credentials.json"
    if cred.exists():
        try:
            c = json.load(open(cred))
            tpl = {"headers": c.get("headers", {}), "cookies": []}
            json.dump(tpl, open(dest / "credentials.template.json", "w"), ensure_ascii=False, indent=1)
        except Exception:
            pass


def audit(root):
    """自检产物：不得含 credentials/作者工号；姓名只告警。"""
    author_hits, name_hits, cred_hits = [], [], []
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        if p.name == "credentials.json":
            cred_hits.append(str(p.relative_to(root)))
            continue
        try:
            txt = p.read_text()
        except Exception:
            continue
        if AUTHOR_ID in txt:
            author_hits.append(str(p.relative_to(root)))
        if AUTHOR_NAME in txt:
            name_hits.append(str(p.relative_to(root)))
    return author_hits, name_hits, cred_hits


def main(argv):
    out = None
    for i, a in enumerate(argv):
        if a == "--out" and i + 1 < len(argv):
            out = argv[i + 1]
    out = Path(out) if out else (W2M / "dist" / f"contracts-{time.strftime('%Y%m%d-%H%M%S')}.tgz")
    out.parent.mkdir(parents=True, exist_ok=True)

    profiles = batch_profiles()
    if not profiles:
        print(f"没找到契约 profile（WORK={WORK}）")
        return 1

    staging = Path(tempfile.mkdtemp(prefix="pack-contracts-"))
    bundle = staging / "contracts-bundle"
    count = 0
    skipped = []
    for prof in profiles:
        if prof.name in EXCLUDE_PROFILES:
            skipped.append(prof.name)
            continue
        # 相对 WORK 的路径，保持批次/profiles 结构，装机好落位
        rel = prof.relative_to(WORK)
        copy_clean(prof, bundle / rel)
        count += 1
    if skipped:
        print(f"⚠️ 剔除未过人工审的 profile（长尾#4）: {sorted(set(skipped))}")

    author_hits, name_hits, cred_hits = audit(bundle)
    print(f"打包 {count} 个 profile。自检：")
    print(f"  凭据文件泄漏: {len(cred_hits)} {'❌ '+str(cred_hits[:3]) if cred_hits else '✓ 无'}")
    print(f"  作者工号 {AUTHOR_ID} 残留: {len(author_hits)} {'❌ '+str(author_hits[:5]) if author_hits else '✓ 清零'}")
    print(f"  作者姓名 {AUTHOR_NAME} 残留: {len(name_hits)} {'⚠️ '+str(name_hits[:5]) if name_hits else '✓ 无'}")

    if cred_hits or author_hits:
        print("\n❌ 自检未过（含凭据或作者工号），不出包。先修再打。")
        shutil.rmtree(staging, ignore_errors=True)
        return 2

    with tarfile.open(out, "w:gz") as tar:
        tar.add(bundle, arcname="contracts-bundle")
    shutil.rmtree(staging, ignore_errors=True)
    size = out.stat().st_size
    print(f"\n✅ 已出包: {out} ({size} 字节)")
    print("装机侧:解包到各自 work/web2mcp/ → 跑 personalize_contracts.py --uid <工号> 回填身份件")
    print("        → 再登录生成自己的 credentials。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

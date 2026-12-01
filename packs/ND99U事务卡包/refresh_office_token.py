#!/usr/bin/env python3
"""Office 令牌自动续期器（2026-11-10，去 Codex 化）。

病根（11-06~09 事故）：ND99U 的 access_token 服务端只签发 3-4 天有效期（无法改长），
本来靠 refresh_token 到期前轮换维持——但断粮三天里续期调用够不着网关，refresh_token
一起过期，整套 office MCP 认证作废，所有写/延期 401。

两级续期，全程无 Codex、无抓包（令牌连 mac_key 都存在浏览器 localStorage 里）：
  ①常规：用 refresh_token 调 SSO 刷新接口换新 access_token（纯 httpx，不开浏览器）；
  ②兜底：refresh_token 也过期时，从已登录的 ego lite 浏览器 localStorage 直接读新令牌
    （网页自身会续期）——用户只需保持浏览器登录，不需扫码不需 Codex。
拿到新令牌后原子回灌全部 profile credentials.json，并用 runtime_health 验证一个。

用法：python3 scripts/refresh_office_token.py        （launchd 每日调度 + 按需）
分发：这是 office 场景维护件；非 ND99U 用户不需要，装机 opt-out 时一并移除。
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV = {}
for ln in (ROOT / ".env").read_text().splitlines():
    if "=" in ln and not ln.strip().startswith("#"):
        k, v = ln.split("=", 1)
        ENV[k.strip()] = v.strip()
W2M = Path(ENV.get("FOREMAN_W2M_HOME", str(Path.home() / "foreman-infra")))
WORK = W2M / "work" / "web2mcp"
APP_ID = "b4fb92a0-af7f-49c2-b270-8f62afac1133"
LS_KEY = f"ND_UC_AUTH-{APP_ID}&product&token"
REFRESH_URL = "https://uc-gateway.sdp.cn.ndhy.com/v1.1/tokens/{rt}/actions/refresh"
HEADERS = {"SDP-APP-ID": APP_ID, "Content-Type": "application/json",
           "Accept": "application/json"}


def log(m):
    print(f"{time.strftime('%Y-%m-%d %H:%M')} {m}", flush=True)


def profiles():
    """所有 office profile 的 credentials.json。"""
    return sorted(WORK.glob("*/profiles/*/credentials.json")) + \
        sorted(WORK.glob("*/*/profiles/*/credentials.json"))


def current_token():
    """取任一 profile 里现存的令牌（用它的 refresh_token 尝试 API 续期）。"""
    for p in profiles():
        try:
            d = json.loads(p.read_text())
            for entry in d.get("auth", {}).values():
                t = entry.get("token")
                if t and t.get("refresh_token"):
                    return t
        except (json.JSONDecodeError, OSError):
            continue
    return None


def api_renew(tok):
    """①纯 API 续期：refresh_token → 新令牌。失败返回 None。"""
    try:
        import httpx
    except ImportError:
        return None
    try:
        with httpx.Client(timeout=30, follow_redirects=False) as h:
            r = h.post(REFRESH_URL.format(rt=tok["refresh_token"]), headers=HEADERS, json={})
            if r.is_success:
                j = r.json()
                if j.get("access_token") and j.get("mac_key"):
                    log(f"API 续期成功，新有效期 {j.get('expires_at')}")
                    return j
            log(f"API 续期被拒 HTTP {r.status_code}（refresh_token 可能已过期，转浏览器兜底）")
    except Exception as e:
        log(f"API 续期异常 {type(e).__name__}，转浏览器兜底")
    return None


def browser_read():
    """②浏览器兜底：从已登录的 ego lite localStorage 读新令牌（网页自续期）。"""
    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    mjs = tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False)
    mjs.write(f"""
const task = await taskSpace('office-token-refresh'), page = task.page('p1');
await page.goto('https://nd99u.site.cn.ndhy.com/bcs/#/', {{waitUntil:'commit', timeout:30000}});
await new Promise(r=>setTimeout(r,4000));
const tok = await page.evaluate(()=>{{
  const e = localStorage.getItem({json.dumps(LS_KEY)});
  return e ? JSON.parse(JSON.parse(e).value) : null;
}});
const fs = await import('node:fs/promises');
await fs.writeFile({json.dumps(path)}, JSON.stringify(tok||{{}}));
console.log(tok ? 'OK '+tok.expires_at : 'NO_TOKEN');
""")
    mjs.close()
    try:
        ego = (__import__("shutil").which("ego-browser")
               or os.path.expanduser("~/.local/bin/ego-browser"))  # Finder 启动的进程 PATH 不含 ~/.local/bin（装机实测）
        r = subprocess.run([ego, "nodejs", "-e",
                            f"await import('file://{mjs.name}')"],
                           capture_output=True, text=True, timeout=90)
        if "NO_TOKEN" in (r.stdout or "") or not Path(path).read_text().strip("{} \n"):
            log("浏览器里没有有效登录态——需要用户在 ego lite 登录一次 ND99U")
            return None
        tok = json.loads(Path(path).read_text())
        if tok.get("access_token") and tok.get("mac_key"):
            log(f"浏览器读取成功，有效期 {tok.get('expires_at')}")
            return tok
    except Exception as e:
        log(f"浏览器读取失败 {type(e).__name__}")
    finally:
        for f in (path, mjs.name):
            try:
                os.unlink(f)
            except OSError:
                pass
    return None


def personalize_if_needed(fresh):
    """登录即认人（2026-11-14 四问装机闭环）：装机不再问工号，权威工号来自登录令牌本身
    （UC 签发的 token 自带 user_id）。契约树还有 {{USER_ID}} 占位符就当场回填。"""
    uid = str(fresh.get("user_id") or "").strip()
    if not uid or not uid.isdigit():
        return False
    manis = list(WORK.glob("*/profiles/*/manifest.json")) + list(WORK.glob("*/*/profiles/*/manifest.json"))
    args = []
    if any("{{USER_ID" in m.read_text() for m in manis):
        log(f"契约树有占位符，按登录人（工号 {uid}）回填……")
    else:
        # 纠偏（装机实测：.env 占位文字曾被当真工号回填）：身份钉非数字=树被污染
        needle = None
        for rt in list(WORK.glob("*/profiles/*/runtime.json")) + list(WORK.glob("*/*/profiles/*/runtime.json")):
            try:
                exp = (json.loads(rt.read_text()).get("identity_probe") or {}).get("expected")
            except (json.JSONDecodeError, OSError):
                continue
            if exp is not None and not str(exp).isdigit():
                needle = str(exp)
                break
        if not needle:
            return False
        log(f"契约树被误回填成「{needle}」——按登录人（工号 {uid}）纠偏……")
        args = ["--from", needle]
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "personalize_contracts.py"),
                        "--uid", uid, "--w2m-work", str(WORK), *args],
                       capture_output=True, text=True, timeout=120, cwd=str(ROOT))
    log((r.stdout or "").strip().splitlines()[-1] if r.stdout else f"personalize rc={r.returncode}")
    # 最小身份档：whoami 依赖作者私档（不随包发），同事机以令牌为权威先立档，.env 由 scheduler 回填
    ident = ROOT / "state" / "identity.json"
    if not ident.exists():
        ident.parent.mkdir(exist_ok=True)
        ident.write_text(json.dumps({"user_id": uid, "source": "ND 登录令牌 user_id",
            "verified_at": time.strftime("%Y-%m-%d %H:%M:%S")}, ensure_ascii=False, indent=2))
        log(f"identity.json 已按令牌立档（工号 {uid}）")
    return r.returncode == 0


def seed_missing(fresh):
    """首登建档（装机闭环，2026-11-14）：契约分发包不含 credentials.json，只带
    credentials.template.json（纯请求头模板，无凭据）。对"有 manifest+模板、没凭据"
    的 profile，用模板请求头 + 刚拿到的新鲜令牌从零建档——新同事登录一次 ego lite，
    下一轮续期跑到这里就全自动接通，无需人工接力。"""
    import copy
    n = 0
    manifests = sorted(WORK.glob("*/profiles/*/manifest.json")) + \
        sorted(WORK.glob("*/*/profiles/*/manifest.json"))
    for mani in manifests:
        prof = mani.parent
        cred = prof / "credentials.json"
        template = prof / "credentials.template.json"
        if cred.exists() or not template.exists():
            continue
        try:
            tpl = json.loads(template.read_text())
            ops = json.loads(mani.read_text())["operations"]
        except (json.JSONDecodeError, OSError, KeyError):
            continue
        refs = sorted({o.get("credential_ref") for o in ops if o.get("credential_ref")})
        data = {"auth": {r: {"type": "nd_mac", "token": copy.deepcopy(fresh)} for r in refs},
                "headers": {r: tpl.get("headers", {}).get(r, {}) for r in refs},
                "cookies": tpl.get("cookies", [])}
        tmp = cred.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False))
        os.replace(tmp, cred)
        n += 1
        log(f"首登建档: {prof.relative_to(WORK)}（{len(refs)} 个凭据位）")
    if n:
        log(f"从零建档 {n} 个 profile")
    return n


def reseed(fresh):
    """原子回灌全部 profile：只覆盖令牌字段，保留其余结构。"""
    fields = ("access_token", "refresh_token", "mac_key", "mac_algorithm",
              "expires_at", "server_time", "user_id", "account_id")
    n = 0
    for p in profiles():
        try:
            d = json.loads(p.read_text())
        except (json.JSONDecodeError, OSError):
            continue
        changed = False
        for entry in d.get("auth", {}).values():
            t = entry.get("token")
            if isinstance(t, dict) and t.get("access_token"):
                for f in fields:
                    if f in fresh:
                        t[f] = fresh[f]
                changed = True
        if changed:
            tmp = p.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(d, ensure_ascii=False))
            os.replace(tmp, p)  # 原子替换，不留半截
            n += 1
    log(f"已回灌 {n} 个 profile")
    return n


def verify():
    """用一个只读 MCP 工具验证新令牌真能用。"""
    try:
        sys.path.insert(0, ".")
        from adapters.api_kernel import MCPSession
        cfg = json.loads((ROOT / "state" / "mcp-office.json").read_text())["mcpServers"]
        s = MCPSession("office-local", cfg["office-local"])
        r = s.call("office_counts", {}, timeout=60)
        ok = '"status": 200' in str(r) or "'status': 200" in str(r)
        log("验证：" + ("office_counts 200 ✓ 令牌已复活" if ok else f"异常 {str(r)[:80]}"))
        return ok
    except Exception as e:
        log(f"office_counts 验证不可用（{type(e).__name__}）——转身份探针验证")
    # 后备（同事机）：分发包无作者私档，用任一带身份探针的 profile 验——探针自带
    # kind=identity 的 session_validation，200 即"令牌有效且登录人=身份钉"
    try:
        sys.path.insert(0, str(W2M / "outputs" / "web2mcp"))
        from web2mcp.client import Client
        for mani in sorted(WORK.glob("*/profiles/*/manifest.json")):
            prof = mani.parent
            if "_nd_identity_probe" not in mani.read_text() or not (prof / "credentials.json").exists():
                continue
            try:
                with Client(prof) as c:
                    r = c.call("_nd_identity_probe", {})
                if r.get("status") == 200:
                    log(f"验证：身份探针 200 ✓（{prof.name}）令牌已生效")
                    return True
            except Exception:
                continue
        log("验证失败：没有一个身份探针通过")
    except Exception as e:
        log(f"探针验证也不可用 {type(e).__name__}: {e}")
    return False


def main():
    os.chdir(ROOT)
    tok = current_token()
    fresh = api_renew(tok) if tok else None
    if not fresh:
        fresh = browser_read()
    if not fresh:
        log("两级续期都没拿到新令牌——请在 ego lite 登录一次 ND99U 后重跑")
        # 供应链/看板可据此提示
        (ROOT / "state" / "office令牌状态.json").write_text(json.dumps(
            {"ok": False, "ts": time.strftime("%Y-%m-%d %H:%M"),
             "note": "需在 ego lite 登录 ND99U"}, ensure_ascii=False))
        return 1
    personalize_if_needed(fresh)   # 四问装机：令牌即工号，先回填占位符
    seeded = seed_missing(fresh)   # 先建缺档（新装机），再回灌已有档
    reseed(fresh)
    ok = verify()
    (ROOT / "state" / "office令牌状态.json").write_text(json.dumps(
        {"ok": ok, "expires_at": fresh.get("expires_at"),
         "ts": time.strftime("%Y-%m-%d %H:%M")}, ensure_ascii=False))
    # 首次接通（冷启动收尾，2026-11-14）：认人→回填→告诉用户接通了+看板地址。只发一次。
    marker = ROOT / "state" / ".office-connected"
    # 首次 ok 即通知（装机实测：建档轮和验证成功轮可能分开，绑"本轮建档"会永远静默）
    if ok and not marker.exists():
        who = ""
        try:
            r = subprocess.run([sys.executable, str(ROOT / "scripts" / "whoami.py")],
                               capture_output=True, text=True, timeout=120, cwd=str(ROOT))
            d = json.loads((r.stdout or "").strip().splitlines()[-1])
            if d.get("user_id"):
                who = f"认出你是 {d.get('user_label') or d.get('user_name','')}（工号 {d['user_id']}），"
        except Exception:
            pass
        if not who and fresh.get("user_id"):
            # 同事机没有 whoami 依赖的作者私档——直接问身份探针拿姓名标签（nick_name
            # 即 99U 人员选择器整串，如"张三（always）"），连名带姓地认人
            label = ""
            try:
                sys.path.insert(0, str(W2M / "outputs" / "web2mcp"))
                from web2mcp.client import Client
                for mani in sorted(WORK.glob("*/profiles/*/manifest.json")):
                    prof = mani.parent
                    if "_nd_identity_probe" not in mani.read_text() or not (prof / "credentials.json").exists():
                        continue
                    try:
                        with Client(prof) as c:
                            d = (c.call("_nd_identity_probe", {}) or {}).get("data") or {}
                        if d.get("nick_name") or d.get("real_name"):
                            label = d.get("nick_name") or d.get("real_name")
                            break
                    except Exception:
                        continue
            except Exception:
                pass
            who = f"认出你是 {label}（工号 {fresh['user_id']}），" if label else f"认出你的工号是 {fresh['user_id']}，"
            # 顺手立正式身份档（姓名标签一起），.env 回填由 scheduler 接手
            try:
                ident_path = ROOT / "state" / "identity.json"
                ident = json.loads(ident_path.read_text()) if ident_path.exists() else {}
                ident.update({"user_id": str(fresh["user_id"]), "source": "ND 登录令牌+身份探针",
                              "verified_at": time.strftime("%Y-%m-%d %H:%M:%S")})
                if label:
                    ident["user_label"] = label
                    ident["label_source"] = "_nd_identity_probe.nick_name"
                ident_path.parent.mkdir(exist_ok=True)
                ident_path.write_text(json.dumps(ident, ensure_ascii=False, indent=2))
            except Exception:
                pass
        try:
            subprocess.run([sys.executable, str(ROOT / "bot.py"), "notify",
                            f"99U 事务池接通了。{who}以后单子都以你的身份办。\n"
                            f"想看全局：电脑浏览器开 http://127.0.0.1:3340（领班看板，只在你本机可见）"],
                           timeout=60, cwd=str(ROOT))
            marker.write_text(time.strftime("%Y-%m-%d %H:%M"))
        except Exception as e:
            log(f"接通通知没发出去 {type(e).__name__}（不影响接通本身）")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

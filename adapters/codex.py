"""Codex 执行器适配：统一走 codex exec，提示词从 stdin 进，最后一条消息落到 state/codex_last.txt。
每次调用自动前置天花板铁律（ceiling.CEILING）——调用方忘了写也兜得住。
超时杀整个进程组（2026-10-22 事故：subprocess.run 的超时只杀直接子进程，codex 的
node 孙进程活了一整夜、扣死屏幕锁，次日盘点全没跑）。"""
import os
import signal
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ceiling import CEILING  # noqa: E402

LAST = ROOT / "state" / "codex_last.txt"


def _gateway_flags():
    """Codex 续命通道（2026-10-31 用户拍板：A 方案）：ChatGPT 套餐额度耗尽时，
    借用户网关的 OpenAI 兼容 key（FOREMAN_GATEWAY_KEY，现读 .env）按量计费续跑。
    注意：codex 系统提示很重（实测单次 ~12 万 token），只做备援不做首选。
    返回 (额外cmd参数, 额外env) 或 (None, None)=网关未配置。"""
    env = {}
    try:
        for line in (ROOT / ".env").read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                env[k.strip()] = v.strip()
    except OSError:
        pass
    base, key = env.get("FOREMAN_GATEWAY_BASE", "").rstrip("/"), env.get("FOREMAN_GATEWAY_KEY", "")
    if not (base and key):
        return None, None
    model = env.get("FOREMAN_CODEX_MODEL") or "gpt-5.5"
    flags = ["-c", "model_provider=foreman_gw",
             "-c", (f'model_providers.foreman_gw={{ name = "foreman_gw", '
                    f'base_url = "{base}/v1", env_key = "FOREMAN_GATEWAY_KEY", '
                    f'wire_api = "responses" }}'),
             "-c", f"model={model}"]
    return flags, {"FOREMAN_GATEWAY_KEY": key}


def _quota_dead(code, msg):
    """套餐额度/登录类失败的签名：这类失败换网关有救，其他失败换了也没用。"""
    import re as _re
    return code != 0 or bool(_re.search(
        r"usage limit|quota|rate limit|429|login|not logged in|unauthorized",
        (msg or ""), _re.I))


def run_group(cmd, prompt, timeout, cwd=None, env=None):
    """独立进程组运行，超时 SIGKILL 整组回收。返回 (退出码, stdout)。env 覆盖子进程环境。"""
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, cwd=cwd,
                            start_new_session=True, env=env)
    try:
        out, _ = proc.communicate(prompt, timeout=timeout)
        return proc.returncode, out
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        proc.wait()
        return 124, f"执行超时（{timeout}s 上限，整个进程组已回收）"


def run(prompt, timeout=1800, proxy=False):
    """返回 (退出码, 最后一条消息文本)。proxy=True 时把系统代理搬进子进程环境——
    web2mcp 采集的直连 HTTP 不读 macOS 系统代理，需走环境变量（2026-10-25 Pinterest：
    浏览器走了代理能读收藏板，但 codex 直连接口连不上 Pinterest 卡住采集）。"""
    LAST.parent.mkdir(exist_ok=True)
    child_env = None
    if proxy:
        import os as _os
        import urllib.request as _u
        child_env = dict(_os.environ)
        for k, v in _u.getproxies().items():
            child_env[f"{k.upper()}_PROXY"] = v
    if LAST.exists():
        LAST.unlink()
    cmd = [
        "codex", "exec",
        "--skip-git-repo-check",
        "-C", str(ROOT),
        "-c", "sandbox_mode=workspace-write",
        "-o", str(LAST),
    ]
    # 采集类任务需要直连 HTTP（web2mcp discover/trial）——workspace-write 沙箱默认禁网络，
    # 报 "Operation not permitted"（2026-10-25 Pinterest：代理通但沙箱挡死 codex 直连）。
    # proxy=True 顺带开沙箱网络权限（浏览器 CU 不受此限，这里只为直连接口）
    if proxy:
        # 插在 "-c sandbox_mode=workspace-write" 这一对之后（索引7），不能插进它中间
        cmd[7:7] = ["-c", "sandbox_workspace_write.network_access=true"]
    # 通道归属（2026-10-23 事故：Codex 读到仓库文档里"浏览器用 ego-browser"后去调用它，
    # 但 ego-browser 在 Codex 沙箱里连不上——ego 通道属于 claude 执行端，Codex 用自带 CU）
    channel = ("（浏览器操作一律用你自带的 Computer Use 能力操作浏览器完成；"
               "不要调用 ego-browser 命令——那是另一个执行端的通道，在你的环境里不可用。）\n")
    code, out = run_group(cmd, CEILING + "\n" + channel + prompt, timeout, env=child_env)
    msg = LAST.read_text().strip() if LAST.exists() else (out or "").strip()[-2000:]
    dead_flag = ROOT / "state" / "codex额度死亡.txt"
    if _quota_dead(code, msg):
        dead_flag.write_text(msg[:120] if msg else str(code))
        # 浏览器类提示词不走网关续命：续命版没有 CU，白烧 ~12 万 token（调用方会换 ego）
        import re as _re
        if _re.search(r"浏览器|打开事务池|Computer Use", prompt):
            return code, msg
        gflags, genv = _gateway_flags()
        if gflags:
            # 续命重试：同样的命令加网关 provider（模型走用户网关按量计费）
            if LAST.exists():
                LAST.unlink()
            genv_full = dict(child_env or os.environ)
            genv_full.update(genv)
            code2, out2 = run_group(cmd + gflags, CEILING + "\n" + channel + prompt,
                                    timeout, env=genv_full)
            msg2 = LAST.read_text().strip() if LAST.exists() else (out2 or "").strip()[-2000:]
            if code2 == 0 and msg2:
                print("codex 套餐额度不可用，本次已走网关续命")
                return code2, msg2
    elif code == 0:
        dead_flag.unlink(missing_ok=True)  # 套餐恢复，旗子撤掉
    return code, msg

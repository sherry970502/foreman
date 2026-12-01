"""Claude 执行器适配：claude -p 无界面模式，提示词从 stdin 进。
每次调用自动前置天花板铁律（ceiling.CEILING）——调用方忘了写也兜得住。"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ceiling import CEILING  # noqa: E402


# web2mcp（用户 2026-10-23 接入）：事务池与会议记录已转成 MCP 工具——
# 接口直调代替浏览器会话，盘点和读单从分钟级降到秒级
# 2026-10-24：foreman 自持配置（office-local 读工具 + office-task-delay 延期契约五工具）
MCP_CONFIG = str(ROOT / "state" / "mcp-office.json")


def _gateway_env():
    """分发机的 Claude 认证（2026-11-14 装机实测闭环）：同事没有 Claude 账号——
    .env 开 FOREMAN_CLAUDE_VIA_GATEWAY=on 时，claude CLI 经 ANTHROPIC_BASE_URL
    指到统一网关、用同一把网关 key（网关已实测支持 Anthropic 原生 /v1/messages）。
    作者机不开此开关、不受影响。返回 None=用默认环境。"""
    import os
    env = {}
    try:
        for ln in (ROOT / ".env").read_text().splitlines():
            if "=" in ln and not ln.strip().startswith("#"):
                k, _, v = ln.partition("=")
                env[k.strip()] = v.strip()
    except OSError:
        return None
    if env.get("FOREMAN_CLAUDE_VIA_GATEWAY") != "on":
        return None
    # Anthropic 协议地址：提供商预设可单独指定（如 DeepSeek 的 /anthropic 端点），
    # 没指定就用网关地址本身（统一网关两种协议同址）
    base = (env.get("FOREMAN_ANTHROPIC_BASE") or env.get("FOREMAN_GATEWAY_BASE", "")).rstrip("/")
    key = env.get("FOREMAN_GATEWAY_KEY", "")
    if not (base and key):
        return None
    out = {**os.environ, "ANTHROPIC_BASE_URL": base, "ANTHROPIC_AUTH_TOKEN": key}
    # 非 Claude 系提供商（DeepSeek/Kimi/GLM…）：CLI 默认模型也要换成对方有的名字
    if env.get("FOREMAN_EXEC_MODEL"):
        out["ANTHROPIC_MODEL"] = env["FOREMAN_EXEC_MODEL"]
    if env.get("FOREMAN_LIGHT_MODEL"):
        out["ANTHROPIC_SMALL_FAST_MODEL"] = env["FOREMAN_LIGHT_MODEL"]
    return out


def _claude_bin():
    """定位 claude CLI：PATH → ~/.local/bin（官方脚本的落点，终端 PATH 常不含它）。
    找不到返回 None——调用方拿 (127, 提示) 降级，绝不抛 FileNotFoundError 炸穿流程
    （装机实测：onboard 整链被它炸死）。"""
    import os
    import shutil
    found = shutil.which("claude")
    if found:
        return found
    local = os.path.expanduser("~/.local/bin/claude")
    return local if os.path.exists(local) else None


def run(prompt, timeout=1200, model=None, extra_tools=None, mcp_tools=None):
    """返回 (退出码, stdout 文本)。model=None 用 CLI 默认；
    判定类小调用传轻量模型（如 haiku）提速降本，失败由调用方回退默认。
    extra_tools：额外放行的工具（如调研节点加 WebSearch/WebFetch）。
    mcp_tools：放行的 office-local MCP 工具名列表（挂载 web2mcp 服务）。"""
    binary = _claude_bin()
    if not binary:
        return 127, "claude CLI 未安装——补装：curl -fsSL https://claude.ai/install.sh | bash（国内加代理）"
    cmd = [
        binary, "-p",
        "--permission-mode", "acceptEdits",
        "--allowedTools", "Read", "Write", "Skill", "Glob", "Grep",
        *(extra_tools or []),
        *[(t if t.startswith("mcp__") else f"mcp__office-local__{t}") for t in (mcp_tools or [])],
    ]
    if mcp_tools:
        cmd += ["--mcp-config", MCP_CONFIG]
        extra_cfg = ROOT / "state" / "mcp-extra.json"
        if extra_cfg.exists() and any(t.startswith("mcp__") for t in mcp_tools):
            cmd += ["--mcp-config", str(extra_cfg)]
    if model:
        cmd += ["--model", model]
    # 超时杀整个进程组（2026-10-22：孙进程逃过超时杀、扣死屏幕锁一整夜的事故）
    from adapters.codex import run_group
    code, out = run_group(cmd, CEILING + "\n" + prompt, timeout, cwd=ROOT, env=_gateway_env())
    return code, (out or "").strip()


def run_browser(prompt, timeout=1800, extra_tools=None):
    """浏览器执行通道：Claude 加载 ego-browser skill 驱动 ego lite 原生 Agent 接口。
    2026-10-19 实测：Codex CU 扩展在 Suno 等重型页面上无法执行脚本（硬伤），
    而 ego-browser 全程稳定——浏览器类事务走这条通道。Bash 只放行 ego-browser 命令。
    extra_tools：额外放行（如调研节点加 WebSearch/WebFetch 成双通道）。"""
    binary = _claude_bin()
    if not binary:
        return 127, "claude CLI 未安装——补装：curl -fsSL https://claude.ai/install.sh | bash（国内加代理）"
    cmd = [
        binary, "-p",
        "--permission-mode", "acceptEdits",
        "--allowedTools", "Read", "Write", "Skill", "Glob", "Grep",
        "Bash(ego-browser:*)",
        *(extra_tools or []),
    ]
    from adapters.codex import run_group
    code, out = run_group(cmd, CEILING + "\n" + prompt, timeout, cwd=ROOT, env=_gateway_env())
    return code, (out or "").strip()

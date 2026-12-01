"""API 内核（2026-11-01，key-only 路线第①块）：纯标准库的 tool-use 循环。

给只有一个 API key 的用户当执行脑：经用户网关（OpenAI 兼容 /v1/chat/completions）
调模型，循环执行模型请求的工具——MCP 工具（JSON-RPC 常驻会话）+ 沙箱文件读写——
直到产出最终答复。这是 `claude -p` 在本体系里职责的最小替身。

边界：每次调用自动前置天花板铁律；文件写只许 tasks/ 与 state/ 之下；文件读许
仓库与基建目录；MCP 工具按调用方给的白名单暴露，submit 类默认不入白名单。
key/base/model 现读 .env（跟用户走），不进日志不进 git。
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ceiling import CEILING  # noqa: E402

CFG = ROOT / "state" / "mcp-office.json"


def _env():
    env = {}
    try:
        for line in (ROOT / ".env").read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                env[k.strip()] = v.strip()
    except OSError:
        pass
    return env


class MCPSession:
    """一个 MCP 服务器的常驻会话：initialize 一次，循环期间复用，用完 kill。"""

    def __init__(self, name, spec):
        self.name = name
        # 浏览器探查类工具一轮操作可达数百秒（ego 冷启动+重型 SPA），默认 180s 不够
        self.call_timeout = int(spec.get("call_timeout", 180))
        self.proc = subprocess.Popen(
            [spec["command"]] + spec.get("args", []),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, bufsize=1, env={**os.environ, **spec.get("env", {})})
        self._id = 0
        self._send({"jsonrpc": "2.0", "id": self._next(), "method": "initialize",
                    "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                               "clientInfo": {"name": "foreman-kernel", "version": "1"}}})
        self._recv(self._id)
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _next(self):
        self._id += 1
        return self._id

    def _send(self, obj):
        self.proc.stdin.write(json.dumps(obj) + "\n")
        self.proc.stdin.flush()

    def _recv(self, want_id, timeout=120):
        t0 = time.time()
        while time.time() - t0 < timeout:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError(f"MCP {self.name} 通道断了")
            try:
                m = json.loads(line)
            except json.JSONDecodeError:
                continue
            if m.get("id") == want_id:
                return m
        raise RuntimeError(f"MCP {self.name} {timeout}s 未响应")

    def list_tools(self):
        self._send({"jsonrpc": "2.0", "id": self._next(), "method": "tools/list"})
        m = self._recv(self._id)
        return m.get("result", {}).get("tools", [])

    def call(self, tool, arguments, timeout=None):
        self._send({"jsonrpc": "2.0", "id": self._next(), "method": "tools/call",
                    "params": {"name": tool, "arguments": arguments or {}}})
        m = self._recv(self._id, timeout or self.call_timeout)
        content = m.get("result", {}).get("content", [])
        texts = [c.get("text", "") for c in content if isinstance(c, dict)]
        return "\n".join(t for t in texts if t) or json.dumps(m.get("result", m), ensure_ascii=False)[:2000]

    def close(self):
        try:
            self.proc.kill()
        except OSError:
            pass


def _w2m_home():
    """基建根目录：.env → 环境变量 → 通用缺省（~/foreman-infra，分发到任意机器都成立）。"""
    env = _env()
    return Path(env.get("FOREMAN_W2M_HOME") or os.environ.get("FOREMAN_W2M_HOME")
                or (Path.home() / "foreman-infra")).resolve()


def _safe_read(path):
    p = Path(path).expanduser().resolve()
    w2m = _w2m_home()
    if not (str(p).startswith(str(ROOT)) or str(p).startswith(str(w2m))):
        return "拒绝：只允许读仓库与基建目录"
    if re.search(r"\.env$|password|secret|credential|shared-session", p.name, re.I):
        return "拒绝：凭据类文件不读"
    try:
        return p.read_text(errors="replace")[:40000]
    except OSError as e:
        return f"读取失败: {e}"


def _safe_write(path, content, append=False):
    p = Path(path).expanduser().resolve()
    # 基建 outputs/ 放行是给采集节点写 HANDOFF 交接书用的；work/（venv、会话、凭据）仍然禁写
    if not (str(p).startswith(str(ROOT / "tasks")) or str(p).startswith(str(ROOT / "state"))
            or str(p).startswith(str(_w2m_home() / "outputs"))):
        return "拒绝：只允许写 tasks/、state/ 与基建 outputs/ 之下"
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        with p.open("a" if append else "w") as f:
            f.write(content)
        return f"已写入 {p}（{len(content)} 字）"
    except OSError as e:
        return f"写入失败: {e}"


def run(prompt, mcp_servers=None, tool_allow=None, model=None,
        timeout=900, max_steps=30, max_tokens=8000, browser=False,
        mcp_inline=None, extra_tools=None):
    """tool-use 循环。mcp_servers=要挂的服务器名列表（查 state/mcp-office.json）；
    tool_allow=工具名白名单（None=该服务器全部非 submit 工具）；browser=True 挂浏览器三件
    （open/read/act，Playwright，key-only 第②块）；mcp_inline={名: spec} 按任务临时挂的
    服务器（不经配置文件，如 web2mcp 探查面，key-only 第③块）；extra_tools=本地工具列表
    [{name, description, parameters, fn}]，fn 接收参数 dict 返回字符串。返回 (code, 最终文本)。"""
    env = _env()
    base = env.get("FOREMAN_GATEWAY_BASE", "").rstrip("/")
    key = env.get("FOREMAN_GATEWAY_KEY", "")
    if not (base and key):
        return 1, "网关未配置（FOREMAN_GATEWAY_BASE/KEY）"
    # 备用机房（2026-11-10 用户拍板：11-06~09 断粮=主网关单域名抖动，183 个模型一起失联。
    # 模型冗余早有、机房冗余没有）：FOREMAN_GATEWAY_BASE2/KEY2 配第二家 OpenAI 兼容端点，
    # 主端点连接类故障重试耗尽后整轮切备用。未配则维持单机房。
    endpoints = [(base, key)]
    base2 = env.get("FOREMAN_GATEWAY_BASE2", "").rstrip("/")
    key2 = env.get("FOREMAN_GATEWAY_KEY2", "")
    if base2 and key2:
        endpoints.append((base2, key2))
    model = model or env.get("FOREMAN_EXEC_MODEL") or "claude-opus-5-5"
    sessions, tools, dispatch = {}, [], {}
    try:
        try:
            specs = json.load(open(CFG))["mcpServers"]
        except (OSError, KeyError, json.JSONDecodeError):
            specs = {}
        specs.update(mcp_inline or {})
        names = list(mcp_servers or []) + [n for n in (mcp_inline or {})
                                           if n not in (mcp_servers or [])]
        for name in names:
            if name not in specs:
                continue
            s = MCPSession(name, specs[name])
            sessions[name] = s
            for t in s.list_tools():
                tn = t.get("name", "")
                if tool_allow is not None and tn not in tool_allow:
                    continue
                if tool_allow is None and re.search(r"submit|delete|write", tn, re.I):
                    continue  # 白名单缺省不含写操作
                fq = f"{name}__{tn}"[:64].replace("-", "_")
                dispatch[fq] = (s, tn)
                tools.append({"type": "function", "function": {
                    "name": fq, "description": (t.get("description") or tn)[:800],
                    "parameters": t.get("inputSchema") or {"type": "object", "properties": {}}}})
        if browser:
            from adapters import browser_tools as _bt
            for fq, desc, params in [
                ("browser_open", "打开一个网址（疑似登录墙会提示走登录接力）",
                 {"type": "object", "properties": {"url": {"type": "string"}},
                  "required": ["url"]}),
                ("browser_read", "读当前页面：what=text 返回正文；what=links 返回可点元素清单（带序号）",
                 {"type": "object", "properties": {"what": {"type": "string",
                  "enum": ["text", "links"]}}}),
                ("browser_act", "操作当前页：action=click/fill/press；click 的 target 用 links 序号或可见文字；凭据字段和钱/删除按钮会被拒绝",
                 {"type": "object", "properties": {"action": {"type": "string"},
                  "target": {"type": "string"}, "value": {"type": "string"}},
                  "required": ["action"]}),
            ]:
                tools.append({"type": "function", "function":
                              {"name": fq, "description": desc, "parameters": params}})
        local_fns = {}
        for et in (extra_tools or []):
            local_fns[et["name"]] = et["fn"]
            tools.append({"type": "function", "function": {
                "name": et["name"], "description": (et.get("description") or et["name"])[:800],
                "parameters": et.get("parameters") or {"type": "object", "properties": {}}}})
        for fq, desc, params in [
            ("read_file", "读一个文件（仓库/基建目录内，凭据类拒绝）",
             {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}),
            ("write_file", "写文件（只允许 tasks/ 与 state/ 之下）",
             {"type": "object", "properties": {"path": {"type": "string"},
              "content": {"type": "string"}, "append": {"type": "boolean"}},
              "required": ["path", "content"]}),
        ]:
            tools.append({"type": "function", "function":
                          {"name": fq, "description": desc, "parameters": params}})
        messages = [{"role": "user", "content": CEILING + "\n" + prompt}]
        deadline = time.time() + timeout
        for _ in range(max_steps):
            if time.time() > deadline:
                return 124, "内核超时"
            body = {"model": model, "max_tokens": max_tokens,
                    "messages": messages, "tools": tools}
            # 连接类瞬时故障重试（2026-11-03），主端点重试耗尽后切备用机房（2026-11-10）
            d = None
            last_err = None
            for ep_i, (ep_base, ep_key) in enumerate(endpoints):
                req = urllib.request.Request(ep_base + "/v1/chat/completions",
                    data=json.dumps(body).encode(),
                    headers={"Content-Type": "application/json",
                             "Authorization": f"Bearer {ep_key}"})
                for attempt in range(3):
                    try:
                        with urllib.request.urlopen(
                                req, timeout=min(300, max(30, deadline - time.time()))) as r:
                            d = json.loads(r.read())
                        break
                    except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as e:
                        last_err = e
                        if attempt == 2 or time.time() > deadline:
                            break
                        print(f"内核网关连接失败（{type(e).__name__}），{2 * (attempt + 1)}s 后重试")
                        time.sleep(2 * (attempt + 1))
                if d is not None:
                    if ep_i:
                        print("主网关不可达，本轮已走备用机房")
                    break
                if ep_i + 1 < len(endpoints) and time.time() < deadline:
                    print("主网关重试耗尽，切备用机房")
            if d is None:
                raise last_err if last_err else OSError("网关全部端点不可达")
            msg = d["choices"][0]["message"]
            calls = msg.get("tool_calls") or []
            if not calls:
                return 0, msg.get("content") or ""
            messages.append(msg)
            for c in calls:
                fn = c["function"]["name"]
                try:
                    args = json.loads(c["function"].get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {}
                if fn == "browser_open":
                    from adapters import browser_tools as _bt
                    out = _bt.browser_open(args.get("url", ""))
                elif fn == "browser_read":
                    from adapters import browser_tools as _bt
                    out = _bt.browser_read(args.get("what", "text"))
                elif fn == "browser_act":
                    from adapters import browser_tools as _bt
                    out = _bt.browser_act(args.get("action", ""), args.get("target", ""),
                                          args.get("value", ""))
                elif fn == "read_file":
                    out = _safe_read(args.get("path", ""))
                elif fn == "write_file":
                    out = _safe_write(args.get("path", ""), args.get("content", ""),
                                      bool(args.get("append")))
                elif fn in local_fns:
                    try:
                        out = local_fns[fn](args)
                    except Exception as e:
                        out = f"本地工具失败: {type(e).__name__}: {str(e)[:160]}"
                elif fn in dispatch:
                    s, tn = dispatch[fn]
                    try:
                        out = s.call(tn, args)
                    except Exception as e:
                        out = f"工具调用失败: {e}"
                else:
                    out = f"未知工具 {fn}"
                messages.append({"role": "tool", "tool_call_id": c.get("id", fn),
                                 "content": str(out)[:30000]})
        return 1, "内核步数用尽（max_steps）"
    except Exception as e:
        return 1, f"内核失败: {type(e).__name__}: {str(e)[:160]}"
    finally:
        for s in sessions.values():
            s.close()
        try:
            from adapters import browser_tools as _bt
            _bt.close()
        except Exception:
            pass

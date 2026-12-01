"""网关执行端（2026-11-01：Codex 断粮备援，用户自备的多模型网关）。

OpenAI 兼容 /v1/chat/completions。配置跟用户走：base/key/model 现读 foreman/.env
（FOREMAN_GATEWAY_BASE / FOREMAN_GATEWAY_KEY / FOREMAN_CHECKER_MODEL），
绝不写死、绝不进日志、绝不进 git。每次调用自动前置天花板铁律。
纯文本推理端——不碰文件不上网：材料由调用方喂入，产出由调用方落盘。
"""
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ceiling import CEILING  # noqa: E402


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


def available():
    e = _env()
    return bool(e.get("FOREMAN_GATEWAY_BASE") and e.get("FOREMAN_GATEWAY_KEY"))


def run(prompt, timeout=600, model=None, max_tokens=8000):
    """一次调用，返回 (code, text)。code 0=成功。失败信息不含 key。"""
    e = _env()
    base, key = e.get("FOREMAN_GATEWAY_BASE", "").rstrip("/"), e.get("FOREMAN_GATEWAY_KEY", "")
    if not (base and key):
        return 1, "网关未配置（.env 的 FOREMAN_GATEWAY_BASE/KEY）"
    model = model or e.get("FOREMAN_CHECKER_MODEL") or "claude-opus-5-5"
    body = {"model": model, "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": CEILING + "\n" + prompt}]}
    req = urllib.request.Request(base + "/v1/chat/completions",
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read())
        return 0, (d["choices"][0]["message"].get("content") or "")
    except Exception as ex:
        return 1, f"网关调用失败: {type(ex).__name__}: {str(ex)[:160]}"

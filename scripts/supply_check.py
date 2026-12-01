#!/usr/bin/env python3
"""供应链哨兵（2026-11-10 用户拍板，11-06~09 断粮三天才被发现的解药）。
每小时体检四条线：主网关（含备用槽）、代理、Telegram、Codex 额度旗。
状态翻转（通↔断）立刻报：Telegram 可达走 bot notify；不可达用 macOS 本机通知兜底。
状态存 state/供应链.json，看板头部红条同读此文件。纯标准库。"""
import json
import subprocess
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE_F = ROOT / "state" / "供应链.json"
ENV = {}
for ln in (ROOT / ".env").read_text().splitlines():
    if "=" in ln and not ln.strip().startswith("#"):
        k, v = ln.split("=", 1)
        ENV[k.strip()] = v.strip()


def probe(url, headers=None, timeout=12):
    """可达性探测：拿到任何 HTTP 状态码都算线路通（403/404 也证明机房活着）。"""
    t0 = time.time()
    try:
        req = urllib.request.Request(url, headers=headers or {})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return True, f"{r.status} {time.time()-t0:.1f}s"
    except urllib.error.HTTPError as e:
        return True, f"{e.code} {time.time()-t0:.1f}s"
    except Exception as e:
        return False, f"{type(e).__name__}"


def check():
    res = {}
    base = ENV.get("FOREMAN_GATEWAY_BASE", "").rstrip("/")
    if base:
        ok, note = probe(base + "/v1/models",
                         {"Authorization": "Bearer " + ENV.get("FOREMAN_GATEWAY_KEY", "")})
        res["网关主"] = {"up": ok, "note": note}
    base2 = ENV.get("FOREMAN_GATEWAY_BASE2", "").rstrip("/")
    if base2:
        ok, note = probe(base2 + "/v1/models",
                         {"Authorization": "Bearer " + ENV.get("FOREMAN_GATEWAY_KEY2", "")})
        res["网关备用"] = {"up": ok, "note": note}
    ok, note = probe("https://sub.clinx.work/")
    res["代理clinx"] = {"up": ok, "note": note}
    tok = ENV.get("TELEGRAM_BOT_TOKEN", "")
    if tok:
        ok, note = probe(f"https://api.telegram.org/bot{tok}/getMe")
        res["Telegram"] = {"up": ok, "note": note}
    flag = ROOT / "state" / "codex额度死亡.txt"
    res["Codex额度"] = {"up": not (flag.exists() and
                                   time.time() - flag.stat().st_mtime < 24 * 3600),
                        "note": "旗新鲜" if flag.exists() else "无旗"}
    return res


def alert(text):
    """翻转告警：Telegram 优先，失败落 macOS 本机通知（断网时也能到眼前）。"""
    try:
        r = subprocess.run(["python3", str(ROOT / "bot.py"), "notify", text],
                           capture_output=True, text=True, timeout=60)
        if r.returncode == 0:
            return
    except Exception:
        pass
    try:
        safe = text.replace('"', "'")[:180]
        subprocess.run(["osascript", "-e",
                        f'display notification "{safe}" with title "领班·供应链"'],
                       capture_output=True, timeout=10)
    except Exception:
        pass


def main():
    now = check()
    prev = {}
    if STATE_F.exists():
        try:
            prev = json.loads(STATE_F.read_text()).get("lines", {})
        except json.JSONDecodeError:
            pass
    flips = []
    for name, st in now.items():
        was = prev.get(name, {}).get("up")
        if was is not None and was != st["up"]:
            flips.append(f"{'✅' if st['up'] else '🔴'} {name} {'恢复' if st['up'] else '断了'}（{st['note']}）")
    STATE_F.write_text(json.dumps(
        {"ts": time.strftime("%Y-%m-%d %H:%M"), "lines": now}, ensure_ascii=False, indent=1))
    down = [n for n, s in now.items() if not s["up"]]
    if flips:
        # Telegram 恢复时补发待发队列（网络抖动期间没发出去的推送别丢）
        if any("Telegram 恢复" in f for f in flips):
            try:
                subprocess.run(["python3", str(ROOT / "bot.py"), "flush-pending"],
                               capture_output=True, timeout=120)
            except Exception:
                pass
        alert("供应链状态变化：\n" + "\n".join(flips)
              + (f"\n当前仍断：{'、'.join(down)}" if down else "\n四线全通。"))
        print("FLIP", flips)
    else:
        print("steady", {n: s["up"] for n, s in now.items()})


if __name__ == "__main__":
    main()

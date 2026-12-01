"""Telegram 渠道适配：传输层原语。

渠道契约（第 2 刀 · 2026-10-20）——任何新渠道（微信/飞书/Slack）要提供的能力：
  api(token, method, payload)          发送类动作：文字、按钮卡、编辑、置顶都走它
  api_upload(token, method, payload, field, path)   发文件/图片
  poll(token)                          拉一批新事件（文字、按钮回调、图片），自动推进游标
  download_file(token, file_id, dest_dir)           把用户发来的文件落到本地

bot.py 里的业务逻辑（验收卡、任务消息线、置顶面板、项目档案备忘）只通过这几个
原语和渠道说话；换渠道 = 换掉本模块的实现，事件的字段形状对齐 Telegram 的
message/callback_query 即可（这是当前的事件模型，下一步再抽象成渠道无关的）。
"""
import json
import mimetypes
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "state"


def _request(req, timeout, retries=3):
    """发请求，连接层故障自动重试。本地代理（MonoProxy）过载时会间歇性拒绝连接，
    不重试的话'收到消息但回复丢了'。宁可偶尔重复发一条，也不丢消息。
    每次都重新读系统代理设置：urlopen 的默认 opener 会在进程首次请求时把代理
    做一次性快照，常驻进程启动时代理恰好没开就会永远直连（No route to host），
    代理恢复了也救不回来。"""
    for i in range(retries + 1):
        try:
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler(urllib.request.getproxies())
            )
            with opener.open(req, timeout=timeout) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError:
            raise  # Telegram 明确拒绝（4xx/5xx），重试没有意义
        except (urllib.error.URLError, OSError) as e:
            if i >= retries:
                raise
            print(f"连接失败（{e}），{2 * (i + 1)} 秒后第 {i + 1} 次重试")
            time.sleep(2 * (i + 1))


def api(token, method, payload=None, timeout=35):
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = json.dumps(payload or {}).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    body = _request(req, timeout)
    if not body.get("ok"):
        raise RuntimeError(f"Telegram API {method} 失败: {body}")
    return body["result"]


def api_upload(token, method, payload, field, path):
    """multipart/form-data 上传文件（sendDocument / sendPhoto）。"""
    boundary = uuid.uuid4().hex
    parts = []
    for k, v in payload.items():
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
        )
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    parts.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; "
        f"filename=\"{path.name}\"\r\nContent-Type: {mime}\r\n\r\n".encode()
    )
    parts.append(path.read_bytes())
    parts.append(f"\r\n--{boundary}--\r\n".encode())
    body = b"".join(parts)
    url = f"https://api.telegram.org/bot{token}/{method}"
    req = urllib.request.Request(
        url, data=body, headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}
    )
    result = _request(req, timeout=120)
    if not result.get("ok"):
        raise RuntimeError(f"Telegram API {method} 失败: {result}")
    return result["result"]


def get_offset():
    f = STATE / "offset.txt"
    return int(f.read_text()) if f.exists() else 0


def set_offset(v):
    (STATE / "offset.txt").write_text(str(v))


def poll(token):
    """长轮询一批更新，自动推进 offset。
    本地代理（127.0.0.1:8118）会掐断 60 秒的长连接导致大量'轮询出错'空等，
    所以长轮询压到 20 秒、客户端 30 秒兜底，在代理容忍范围内干净返回。"""
    updates = api(token, "getUpdates", {"offset": get_offset(), "timeout": 20}, timeout=30)
    if updates:
        set_offset(updates[-1]["update_id"] + 1)
    return updates


def download_file(token, file_id, dest_dir):
    """下载 Telegram 文件到目录，返回 Path 或 None。代理现读现建，同 _request 的教训。"""
    try:
        info = api(token, "getFile", {"file_id": file_id}, timeout=30)
        fp = info["file_path"]
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / (datetime.now().strftime("%m%d%H%M%S") + "-" + Path(fp).name)
        url = f"https://api.telegram.org/file/bot{token}/{fp}"
        for i in range(3):
            try:
                opener = urllib.request.build_opener(
                    urllib.request.ProxyHandler(urllib.request.getproxies()))
                with opener.open(urllib.request.Request(url), timeout=60) as resp:
                    dest.write_bytes(resp.read())
                return dest
            except (urllib.error.URLError, OSError):
                if i >= 2:
                    raise
                time.sleep(2)
    except Exception as e:
        print("下载图片失败:", e)
        return None

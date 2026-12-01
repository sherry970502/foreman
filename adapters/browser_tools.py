"""内核浏览器工具（2026-11-01，key-only 路线第②块）：open / read / act 三件。

给 API 内核当浏览器手脚，基于 Playwright（pip 可装，无需 ego/Codex）。
持久档案存 state/浏览器档案/——登录态归用户：首次遇到登录墙按登录接力
停下找人，绝不代输凭据。Playwright 未安装时每个工具返回安装指引（长嘴原则）。
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "state" / "浏览器档案"
_pw = None
_ctx = None
_page = None

MISSING = ("Playwright 未安装。装法：pip3 install --user playwright && "
           "python3 -m playwright install chromium（装机脚本会自动做）")


def _ensure():
    global _pw, _ctx, _page
    if _page is not None:
        return None
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return MISSING
    PROFILE.mkdir(parents=True, exist_ok=True)
    _pw = sync_playwright().start()
    # 自带 Chromium 没下成（169MB 在弱网机器上常挂）时回退驱动系统 Chrome：
    # channel="chrome" 用的是独立档案目录（state/浏览器档案），不碰用户真实配置
    try:
        _ctx = _pw.chromium.launch_persistent_context(str(PROFILE), headless=True)
    except Exception:
        try:
            _ctx = _pw.chromium.launch_persistent_context(
                str(PROFILE), headless=True, channel="chrome")
        except Exception as e:
            _pw.stop()
            _pw = None
            return f"浏览器启动失败（自带 Chromium 未装且系统 Chrome 不可用）: {str(e)[:120]}"
    _page = _ctx.pages[0] if _ctx.pages else _ctx.new_page()
    return None


def browser_open(url):
    """打开网址，返回落地后的标题与网址（含重定向结果）。"""
    err = _ensure()
    if err:
        return err
    try:
        _page.goto(url, timeout=30000, wait_until="domcontentloaded")
        _page.wait_for_timeout(800)
        title = _page.title()
        landed = _page.url
        hint = ""
        if re.search(r"login|signin|登录|认证", (title + landed), re.I):
            hint = "\n【疑似登录墙】按登录接力规则：停下、报告需要用户登录，绝不输入凭据。"
        return f"已打开：{title} | {landed}{hint}"
    except Exception as e:
        return f"打开失败: {type(e).__name__}: {str(e)[:120]}"


def browser_read(what="text"):
    """读当前页：what=text（正文文本）/ links（可点元素清单，带序号）。"""
    err = _ensure()
    if err:
        return err
    try:
        if what == "links":
            items = _page.eval_on_selector_all(
                "a, button, [role=button], input[type=submit]",
                "els => els.slice(0, 120).map((e, i) => "
                "`${i}| ${(e.innerText || e.value || e.ariaLabel || '').trim().slice(0, 40)}`)")
            return "\n".join(x for x in items if x.split("|", 1)[1].strip())[:8000] or "（无可点元素）"
        body = _page.inner_text("body")
        return re.sub(r"\n{3,}", "\n\n", body)[:20000] or "（空页面）"
    except Exception as e:
        return f"读取失败: {type(e).__name__}: {str(e)[:120]}"


def browser_act(action, target="", value=""):
    """操作当前页。action=click（target=browser_read links 给的序号或可见文字）/
    fill（target=输入框可见名或占位符，value=要填内容）/ press（value=Enter 等按键）。
    铁律：登录、密码、验证码字段一律拒绝；付款/删除类按钮拒绝点击。"""
    err = _ensure()
    if err:
        return err
    if re.search(r"密码|password|验证码|captcha", target + value, re.I):
        return "拒绝：凭据字段不代填（登录接力找用户）"
    if action == "click" and re.search(r"付款|支付|充值|删除|转账", target):
        return "拒绝：天花板铁律——钱和删除不自动碰"
    try:
        if action == "click":
            if target.isdigit():
                els = _page.query_selector_all("a, button, [role=button], input[type=submit]")
                i = int(target)
                if i >= len(els):
                    return f"序号 {target} 超界（共 {len(els)}）"
                els[i].click()
            else:
                _page.get_by_text(target, exact=False).first.click()
            _page.wait_for_timeout(1000)
            return f"已点击，现在在：{_page.title()} | {_page.url}"
        if action == "fill":
            _page.get_by_placeholder(target).or_(_page.get_by_label(target)).first.fill(value)
            return f"已填入「{target}」"
        if action == "press":
            _page.keyboard.press(value or "Enter")
            _page.wait_for_timeout(800)
            return f"已按 {value or 'Enter'}，现在在：{_page.title()}"
        return f"未知动作 {action}（支持 click/fill/press）"
    except Exception as e:
        return f"操作失败: {type(e).__name__}: {str(e)[:120]}"


def close():
    global _pw, _ctx, _page
    try:
        if _ctx:
            _ctx.close()
        if _pw:
            _pw.stop()
    except Exception:
        pass
    _pw = _ctx = _page = None

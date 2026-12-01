#!/usr/bin/env python3
"""足迹扫描（体验设计 v0.3 §5 第 0 分钟，2026-10-31）：只看去向，不读内容。

扫三样：浏览器常去域名（近30天，按访问量）、书签结构（只取文件夹名和域名）、
最近常用文件（只取文件名和目录，不读内容）。输出 JSON 到 stdout 或 --out 文件。
铁律：本脚本必须在用户明确按下「可以」之后才被调用（onboard-scan 负责把关）；
绝不读页面内容、文件内容、表单数据、密码库。
用法：footprint_scan.py [--chrome-dir DIR] [--days 30] [--out FILE]
（--chrome-dir 供测试沙盒注入假数据）
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

HOME = Path.home()
# Chromium 系全家：根目录下的 Default / Profile N 都算一个 profile
CHROMIUM_ROOTS = {
    "Chrome": HOME / "Library/Application Support/Google/Chrome",
    "Edge": HOME / "Library/Application Support/Microsoft Edge",
    "Brave": HOME / "Library/Application Support/BraveSoftware/Brave-Browser",
    "Arc": HOME / "Library/Application Support/Arc/User Data",
    "Vivaldi": HOME / "Library/Application Support/Vivaldi",
    "ego lite": HOME / "Library/Application Support/ego lite",
}
SAFARI_DB = HOME / "Library/Safari/History.db"
FIREFOX_ROOT = HOME / "Library/Application Support/Firefox/Profiles"


def chromium_profiles():
    for name, root in CHROMIUM_ROOTS.items():
        if not root.exists():
            continue
        for p in root.iterdir():
            if p.is_dir() and (p.name == "Default" or p.name.startswith("Profile")) \
                    and (p / "History").exists():
                yield f"{name}/{p.name}", p


def scan_safari(days):
    """Safari：history_items/history_visits，Core Data 纪元（2001-01-01 起的秒）。
    「不存在」可以静默；「存在但没权限」必须长嘴（用户 2026-11-01 原话）——
    返回 "RESTRICTED" 哨兵，由上游引导用户开完全磁盘访问权限。"""
    if not SAFARI_DB.exists():
        return {}
    try:
        with open(SAFARI_DB, "rb") as f:
            f.read(16)
    except PermissionError:
        return "RESTRICTED"
    except OSError:
        return {}
    domains = Counter()
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
        try:
            shutil.copyfile(SAFARI_DB, tmp.name)
            conn = sqlite3.connect(tmp.name)
            cutoff = (datetime.now() - datetime(2001, 1, 1) - timedelta(days=days)).total_seconds()
            for (url, cnt) in conn.execute(
                    "SELECT i.url, COUNT(*) FROM history_items i JOIN history_visits v "
                    "ON v.history_item=i.id WHERE v.visit_time > ? GROUP BY i.url", (cutoff,)):
                d = urlparse(url).netloc
                if d:
                    domains[d] += cnt
            conn.close()
        except (sqlite3.Error, OSError, PermissionError):
            return {}
        finally:
            os.unlink(tmp.name)
    return dict(domains.most_common(30))


def scan_firefox(days):
    """Firefox：moz_places，last_visit_date 为 1970 起微秒。"""
    if not FIREFOX_ROOT.exists():
        return {}
    domains = Counter()
    for prof in FIREFOX_ROOT.iterdir():
        db = prof / "places.sqlite"
        if not db.exists():
            continue
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
            try:
                shutil.copyfile(db, tmp.name)
                conn = sqlite3.connect(tmp.name)
                cutoff = (datetime.now() - timedelta(days=days)).timestamp() * 1_000_000
                for (url, cnt) in conn.execute(
                        "SELECT url, visit_count FROM moz_places WHERE last_visit_date > ?",
                        (cutoff,)):
                    d = urlparse(url).netloc
                    if d:
                        domains[d] += cnt or 1
                conn.close()
            except (sqlite3.Error, OSError):
                continue
            finally:
                os.unlink(tmp.name)
    return dict(domains.most_common(30))


def arg(name, default=None):
    if name in sys.argv:
        return sys.argv[sys.argv.index(name) + 1]
    return default


def scan_history(profile_dir, days):
    """Chromium 系 History 库：域名访问计数。库被浏览器锁着，拷到临时文件再读。"""
    hist = Path(profile_dir) / "History"
    if not hist.exists():
        return {}
    domains = Counter()
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
        shutil.copyfile(hist, tmp.name)
        try:
            conn = sqlite3.connect(tmp.name)
            # Chromium 时间戳：1601-01-01 起的微秒
            cutoff = (datetime(1601, 1, 1) + timedelta(
                days=(datetime.now() - datetime(1601, 1, 1)).days - days)).toordinal()
            cutoff_us = (datetime.now() - datetime(1601, 1, 1) - timedelta(days=days)
                         ).total_seconds() * 1_000_000
            for (url, cnt) in conn.execute(
                    "SELECT url, visit_count FROM urls WHERE last_visit_time > ?", (cutoff_us,)):
                d = urlparse(url).netloc
                if d:
                    domains[d] += cnt
            conn.close()
        except sqlite3.Error:
            pass
        finally:
            os.unlink(tmp.name)
    return dict(domains.most_common(30))


def scan_bookmarks(profile_dir):
    """书签：只取文件夹名和域名，不取标题正文。"""
    bm = Path(profile_dir) / "Bookmarks"
    if not bm.exists():
        return []
    out = []

    def walk(node, folder=""):
        if node.get("type") == "folder":
            for c in node.get("children", []):
                walk(c, node.get("name", ""))
        elif node.get("type") == "url":
            d = urlparse(node.get("url", "")).netloc
            if d:
                out.append({"folder": folder, "domain": d})

    try:
        data = json.loads(bm.read_text())
        for root in data.get("roots", {}).values():
            if isinstance(root, dict):
                walk(root)
    except (json.JSONDecodeError, OSError):
        pass
    return out[:60]


def scan_recent_files(days):
    """最近常用文件：mdfind 只拿路径（文件名+目录+扩展名），不读内容。
    返回 {常用目录: 计数} 和 {文件类型: 计数}，供门地图提议文件夹门。"""
    try:
        r = subprocess.run(
            ["mdfind", "-onlyin", str(HOME),
             f"kMDItemLastUsedDate >= $time.now(-{days * 86400})"],
            capture_output=True, text=True, timeout=30)
        paths = [p for p in r.stdout.splitlines()
                 if not any(seg.startswith(".") for seg in p.split("/"))][:400]
        dirs = Counter(str(Path(p).parent).replace(str(HOME), "~") for p in paths)
        exts = Counter(Path(p).suffix.lower() for p in paths if Path(p).suffix)
        return dict(dirs.most_common(15)), dict(exts.most_common(10))
    except (subprocess.SubprocessError, OSError):
        return {}, {}


def main():
    days = int(arg("--days", "30"))
    chrome_override = arg("--chrome-dir")
    report = {"生成于": datetime.now().strftime("%Y-%m-%d %H:%M"),
              "窗口天数": days, "浏览器": {}, "书签": [], "常用目录": {}}
    if chrome_override:
        report["浏览器"]["测试"] = scan_history(Path(chrome_override), days)
        report["书签"] += scan_bookmarks(Path(chrome_override))
    else:
        for label, p in chromium_profiles():
            hist = scan_history(p, days)
            if hist:
                report["浏览器"][label] = hist
            report["书签"] += scan_bookmarks(p)
        safari = scan_safari(days)
        if safari == "RESTRICTED":
            report.setdefault("受限", []).append(
                "Safari（历史库被系统隐私保护，需要给终端开「完全磁盘访问权限」）")
        elif safari:
            report["浏览器"]["Safari"] = safari
        firefox = scan_firefox(days)
        if firefox:
            report["浏览器"]["Firefox"] = firefox
        report["常用目录"], report["文件类型"] = scan_recent_files(min(days, 7))
    text = json.dumps(report, ensure_ascii=False, indent=1)
    out = arg("--out")
    if out:
        Path(out).write_text(text)
        print(f"足迹报告已写 {out}")
    else:
        print(text)


if __name__ == "__main__":
    main()

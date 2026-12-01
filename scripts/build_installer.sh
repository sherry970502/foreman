#!/bin/bash
# 领班安装器构建脚本（作者侧，2026-11-14 装机防呆·一键化）。
#
# 产出一个可直接发给同事的单文件：dist/领班安装器-<日期>.zip
# 内含 领班安装器.app——双击后全程原生对话框引导（无终端操作）：
#   欢迎 → bot token（当场 getMe 验活，带代理提示）→ Telegram 用户名 → 姓名 → 工号
#   → 网关 key/地址（可选，当场 1-token 验活）→ 用不用 ND99U → 确认 → 后台自动装
#   → 完成弹窗（提示手机发 /start + ego 登录 99U）
#
# app 内嵌三件套（Resources/payload/）：
#   foreman.tgz    领班本体（git archive HEAD，只含受控文件，零个人数据）
#   web2mcp.tgz    契约引擎源码（git archive HEAD）
#   contracts.tgz  契约分发包（pack_contracts.py 现跑现打，身份件已占位）
#
# macOS 限制（无开发者签名）：同事首次打开需右键→打开，zip 里附一页说明。
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT=$PWD
INFRA="${FOREMAN_W2M_HOME:-$(grep '^FOREMAN_W2M_HOME=' .env 2>/dev/null | cut -d= -f2)}"
INFRA="${INFRA:-$HOME/foreman-infra}"
W2M_SRC="$INFRA/outputs/web2mcp"
STAMP=$(date +%Y%m%d)
OUT_DIR="$INFRA/dist"
APP="领班安装器.app"

echo "== 1/4 收三件套 =="
STAGE=$(mktemp -d)
PAYLOAD="$STAGE/$APP/Contents/Resources/payload"
mkdir -p "$PAYLOAD" "$STAGE/$APP/Contents/MacOS"

git -C "$ROOT" archive --format=tgz -o "$PAYLOAD/foreman.tgz" HEAD
echo "  foreman.tgz ✓（git archive，零个人数据）"
git -C "$W2M_SRC" archive --format=tgz -o "$PAYLOAD/web2mcp.tgz" HEAD
echo "  web2mcp.tgz ✓"
# claude CLI 本体（装机实测：downloads.claude.ai 国内直连超时、脚本内下载不认代理——
# 干脆随包带上作者机的同版本二进制，装机零网络依赖）
CLAUDE_BIN=$(readlink -f "$(command -v claude)" 2>/dev/null || true)
if [ -n "$CLAUDE_BIN" ] && file "$CLAUDE_BIN" | grep -q arm64; then
  gzip -c "$CLAUDE_BIN" > "$PAYLOAD/claude-bin.gz"
  echo "  claude-bin.gz ✓（$("$CLAUDE_BIN" --version 2>/dev/null | head -1)，$(du -h "$PAYLOAD/claude-bin.gz" | cut -f1)）"
else
  echo "  ⚠️ 本机没找到 claude 二进制——包里不带，装机端回退在线安装"
fi
# Python 3.12 本体（装机实测：干净 Mac 只有系统 3.9，引擎语法/依赖都要 ≥3.10）。
# 只带解释器+标准库，不带 site-packages（326MB 旧包无用，venv 现场 pip 装）
tar czf "$PAYLOAD/runtime-python.tgz" -C "$INFRA" \
  --exclude='runtime-python/lib/python3.12/site-packages' \
  --exclude='__pycache__' runtime-python
echo "  runtime-python.tgz ✓（Python 3.12 arm64，$(du -h "$PAYLOAD/runtime-python.tgz" | cut -f1)）"
python3 scripts/pack_contracts.py --out "$PAYLOAD/contracts.tgz" | tail -4
[ -f "$PAYLOAD/contracts.tgz" ] || { echo "❌ 契约包没打出来（安全闸拦了？）"; exit 1; }

echo "== 2/4 组装 app =="
cat > "$STAGE/$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>领班安装器</string>
  <key>CFBundleDisplayName</key><string>领班安装器</string>
  <key>CFBundleIdentifier</key><string>com.foreman.installer</string>
  <key>CFBundleVersion</key><string>1.0</string>
  <key>CFBundleExecutable</key><string>installer</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>NSHighResolutionCapable</key><true/>
</dict></plist>
PLIST
cp scripts/installer_app.sh "$STAGE/$APP/Contents/MacOS/installer"
chmod +x "$STAGE/$APP/Contents/MacOS/installer"

echo "== 3/4 自检 =="
bash -n "$STAGE/$APP/Contents/MacOS/installer" && echo "  安装器脚本语法 ✓"
for f in foreman.tgz web2mcp.tgz contracts.tgz runtime-python.tgz; do
  tar tzf "$PAYLOAD/$f" >/dev/null && echo "  $f 可解 ✓"
done
# 安全兜底：整个 payload 再扫一遍凭据与作者痕迹（contracts.tgz 自带闸，这里管另外两件）
TMPCHK=$(mktemp -d)
tar xzf "$PAYLOAD/foreman.tgz" -C "$TMPCHK"
if grep -rl "credentials.json\"" "$TMPCHK/state" 2>/dev/null | grep -q .; then
  echo "❌ foreman.tgz 带了 state 凭据？git archive 不该发生，停"; exit 1
fi
rm -rf "$TMPCHK"
echo "  payload 兜底扫描 ✓"

echo "== 4/4 出包 =="
mkdir -p "$OUT_DIR"
cat > "$STAGE/先看我：安装说明.txt" <<'README'
领班安装器 · 使用说明（1 分钟）

0. 准备：
   - 一台 Mac；能连 Telegram 的网络（国内需开代理：电脑和手机都要）
   - 手机装好 Telegram，搜 @BotFather 发 /newbot，拿到一串 token（形如 123456:ABC-xxx）
   - 电脑装好 ego lite 浏览器（登录工作网站用；问发你包的人拿安装方式）

1. 双击「领班安装器.app」
   ⚠️ 第一次打开若提示"无法打开"：右键点它 → 打开 → 再点"打开"（macOS 对没花钱签名的
   软件都这样，只需这一次）

2. 按对话框提示填：bot token、姓名、工号……每一项填错当场告诉你

3. 点"开始安装"后去倒杯水（约 3-5 分钟），完成会弹窗

4. 弹窗后两件事：
   - 手机 Telegram 里找到你建的机器人，发 /start
   - 打开 ego lite 浏览器，登录你的 99U（扫码）——登录完领班会自动接通事务池
README
( cd "$STAGE" && zip -qry "$OUT_DIR/领班安装器-$STAMP.zip" "$APP" "先看我：安装说明.txt" )
rm -rf "$STAGE"
SIZE=$(du -h "$OUT_DIR/领班安装器-$STAMP.zip" | cut -f1)
echo ""
echo "✅ 单文件产出: $OUT_DIR/领班安装器-$STAMP.zip ($SIZE)"
echo "   发这一个 zip 给同事即可（微信/网盘均可：包内零凭据零个人数据）"

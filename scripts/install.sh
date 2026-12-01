#!/bin/bash
# 领班装机脚本 v1（2026-10-31）。幂等：重复跑安全。
#
# 用法：
#   bash scripts/install.sh                     就地安装/自检（venv、配置、launchd）
#   bash scripts/install.sh --migrate <旧基建>  先从旧目录迁移承重部分再安装
#   bash scripts/install.sh --no-launchd        跳过 launchd 安装（调试用）
#   bash scripts/install.sh --contracts <包.tgz> 落位契约分发包（pack_contracts.py 产物）
#                                               并按 .env 工号跑 personalize 回填身份件
#
# 基建位置由 .env 的 FOREMAN_W2M_HOME 决定，缺省 ~/foreman-infra。
# 本脚本绝不处理任何登录态/凭据：会话文件随迁移原样复制，新登录由用户完成。
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT=$PWD
OS=$(uname -s)   # Darwin=mac；Linux=WSL2/原生 Linux（实验性支持，2026-12-02）
sedi(){ if [ "$OS" = "Darwin" ]; then sedi "$@"; else sed -i "$@"; fi; }
INFRA="${FOREMAN_W2M_HOME:-$(grep '^FOREMAN_W2M_HOME=' .env 2>/dev/null | cut -d= -f2)}"
INFRA="${INFRA:-$HOME/foreman-infra}"
MIGRATE_SRC=""; NO_LAUNCHD=0; CONTRACTS_BUNDLE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --migrate) MIGRATE_SRC="$2"; shift 2;;
    --no-launchd) NO_LAUNCHD=1; shift;;
    --contracts) CONTRACTS_BUNDLE="$2"; shift 2;;
    *) echo "未知参数 $1"; exit 2;;
  esac
done

# Telegram token 当场验活（装机防呆）。echo 0=通 1=token错 2=网络不通
tg_check() {
  local code
  code=$(curl -s -m 8 -o /dev/null -w '%{http_code}' "https://api.telegram.org/bot$1/getMe" 2>/dev/null || echo 000)
  case "$code" in 200) echo 0;; 000) echo 2;; *) echo 1;; esac
}

step() { printf '\n== %s ==\n' "$1"; }

step "1/7 依赖检查"
for c in python3 git rsync; do command -v $c >/dev/null || { echo "缺 $c"; exit 1; }; done
# Debian/Ubuntu 裸机常缺 venv 模块——第一步就长嘴，别等建环境时才死（2026-12-02 云上实测）
python3 -c "import ensurepip" 2>/dev/null || {
  echo "缺 python3-venv（建虚拟环境要用）。先装：sudo apt install -y python3-venv python3-pip，再重跑本脚本"; exit 1; }
for c in claude codex ego-browser; do
  if command -v $c >/dev/null || { [ "$c" = claude ] && [ -x "$HOME/.local/bin/claude" ]; }; then
    echo "  $c ✓"
  elif [ "$c" = claude ]; then
    # 代装（2026-12-02）：跑官方安装脚本替用户装，带上系统代理（curl 不认 macOS 系统代理，
    # 11-15 装机实测的坑）。二进制不捆绑进仓：超 GitHub 单文件上限且无再分发授权。
    echo "  claude 缺失（执行引擎）——现在替你装（官方脚本，约 110MB，国内走你的系统代理）……"
    SYSP=$([ "$OS" = "Darwin" ] && scutil --proxy 2>/dev/null | awk '/HTTPSProxy :/{h=$3} /HTTPSPort :/{p=$3} END{if(h&&p)print "http://"h":"p}' || true)
    # 绝不盲管 curl|bash：先落盘验明是脚本再执行（2026-12-02 云上实测：
    # 不受支持地区的 IP 会被 302 到 app-unavailable-in-region 网页，直接管进 bash 就炸）
    CI=$(mktemp); CLOK=0
    if env ${SYSP:+https_proxy="$SYSP"} ${SYSP:+HTTPS_PROXY="$SYSP"} \
         curl -fsSL -o "$CI" https://claude.ai/install.sh 2>/dev/null; then
      if grep -qi '<html' "$CI"; then
        echo "  ⚠️ 下载到的是网页不是安装脚本——你的网络出口在 Claude 不支持的地区。"
        echo "     把代理出口切到受支持地区后重跑本脚本即可；不装也能先装完框架。"
      elif env ${SYSP:+https_proxy="$SYSP"} ${SYSP:+HTTPS_PROXY="$SYSP"} bash "$CI" \
           && { command -v claude >/dev/null || [ -x "$HOME/.local/bin/claude" ]; }; then
        echo "  claude ✓（装在 ~/.local/bin，领班运行时自己找得到）"; CLOK=1
      fi
    fi
    rm -f "$CI"
    [ "$CLOK" = 1 ] || { echo "  （claude 暂缺：装好代理后重跑，或手动 curl -fsSL https://claude.ai/install.sh | bash）"; }
  else echo "  $c 缺失（可选件，功能受限，装好后重跑本脚本）"; fi
done

if [ -n "$MIGRATE_SRC" ]; then
  step "2/7 迁移承重部分：$MIGRATE_SRC → $INFRA"
  mkdir -p "$INFRA/work/web2mcp"
  rsync -a --exclude='__pycache__' --exclude='.pytest_cache' "$MIGRATE_SRC/outputs" "$INFRA/"
  for d in all-contracts-20261026/profiles foreman-three-contracts-20261024/profiles \
           second-batch-20261026/profiles ndim-session-20261025 pinterest-session-20261025 \
           upload-20261027/profile session-foreman login-refresh-20261026 private/office; do
    [ -e "$MIGRATE_SRC/work/web2mcp/$d" ] || continue
    mkdir -p "$INFRA/work/web2mcp/$(dirname $d)"
    rsync -a --exclude='__pycache__' "$MIGRATE_SRC/work/web2mcp/$d" "$INFRA/work/web2mcp/$(dirname $d)/"
  done
  # 自带 Python 发行版（venv 的根，绝不依赖外部缓存目录）
  if [ ! -x "$INFRA/runtime-python/bin/python3.12" ] && [ -d "$MIGRATE_SRC/../../.." ]; then
    RT="$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python"
    [ -d "$RT" ] && rsync -a "$RT/" "$INFRA/runtime-python/"
  fi
  # 修文本配置里的内嵌旧路径
  python3 - "$MIGRATE_SRC" "$INFRA" <<'PYEOF'
import os, sys
old, new = sys.argv[1], sys.argv[2]
fixed = 0
for root, _, files in os.walk(new):
    for fn in files:
        if not fn.endswith((".json", ".yaml", ".cfg", ".toml", ".txt")):
            continue
        p = os.path.join(root, fn)
        try:
            s = open(p, encoding="utf-8").read()
        except (UnicodeDecodeError, OSError):
            continue
        if old in s:
            open(p, "w", encoding="utf-8").write(s.replace(old, new))
            fixed += 1
print(f"  修内嵌路径 {fixed} 个文件")
PYEOF
else
  step "2/7 迁移（跳过，未指定 --migrate）"
fi

step "3/7 Python venv（$INFRA/work/web2mcp/venv）"
# web2mcp 引擎（系统接口层）不在本机时从 GitHub 取——开源装机路；作者/迁移机已有则跳过
if [ ! -d "$INFRA/outputs/web2mcp" ]; then
  echo "  web2mcp 引擎不在本机，从 GitHub 克隆（MIT 开源，只读取用）……"
  mkdir -p "$INFRA/outputs"
  git clone --depth 1 https://github.com/sherry970502/web2mcp "$INFRA/outputs/web2mcp" \
    || { echo "  ❌ 克隆失败（多半是网络/代理）。开好代理重跑本脚本。"; exit 1; }
fi
PY="$INFRA/runtime-python/bin/python3.12"
[ -x "$PY" ] || PY=$(command -v python3.12 || command -v python3)
if ! "$INFRA/work/web2mcp/venv/bin/python" -c "import httpx, web2mcp" 2>/dev/null; then
  "$PY" -m venv "$INFRA/work/web2mcp/venv"
  VPIP="$INFRA/work/web2mcp/venv/bin/python -m pip"
  $VPIP install -q --upgrade pip
  sed "s|\${W2M_HOME}|$INFRA|" config/w2m-requirements.txt | $VPIP install -q -r /dev/stdin
fi
"$INFRA/work/web2mcp/venv/bin/python" -c "import httpx, web2mcp" && echo "  venv ✓"

step "3.5/7 内核浏览器（Playwright——key-only 用户的浏览器手脚）"
if python3 -c "from playwright.sync_api import sync_playwright" 2>/dev/null \
   && python3 -m playwright install --dry-run chromium 2>/dev/null | grep -qv "download"; then
  echo "  已装 ✓"
else
  pip3 install --user -q playwright 2>/dev/null && python3 -m playwright install chromium \
    && echo "  Playwright+Chromium ✓" \
    || { if [ -d "/Applications/Google Chrome.app" ]; then
           echo "  Chromium 169MB 没下成，但检测到系统 Chrome——浏览器工具自动用它（独立档案，不碰你的浏览器配置）✓"
         else
           echo "  Playwright 没装成且无系统 Chrome（不堵装机；跑到浏览器活时会提示补装——长嘴原则）"
         fi; }
fi

step "4/7 .env"
[ -f .env ] || cp .env.example .env
grep -q '^FOREMAN_W2M_HOME=' .env \
  && sedi "s|^FOREMAN_W2M_HOME=.*|FOREMAN_W2M_HOME=$INFRA|" .env \
  || printf '\nFOREMAN_W2M_HOME=%s\n' "$INFRA" >> .env
echo "  FOREMAN_W2M_HOME=$INFRA"
# 引导模式（2026-11-01 自助装机）：终端是交互的且必填项还空着，就问答式补齐
if [ -t 0 ] && ! grep -q '^TELEGRAM_BOT_TOKEN=..*' .env; then
  echo ""
  echo "  还差一个 Telegram 机器人（你的领班专线，1 分钟）："
  echo "  1. 手机打开 Telegram，搜 @BotFather，发 /newbot"
  echo "  2. 随便起个名字；拿到一串 token（形如 123456:ABC-xxx）"
  TK=""
  for _try in 1 2 3; do
    printf "  把 token 粘贴到这里（回车跳过）: "
    read -r TK
    [ -z "$TK" ] && break
    case "$(tg_check "$TK")" in
      0) echo "  token ✓（Telegram 已应答）"; break;;
      1) echo "  ❌ Telegram 说这个 token 不对（getMe 被拒）。核对 @BotFather 给的整串再贴一次。"; TK="";;
      2) echo "  ⚠️ 连不上 api.telegram.org——国内网络需要代理。"
         echo "     开好系统代理（或 export https_proxy=...）后按回车重试；直接回车也可先装完再说。"
         read -r -p "     " _
         if [ "$(tg_check "$TK")" = "0" ]; then echo "  token ✓（代理通了）"; break
         else echo "  还是不通，先带着 token 装完（领班运行时会自动走系统代理，代理开了即恢复）。"; break; fi;;
    esac
  done
  [ -n "$TK" ] && sedi "s|^TELEGRAM_BOT_TOKEN=.*|TELEGRAM_BOT_TOKEN=$TK|" .env
  printf "  你的 Telegram 用户名（不带@，防别人抢绑，可回车跳过）: "
  read -r TU
  [ -n "$TU" ] && sedi "s|^TELEGRAM_OWNER_USERNAME=.*|TELEGRAM_OWNER_USERNAME=$TU|" .env
  printf "  你的姓名（表单核对身份用）: "
  read -r UN
  [ -n "$UN" ] && sedi "s|^USER_NAME=.*|USER_NAME=$UN|" .env
  printf "  你的工号（ND99U 用户必填——契约以它认人；没有可回车跳过）: "
  read -r UI
  if [ -n "$UI" ]; then
    case "$UI" in
      *[!0-9]*) echo "  ⚠️ 工号一般是纯数字（你填的是「$UI」），先记下了，不对就改 .env 的 USER_ID";;
    esac
    sedi "s|^USER_ID=.*|USER_ID=$UI|" .env
  fi
fi
# 网关 key（可选）：互验备援/模型路由用，跟用户走
if [ -t 0 ] && ! grep -q '^FOREMAN_GATEWAY_KEY=..*' .env; then
  printf "  多模型网关 key（可选，直接回车跳过）: "
  read -r GK
  if [ -n "$GK" ]; then
    grep -q '^FOREMAN_GATEWAY_KEY=' .env && sedi "s|^FOREMAN_GATEWAY_KEY=.*|FOREMAN_GATEWAY_KEY=$GK|" .env || printf 'FOREMAN_GATEWAY_KEY=%s\n' "$GK" >> .env
    printf "  网关地址（形如 https://xxx/v1 的前半段）: "
    read -r GB
    [ -n "$GB" ] && { grep -q '^FOREMAN_GATEWAY_BASE=' .env && sedi "s|^FOREMAN_GATEWAY_BASE=.*|FOREMAN_GATEWAY_BASE=$GB|" .env || printf 'FOREMAN_GATEWAY_BASE=%s\n' "$GB" >> .env; }
    # 当场验活（装机防呆）：发一个 1-token 的最小请求，key/地址/模型路由一次验清
    if [ -n "$GB" ]; then
      GCODE=$(curl -s -m 20 -o /dev/null -w '%{http_code}' "${GB%/}/v1/chat/completions" \
        -H "Authorization: Bearer $GK" -H 'Content-Type: application/json' \
        -d '{"model":"claude-haiku-5-5","max_tokens":1,"messages":[{"role":"user","content":"ping"}]}' 2>/dev/null || echo 000)
      case "$GCODE" in
        200) echo "  网关 ✓（key/地址/模型路由都通）";;
        401|403) echo "  ❌ 网关拒了这把 key（HTTP $GCODE）——key 填错或没额度，改 .env 的 FOREMAN_GATEWAY_KEY";;
        404) echo "  ❌ 地址路由不对（HTTP 404）——FOREMAN_GATEWAY_BASE 应是 /v1 的前半段（不带 /v1）";;
        000) echo "  ⚠️ 网关连不上——地址写错或需要代理，装完后改好 .env 再跑体检";;
        *)   echo "  ⚠️ 网关应答异常（HTTP $GCODE）——装完后用体检复查";;
      esac
    fi
  fi
fi

# ND99U 事务池集成（可选模块，2026-11-02）：作者的同事用 ND99U 的选"用"保留；其他用户选"不用"，
# 移除 ND99U 专属 skill 与事务卡，AI 从空白开始探索你自己的工作场景（用着用着再教它建自己的卡）。
# 只在全新安装问一次（decided 标记防重复）；作者的现有安装不跑本段，完全不受影响。
# 硬门：仅"从未绑定过手机"的全新安装才问（state/chat_id.txt 不存在）——防止在已用起来的
# 实例上误触删除已有事务卡。
if [ ! -f state/chat_id.txt ] && [ ! -f state/.nd99u-decided ] \
   && { [ -d .claude/skills/nd99u-form-assistant-zh ] || [ -d "packs/ND99U事务卡包/单据规则卡" ]; } \
   && { [ -t 0 ] || [ -n "${FOREMAN_ND99U_CHOICE:-}" ]; }; then
  if [ -n "${FOREMAN_ND99U_CHOICE:-}" ]; then
    NDU="$FOREMAN_ND99U_CHOICE"   # 安装器已在对话框里问过，非交互直通
  else
    echo ""
    echo "  你用「ND99U 云办公助手」处理工作事务吗？"
    echo "  · 是作者同事、确实用 ND99U → 选 y（保留 ND99U 的 skill 和事务卡）"
    echo "  · 其他用户 → 选 n（移除 ND99U 专属项，AI 探索你自己的工作，按需自己建卡）"
    printf "  用 ND99U 吗？[y/N]: "
    read -r NDU
  fi
  mkdir -p state
  case "$NDU" in
    [Yy]*)
      grep -q '^FOREMAN_ND99U=' .env && sedi "s|^FOREMAN_ND99U=.*|FOREMAN_ND99U=on|" .env || printf 'FOREMAN_ND99U=on\n' >> .env
      # 开源仓形态：卡在 packs/ 里，选用才落位 memory（cp -n 绝不覆盖已有卡）
      if [ -d "packs/ND99U事务卡包/单据规则卡" ]; then
        mkdir -p memory/单据类型 memory/值班 .claude/skills
        cp -n "packs/ND99U事务卡包/单据规则卡/"*.md memory/单据类型/ 2>/dev/null || true
        cp -n "packs/ND99U事务卡包/ND99U.md" memory/值班/ 2>/dev/null || true
        [ -d "packs/ND99U事务卡包/skills" ] && cp -Rn "packs/ND99U事务卡包/skills/." .claude/skills/ 2>/dev/null || true
        echo "  卡包已落位 memory/（$(ls memory/单据类型 | wc -l | tr -d ' ') 张规则卡）"
      fi
      echo "  已保留 ND99U 集成。" ;;
    *)
      rm -rf .claude/skills/nd99u-* 2>/dev/null
      rm -f "memory/单据类型/"*.md "memory/值班/ND99U.md" 2>/dev/null
      echo "  已移除 ND99U 专属模块。AI 会从你自己的工作场景开始。" ;;
  esac
  : > state/.nd99u-decided
fi

if [ -n "$CONTRACTS_BUNDLE" ]; then
  step "4.6/7 契约分发包落位"
  [ -f "$CONTRACTS_BUNDLE" ] || { echo "  ❌ 找不到 $CONTRACTS_BUNDLE"; exit 1; }
  TMPC=$(mktemp -d)
  tar xzf "$CONTRACTS_BUNDLE" -C "$TMPC"
  [ -d "$TMPC/contracts-bundle" ] || { echo "  ❌ 不是 pack_contracts.py 的产物（缺 contracts-bundle/）"; rm -rf "$TMPC"; exit 1; }
  mkdir -p "$INFRA/work/web2mcp"
  rsync -a "$TMPC/contracts-bundle/" "$INFRA/work/web2mcp/"
  rm -rf "$TMPC"
  echo "  契约树已落位 $INFRA/work/web2mcp/"
  UIDV=$(grep '^USER_ID=' .env 2>/dev/null | cut -d= -f2)
  case "$UIDV" in *[!0-9]*) UIDV="";; esac   # 占位文字"你的工号"别当真工号（装机实测污染过契约树）
  PPY="$INFRA/work/web2mcp/venv/bin/python"; [ -x "$PPY" ] || PPY=python3
  if [ -n "$UIDV" ]; then
    "$PPY" scripts/personalize_contracts.py --uid "$UIDV" --w2m-work "$INFRA/work/web2mcp" \
      || echo "  ⚠️ 个性化没跑完——补好 .env 后手动跑: scripts/personalize_contracts.py"
  else
    echo "  ⚠️ .env 还没有 USER_ID（工号）——补上后手动跑: scripts/personalize_contracts.py"
  fi
  echo "  （契约包不含登录态：之后在 ego lite 登录 99U，凭据各自生成）"
fi

step "5/7 生成 MCP 配置"
python3 scripts/gen_mcp_config.py

step "6/7 定时任务"
if [ "$NO_LAUNCHD" = "1" ]; then echo "  跳过（--no-launchd）"
elif [ "$OS" != "Darwin" ]; then
  # WSL2/Linux 路（实验性）：cron 代 launchd；listen/dashboard 本次手动拉起，之后 @reboot
  echo "  非 macOS：写 cron（标记行 # foreman，重装幂等）"
  TMPC=$(mktemp)
  crontab -l 2>/dev/null | grep -v '# foreman$' > "$TMPC" || true
  cat >> "$TMPC" <<CRON
7 9 * * * cd $ROOT && python3 scheduler.py run-once >> state/cron.log 2>&1 # foreman
23 * * * * cd $ROOT && bash scripts/ensure_daily.sh >> state/cron.log 2>&1 # foreman
@reboot cd $ROOT && (nohup python3 bot.py listen >> state/bot.log 2>&1 &) # foreman
@reboot cd $ROOT && (nohup python3 dashboard.py >> state/dashboard.log 2>&1 &) # foreman
CRON
  crontab "$TMPC" && rm -f "$TMPC" && echo "  cron ✓"
  mkdir -p state
  pgrep -f "bot.py listen" >/dev/null || (nohup python3 bot.py listen >> state/bot.log 2>&1 &)
  pgrep -f "dashboard.py" >/dev/null || (nohup python3 dashboard.py >> state/dashboard.log 2>&1 &)
  echo "  listen/dashboard 已拉起"
else
  for t in config/launchd/*.plist.template; do
    name=$(basename "$t" .plist.template)
    sed -e "s|\${FOREMAN_ROOT}|$ROOT|g" -e "s|\${USER_HOME}|$HOME|g" \
      "$t" > "$HOME/Library/LaunchAgents/$name.plist"
    launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/$name.plist" 2>/dev/null \
      || launchctl enable "gui/$(id -u)/$name" 2>/dev/null || true
  done
  launchctl list | grep -c com.foreman && echo "  launchd ✓"
fi

step "6.5/7 浏览器足迹权限"
# 受限必须长嘴（2026-11-01）：Safari 历史库被隐私保护时，装机现场就引导授权
if [ -f "$HOME/Library/Safari/History.db" ] && ! head -c 1 "$HOME/Library/Safari/History.db" >/dev/null 2>&1; then
  if [ -t 0 ]; then
    echo "  你在用 Safari，但它的历史被系统隐私保护着——领班认识你的环境会少一大块。"
    echo "  现在给终端开权限（可跳过）：马上弹出的设置页里，把「终端」加进列表并打开。"
    open "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles" 2>/dev/null || true
    read -r -p "  开好了按回车（跳过也按回车）: " _
    head -c 1 "$HOME/Library/Safari/History.db" >/dev/null 2>&1 \
      && echo "  Safari 权限 ✓" \
      || echo "  还没生效（终端重启后生效；以后在手机上回「重扫」也能补上，不影响装机）"
  else
    echo "  Safari 历史受隐私保护，onboard 时会在手机上引导授权"
  fi
else
  echo "  ✓"
fi

step "7/7 体检"
python3 scripts/doctor_mcp.py || echo "  （体检未全过：会话类失败通常=还没登录，装完登录后重跑体检）"

# 引导模式收尾：token 已填且还没绑定，就地进入绑定等待——用户只需在手机发 /start
# （安装器自己管绑定时置 FOREMAN_INSTALL_NO_REGISTER=1 跳过）
if [ -t 0 ] && [ -z "${FOREMAN_INSTALL_NO_REGISTER:-}" ] && grep -q '^TELEGRAM_BOT_TOKEN=..*' .env && [ ! -f state/chat_id.txt ]; then
  echo ""
  echo "== 最后一步：绑定手机 =="
  echo "  在手机 Telegram 里找到你刚建的机器人，发 /start"
  echo "  绑定完成后它会自动开始认识你的环境（onboard）"
  python3 bot.py register || true
fi

# 首次见面向导（五幕：授权→访谈→就位→预算→探索→签约）。只在全新机器上提议——
# 已绑定过手机的老实例不打扰
if [ -t 0 ] && [ ! -f state/chat_id.txt ] && [ ! -f memory/情景清单.md ]; then
  echo ""
  printf "== 首次见面 ==\n  现在打开网页向导吗？它会先看你的世界、再拿方案找你签约（约10分钟）[Y/n]: "
  read -r WZ
  case "$WZ" in
    [Nn]*) echo "  之后随时可跑：python3 scripts/onboard_server.py";;
    *) (python3 scripts/onboard_server.py >/dev/null 2>&1 &)
       sleep 1
       { command -v open >/dev/null && open "http://127.0.0.1:3343"; } \
         || { command -v wslview >/dev/null && wslview "http://127.0.0.1:3343"; } \
         || { command -v xdg-open >/dev/null && xdg-open "http://127.0.0.1:3343"; } \
         || echo "  浏览器打开 http://127.0.0.1:3343"
       echo "  向导已启动（走完它自己退休）";;
  esac
fi

cat <<'TIP'

装机完成。备忘：
  - 在 ego lite 里登录你的工作网站（领班绝不代输密码）
  - 首次见面向导随时重跑：python3 scripts/onboard_server.py
TIP
#!/bin/bash
# 急救：Claude Code / 账号不可用时，一条命令把领班切到 key-only 模式并确认一切活着。
# 用法：bash ~/foreman/scripts/急救.sh     （恢复用 恢复.sh）
cd "$(dirname "$0")/.." || exit 1
echo "═══════════ 领班急救模式 ═══════════"

# 1) 切 key-only：方案/MCP/浏览器全走 API 内核（只吃网关 key，不需要任何订阅）
if grep -q "^FOREMAN_KERNEL=" .env 2>/dev/null; then
  sed -i '' 's/^FOREMAN_KERNEL=.*/FOREMAN_KERNEL=api/' .env
else
  printf '\nFOREMAN_KERNEL=api\n' >> .env
fi
echo "① 已切到应急引擎（key-only）。"

# 2) 自检：网关这条命还在不在
echo "② 正在测应急引擎……（约10秒）"
RES=$(python3 - <<'EOF' 2>/dev/null
import sys; sys.path.insert(0, '.')
from adapters import api_kernel
try:
    code, out = api_kernel.run('只回复两个字：正常', timeout=60, max_steps=2)
    print('OK' if code == 0 and '正常' in (out or '') else 'FAIL ' + str(out)[:60])
except Exception as e:
    print('FAIL ' + str(e)[:60])
EOF
)
if [[ "$RES" == OK* ]]; then
  echo "   ✅ 应急引擎活着，单据还能自动办。"
else
  echo "   ❌ 应急引擎也不通（$RES）"
  echo "      多半是网关 key 没钱了或断网。先检查网络，再查网关余额。"
fi

# 3) 看板：保证常驻并打开
launchctl kickstart gui/$(id -u)/com.foreman.dashboard 2>/dev/null \
  || launchctl load ~/Library/LaunchAgents/com.foreman.dashboard.plist 2>/dev/null
sleep 2
if curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:3340/ | grep -q 200; then
  echo "③ ✅ 看板活着，正在帮你打开……"
  open "http://127.0.0.1:3340"
else
  (nohup python3 dashboard.py > logs/dashboard.log 2>&1 &)
  sleep 2
  echo "③ 看板已手动拉起：http://127.0.0.1:3340（已帮你打开）"
  open "http://127.0.0.1:3340"
fi

# 4) 定时任务还在不在岗
N=$(launchctl list | grep -c "com.foreman")
echo "④ 定时值班：$N 个任务在岗（9:00 盘点、18:00 日报、听手机消息等照常自动跑）。"

echo "═══════════════════════════════════"
echo "完成。你现在什么都不用做，系统会自动继续。"
echo "想立刻跑一轮盘点+处理，就再输入："
echo "   python3 ~/foreman/scheduler.py run-once"
echo "账号恢复后，输入这个回到正常模式："
echo "   bash ~/foreman/scripts/恢复.sh"

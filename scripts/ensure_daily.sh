#!/bin/bash
# 定时任务自愈守护（2026-10-26）：StartCalendarInterval 在电脑睡眠时会漏触发，
# 导致某天 run-once 没跑、领班拿旧账（10-26 事故）。每小时查一次：
# 今天 09:00 之后、且今天还没成功盘点过，就补跑一次 run-once。
cd "$(dirname "$0")/.." || exit 1   # 自适应装机路径（此前硬编码作者机，分发必炸）
HOUR=$(date +%H)
TODAY=$(date +%Y-%m-%d)
# 只在 09:00–22:00 之间兜底（夜里不折腾）
[ "$HOUR" -lt 9 ] && exit 0
[ "$HOUR" -gt 22 ] && exit 0
# 99U 令牌每日续期（2026-11-14：续期器此前从未被真正调度——令牌只有 3-4 天
# 有效期，漏续就是 11-06 全线 401 事故重演。有 office 凭据或其模板才跑，别的用户无感）
W2M_HOME=$(grep '^FOREMAN_W2M_HOME=' .env 2>/dev/null | cut -d= -f2)
W2M_HOME=${W2M_HOME:-$HOME/foreman-infra}
TOKDAY=$(stat -f "%Sm" -t "%Y-%m-%d" "state/office令牌状态.json" 2>/dev/null)
if [ "$TOKDAY" != "$TODAY" ] \
   && ls "$W2M_HOME"/work/web2mcp/*/profiles/*/credentials*.json >/dev/null 2>&1; then
  VPY="$W2M_HOME/work/web2mcp/venv/bin/python"; [ -x "$VPY" ] || VPY=/usr/bin/python3
  echo "$(date '+%Y-%m-%d %H:%M') 99U 令牌每日续期" >> logs/ensure_daily.log
  "$VPY" scripts/refresh_office_token.py >> logs/ensure_daily.log 2>&1
fi
# 高频收割（2026-11-22 用户痛点：一天一轮节拍太慢，82 张队列要排两周）：
# 白天每满 2 小时、队列有积压、且没有轮次在跑，就补一轮 run-now（轻收割：
# 盘点+接单+解卡+处理+归档，跳过情报/晨会/孵化仪式）
PENDING=$(sqlite3 foreman.db "SELECT COUNT(*) FROM tasks WHERE status='待处理';" 2>/dev/null || echo 0)
LASTNOW=$(stat -f "%m" state/.last-run-now 2>/dev/null || echo 0)
GAP=$(( $(date +%s) - LASTNOW ))
if [ "$PENDING" -gt 5 ] && [ "$GAP" -gt 7000 ]    && ! pgrep -f "scheduler.py run-once" >/dev/null && ! pgrep -f "scheduler.py run-now" >/dev/null; then
  touch state/.last-run-now
  echo "$(date '+%Y-%m-%d %H:%M') 高频收割：待处理 $PENDING 张，补跑 run-now" >> logs/ensure_daily.log
  /usr/bin/python3 -u scheduler.py run-now >> logs/launchd-runonce.log 2>&1
  exit 0
fi
# 今天是否已有盘点成功记录（inventory_last.txt 的修改日期＝今天）
LAST=$(stat -f "%Sm" -t "%Y-%m-%d" state/inventory_last.txt 2>/dev/null)
if [ "$LAST" = "$TODAY" ]; then exit 0; fi
# 今天还没盘过 → 补跑。在跑的 run-once 必须「活着」才算数：超过 3 小时的是僵尸
# （10-29 事故：挂死 30h 的旧轮骗过 pgrep，兜底一整天没补跑），不算
RUNNING=0
# 注意：macOS 的 ps 不支持 etimes（10-31 发现这里也踩了同一坑），用 etime 格式判断
for pid in $(pgrep -f "scheduler.py run-once"); do
  ET=$(ps -o etime= -p "$pid" 2>/dev/null | tr -d ' ')
  [ -z "$ET" ] && continue
  case "$ET" in
    *-*) ;;                                              # 带天数：僵尸，不算在跑
    ??:??:??) H=${ET%%:*}; [ "${H#0}" -lt 3 ] && RUNNING=1 ;;  # 时:分:秒，<3小时算活
    *) RUNNING=1 ;;                                      # 分:秒：很新，算活
  esac
done
if [ "$RUNNING" = "1" ]; then exit 0; fi
# 电量告警（10-29 事故：电池耗尽整机冬眠 14 小时，领班全天停摆）：没插电且电量低就喊人
BATT=$(pmset -g batt | grep -o '[0-9]*%' | tr -d '%')
if ! pmset -g batt | grep -q "AC Power" && [ -n "$BATT" ] && [ "$BATT" -lt 25 ]; then
  /usr/bin/python3 bot.py notify "电脑没插电、只剩 ${BATT}% 了。耗尽会整机冬眠、领班全天停摆（10-29 发生过），插一下电。" >> logs/ensure_daily.log 2>&1
fi
echo "$(date '+%Y-%m-%d %H:%M') 自愈：今天还没盘点，补跑 run-once" >> logs/ensure_daily.log
/usr/bin/python3 -u scheduler.py run-once >> logs/launchd-runonce.log 2>&1

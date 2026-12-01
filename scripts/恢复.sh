#!/bin/bash
# 恢复：账号修好后，一条命令回到正常模式（Opus 方案脑、Codex CU 首选）。
cd "$(dirname "$0")/.." || exit 1
if grep -q "^FOREMAN_KERNEL=" .env 2>/dev/null; then
  sed -i '' '/^FOREMAN_KERNEL=/d' .env
  echo "✅ 已退出应急模式，下一轮起回到正常分层（Opus 方案脑、Codex 首选）。"
else
  echo "本来就在正常模式，什么都没改。"
fi

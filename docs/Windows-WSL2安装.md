# Windows 用户装领班（WSL2 路，实验性）

领班原生跑在 macOS。Windows 用户走 WSL2：核心 Python 代码零改动，装机脚本已内置
Linux 分支（cron 代 launchd、系统 sed 兼容、浏览器打开走 wslview）。Linux 装机链路已在真实 Ubuntu 24.04 云机上全流程实测通过（2026-12-02：依赖检查→
claude 代装（含不支持地区的明话拦截）→web2mcp 自克隆→venv→配置→MCP 生成→体检→
向导 Linux 分支→cron 写入幂等）。仍标「实验性」只因两件 WSL 特有的事测不到：
WSLg 有头浏览器与 Windows 侧代理转发——等第一台真 Windows 机器回报。

## 安装步骤

1. **装 WSL2 + Ubuntu**（管理员 PowerShell）：
   ```powershell
   wsl --install -d Ubuntu-24.04
   ```
   重启后进入 Ubuntu，设好用户名密码。
2. **基础依赖**（Ubuntu 终端里）：
   ```bash
   sudo apt update && sudo apt install -y python3 python3-venv python3-pip git rsync curl cron
   sudo service cron start
   ```
3. **代理**（国内必读）：WSL2 默认不走 Windows 的代理。最简单的办法是在 Windows 的
   代理软件里开「允许局域网连接」，然后在 Ubuntu 里：
   ```bash
   export HOSTIP=$(ip route show default | awk '{print $3}')
   export https_proxy=http://$HOSTIP:7890 http_proxy=http://$HOSTIP:7890   # 端口按你的代理软件改
   ```
4. **装领班**：
   ```bash
   git clone https://github.com/sherry970502/foreman && cd foreman
   bash scripts/install.sh
   ```
   脚本会自动：装 claude CLI、克隆 web2mcp 引擎、建 venv、问答式补配置、写 cron、
   拉起 Telegram 监听和本地看板，最后提议打开首次见面向导（浏览器会开在 Windows 侧）。

## 与 mac 版的差异（如实）

| 能力 | mac | WSL2 |
|---|---|---|
| 调度/晨报/Telegram/看板/向导 | ✓ | ✓ |
| 定时 | launchd | cron（WSL 关机时不跑；Win11 默认 WSL 常驻可解） |
| 浏览器手脚 | ego lite（登录接力体验最好） | Playwright/Chromium（登录在无头浏览器里不便——账户系站点体验打折） |
| 文件夹选择器 | 系统原生对话框 | 向导里手动输路径 |
| 足迹扫描 | Chrome/Safari/Arc… | 只能扫 WSL 内（Windows 侧浏览器历史在 /mnt/c 下，下版接） |
| PDF 产出（cupsfilter） | ✓ | 降级为 md/html 交付 |

## 已知边界

- 账户系站点（Pinterest/ND99U）依赖 ego 登录接力，WSL 路先以免登录能力为主
  （搜索/GitHub/订阅源/Notion/本地目录都是全功能的）；
- 原生 Windows 版（不经 WSL）在路线图上，等有真实 Windows 用户需求再做。

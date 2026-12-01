# 领班 Foreman

> 装在你自己电脑上的 AI 工作调度员。它值守你的工作系统，把单据自动分类、按你教的规则办到拍板点——实质决定永远留给你，手机 Telegram 是你的指挥部。

**An AI work dispatcher that runs on your own machine.** It watches your work systems, triages tickets by rules you teach it, and handles them up to the decision point — real decisions always stay with you. Telegram is your command post.

## 它解决什么问题

你的工作系统里每天涌进几十张单据：审批、确认、周报、验收、提醒。其中大部分是例行动作，少部分需要你真正做决定。领班把这两类分开：

- **例行的**：按你教过的规则卡直接办掉，留痕可查；
- **要拍板的**：AI 把活干到 80%，停在拍板点，推一条消息到你手机——「差你一句话」；
- **没见过的**：晨报里提议规则，你一句话教会它，下次就是例行的。

## 工作原理

```
值班卡拉池 ──► 规则卡分类 ──► 放权判级
                   │
   ┌───────────────┼───────────────┐
 例行单据       方案类单据       陌生单据
 直接办理     办到80%→停点     晨报提议/等你教
   └───────────────┼───────────────┘
                   ▼
        交付留痕 ──► 晨报汇报
```

四个核心概念：

| 概念 | 是什么 |
|---|---|
| **值班卡** | 一张卡=一个要值守的工作系统。接入第二个系统=再加一张卡，不改代码 |
| **规则卡** | 一张卡=一类单据的处理规则（识别特征+放权等级+处理步骤）。用 `/teach` 随时教 |
| **停点** | 三种：登录接力（扫码后原地续跑）、例外卡（单张异常）、拍板包（一条消息批 N 张） |
| **契约** | 对工作系统的每个写操作都走 prepare 预览 → submit 带锁提交 → status 回查的仪式，由 [web2mcp](https://github.com/sherry970502/web2mcp) 引擎生成 |

## 首次见面：AI 先探索，再签约

装完第一次打开，领班不问你一堆配置——它先去看你的世界，然后拿方案来找你：

1. **授权**：一页占位卡（搜索/GitHub/Pinterest/本地文件夹……），你勾选允许它看的门；
2. **访谈**：扫一遍足迹（只看去向、不读内容），带着线索问你 3-5 个问题，不发问卷模板；
3. **报价**：探索要烧你自己的模型 key——先告诉你几次调用、约几分钟、约几块钱，你点头才跑；
4. **探索**：产出 AI 眼中的你（角色/世界/人物关系草稿，每条带依据、推断必标）；
5. **签约**：它起草几张任务卡——每张一句人话「我能帮你干 X，到 Y 这步会先问你」，你逐张 同意/改一句/不要。签完，下一轮值班就开工。

```bash
python3 scripts/onboard_server.py   # 随时可重跑
```

## 自己配 AI

执行引擎通过 provider 层指向**任意一家模型**：填你自己的 API key（Anthropic / DeepSeek / 任何 OpenAI 兼容网关），`.env` 四档可配（战略/执行/意图/兜底）。你的数据不经过任何第三方服务器——一切都在你自己的机器上跑。

## 安装

```bash
# macOS（其余平台适配中）
git clone https://github.com/sherry970502/foreman && cd foreman
bash scripts/install.sh
```

安装器只问四件事：Telegram Bot Token、你的 Telegram 用户名、AI API Key、你要值守什么。装完后对你的 bot 说第一句话即可。

## 接入你的工作系统

内置示例卡包 `packs/ND99U事务卡包/` 演示完整形态——一个真实企业办公平台上生产值班两个月沉淀的 62 张规则卡（已示例化：人名→角色词、项目→示例名，结构与判断口径保持生产原样）。接入你自己的系统目前需要用 [web2mcp](https://github.com/sherry970502/web2mcp) 探索工具链生成契约（向导化在路线图 P2）。

## API

路线图 P1：本地 HTTP API（`POST /do` 下单、`GET /tasks` 查任务、`POST /decide` 拍板、`POST /teach` 教规则）+ webhook 出站，Telegram 届时降级为官方渠道之一。

## 安全模型

- 所有凭证只存本机 `.env` 与本地状态目录，git 永久忽略；
- 对工作系统的写操作全部走契约仪式，operations_hash 保证「你预览的=实际提交的」；
- 登录永远由人扫码，AI 不碰你的密码。

## License

见 [LICENSE](LICENSE)。

---
*2026-12-01 修订：占位已回填（仓库名按 sherry970502/foreman 预设，建仓时如改名需同步改两处 clone 链接）；安装命令待 GitHub 版安装器完工后实测校准。*

# IC待办

- 识别特征: [IC-
- 放权等级: 2
- MCP契约: office_affair_complete
- MCP提交: 提交
- skill: nd99u-form-assistant-zh
- 处理规则: 【MCP：office_affair_complete 契约，complete_prepare 需 task_id+expected_title（必须[IC-开头）、本人执行、无额外产出要求；固定 process_num:100 空反馈。非IC前缀契约会拒。首张真IC经MCP提交即完成闭环验收。】标题以 [IC-]（必须带连字符）开头且当前仍待完成的事项，直接用产品里的正常"完成/结单"操作结单；完成后确认事项已从待办移除或显示为已完成。[IC]（无连字符）或 [IC-] 出现在标题中间的不算匹配；页面前缀格式与授权条件不一致时不操作，推例外。
- 处理路线: 直接交付
- 验收标准: 只点完成/结单，不填写、不审批、不做其他操作；结单前核对标题严格以 [IC-] 开头且状态为待完成；结单后确认已移除或显示已完成
- 交付位置: ND99U 原单据完成操作

- 新形态「版本验收发起」（2026-11-22 协议已破解打通，72 张实战全胜）: flowKind=stage_version_acceptance。
  **批量工具: scripts/ic_acceptance_batch.py**（--dry-run 只读探测 / --limit N 样本 / 全量）。
  协议（AI 项目经理平台，ND MAC 认证与 office 同令牌，中文 query 会毁签名须用全量列表本地映射）：
  GET /api/flows/{IC编号}（currentStepKey=initiate 才办）→ GET /api/projects?limit=500 映射 pid →
  GET /api/projects/{pid}/stage-version-acceptances/preview?period_start=...（can_initiate 门）→
  POST 同路径 {"periodStart", "submission_key": uuid}（422 教学法实测字段）→ 回查 flow 步进。
  发起后流程进 rating（评分）/supplement（补充完成情况）步——那是人的实质动作，批量策略待探明后定，
  未经用户拍板不代办评分。
- 「阶段结项验收完成情况补充」（截止多为 11-25 18:00；**协议已探明 2026-11-23 凌晨**）:
  读链（ND MAC 同 office 令牌）: 补充卡 flows/{卡号} 取原 flowId → ic_acceptance_batch 留痕取 pid →
  GET /api/projects/{pid}/stage-version-acceptances/current → version_acceptance_id →
  GET /api/stage-version-acceptances/{id}/supplement = 补充页全文（goals[].node_id/title/hint、
  平台初评 preliminary.grade 及 AI 解释、2000 字上限、附件白名单；"超期后仍可补充提交"）。
  写链: POST .../supplement/goals/{node_id}，multipart：payload=JSON.stringify({text, goalNodeId?})
  + files 可选（保存某目标完成说明，提交前可改=低风险）；最终 POST .../supplement/submit
  （body 含 submission_key=uuid 幂等键，字段以 422 教学法校准）。
  **内容红线**: 完成情况按 memory/项目/ 档案与 tasks 记录如实写，未动工写未开展，绝不编造；
  平台已给初评 B（无记录过渡规则），如实未开展并不吃亏。批量策略: AI 起草全量 → 拍板包用户批 → API 提交。
  通道建好前标「待处理」排队，单张不单独处理。
- 「验收结论确认/申诉」（第四道工序，2026-11-24 凌晨 73 张申诉全胜）: confirm 期读数端点
  **GET /api/stage-version-acceptances/{IC卡号}**（supplement 期该端点 404，卡号换代后才就绪）→
  {version_acceptance_id, rating_revision(乐观锁), grade, goals[]}。
  申诉 POST 同路径 /appeal，body 前端原样：{versionAcceptanceId, ratingRevision,
  expected_overall_grade, reason, goal_ids, attachments, submission_key=uuid}；
  确认 POST /confirm：{versionAcceptanceId, ratingRevision, submission_key}。
  批量工具 scripts/ic_appeal_batch.py。评级主张等实质表态必须用户拍板后才跑（本轮用户原话：
  构想类 B、示例项目甲 B+；理由分别引用平台过渡期初评口径/台账实绩）。
  卡详情另有 GET /api/intervention-cards/{卡号}（评级解释全文）。申诉后流程转评级复核，等平台响应。

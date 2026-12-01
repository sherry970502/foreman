# ND99U值班

- 通道: MCP
- 入口: https://cloud-office-assistant-product.k8s.cn.ndhy.com/?sdp-app-id=b4fb92a0-af7f-49c2-b270-8f62afac1133#/assistant
- 触发: 每天 09:00（launchd com.foreman.runonce）
- 动作: 盘点待办单据入库，按类型卡分类处理；48小时内到期的优先保期
- 边界: 盘点只读，不点任何会修改数据的按钮；登录失效不输凭证，推例外等用户

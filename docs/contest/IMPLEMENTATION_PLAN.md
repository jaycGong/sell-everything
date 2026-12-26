# 比赛订单 #30 / #31 第一轮改造边界

## 保护原则
- 基线：main；本轮只在 contest/orders-30-31-first-pass 分支提交。
- 不移动、不重命名、不重构现有 intelligence / research / factory / store 模块。
- 两个订单采用独立领域模块，复用 common 层能力时通过明确接口接入。
- 本轮分支未合并前，main 不受影响。

## 第一轮已做
- 删除源码中的 AgentKey 默认凭证，默认关闭 AgentKey；使用环境变量配置密钥。
- builder 不再调用 shell；只允许经过解析的 HTTPS git clone 和指定格式 Docker build。
- 禁止执行 LLM 返回的修复命令。
- 修复 CLI monitor 缺少 Rich Panel 导入的问题。
- 建立订单 #30 / #31 独立模块入口与逐项验收文档。

## 下一阶段（功能开发）
### #30
Storefront / StorefrontProduct / StoreKnowledge / StorefrontSession / HumanHandoff；
店铺隔离、三句话建店向导、发布页、二维码、知识库问答与转人工。
### #31
DiagnosisSession / DiagnosisAnswer / AgentProposal / EstimateLine / DiagnosisReport；
10 题内问卷、规则化估算、报告生成、PDF 下载、样例案例。
### 共同要求
鉴权、租户隔离、输入校验、审计日志、速率限制、隐私与数据保留策略。

## 当前未验证项
- 未在用户本地环境运行单元测试、数据库迁移、服务启动或浏览器 E2E。
- 需检查全局 middleware / admin auth 与所有支付回调路径。
- 需由仓库所有者在 AgentKey 控制台轮换已暴露凭证，并检查 Git 历史及日志。
- Docker build 即使产物打包成功，也必须在验收状态中区分“构建成功”和“仅离线打包”。

# V5.0 护城河模块 — Phase 1 交付说明

## 概述

Phase 1 完成了 V5.0 护城河系统的基础骨架，核心目标是**让闭环速度看得见**，同时为后续模块打下数据基础。

## 已实现功能

### 1. 商业决策闭环 (DecisionLoop) 数据模型

**文件**: `empire/common/db.py`, `empire/moat/decision_loop.py`

- `decision_loops` 表：完整记录"痛点→决策→执行→结果"四阶段数据
- 12 种状态枚举：从 signal_detected 到 completed/failed
- 每个闭环拥有唯一 `loop_id` (格式: DL-YYYYMMDD-XXX)
- 与 pain_items、demand_clusters、products 表关联

### 2. 事件总线 loop_id 支持

**文件**: `empire/common/event_bus.py`

- `event_logs` 表新增 `loop_id` 字段（自动迁移）
- 事件发布时支持从 data.loop_id 自动提取
- 事件查询支持按 loop_id 筛选
- SSE 订阅支持按 loop_id 过滤

### 3. 闭环速度监控引擎 (CycleTimeAnalyzer)

**文件**: `empire/moat/cycle_time.py`

- 9 个阶段的全链路计时模型
- 单个闭环时间线分析
- 整体速度统计（均值、分布）
- 自动瓶颈识别（Top 3）
- 每阶段针对性优化建议
- 速度趋势分析

### 4. 护城河仪表盘页面

**文件**: `empire/frontend/moat.html`

- 4 个 KPI 卡片（闭环数、平均闭环时间、客户反馈、当前瓶颈）
- 各阶段平均耗时条形图（带颜色分级）
- Top 3 瓶颈分析（含优化建议）
- 闭环速度趋势折线图
- 最近决策闭环列表
- 暗黑科技风格，与主控制台设计语言一致

**访问地址**: `http://localhost:8000/moat`

### 5. 客户反馈收集 MVP

**文件**: `empire/moat/feedback.py`, `empire/frontend/feedback.html`

- 订单交付后自动创建反馈记录
- 公开反馈页面（带 feedback_id 的链接）
- 星级评分 + NPS 评分 + 文字反馈
- 客户证言收集 + 公开授权
- 反馈统计（回复率、平均分、NPS均值）

**反馈页面地址**: `http://localhost:8000/feedback/{feedback_id}`

### 6. REST API 端点

| 端点 | 方法 | 说明 |
|------|------|------|
| `/api/v5/dashboard` | GET | 仪表盘汇总数据 |
| `/api/v5/loops` | GET | 闭环列表（支持状态筛选、分页） |
| `/api/v5/loops/{loop_id}` | GET | 单个闭环详情 |
| `/api/v5/cycle-time/stats` | GET | 闭环速度整体统计 |
| `/api/v5/cycle-time/bottleneck` | GET | 瓶颈分析报告 |
| `/api/v5/cycle-time/loop/{loop_id}` | GET | 单闭环时间线分析 |
| `/api/v5/cycle-time/trend` | GET | 速度趋势 |
| `/api/v5/feedback` | GET | 反馈列表 |
| `/api/v5/feedback/submit` | POST | 提交反馈（公开端点） |

## 新增文件清单

```
empire/moat/
├── __init__.py          # 模块入口，导出所有公共 API
├── decision_loop.py     # DecisionLoop CRUD + 状态管理
├── cycle_time.py        # 闭环速度分析引擎
└── feedback.py          # 客户反馈管理

empire/frontend/
├── moat.html            # 护城河监控仪表盘
└── feedback.html        # 客户反馈页面（公开）
```

## 修改的文件

| 文件 | 修改内容 |
|------|---------|
| `empire/common/db.py` | 新增 DecisionLoop、CustomerFeedback 模型 + EventLog.loop_id 字段 + 迁移逻辑 |
| `empire/common/event_bus.py` | 事件增加 loop_id 支持 + 查询/筛选增强 |
| `empire/store/app.py` | 新增 10+ 个 V5 API 端点 + 2 个页面路由 |
| `empire/store/delivery.py` | 交付后自动创建反馈记录 |

## 数据库变更

- 新增表: `decision_loops`（商业决策闭环）
- 新增表: `customer_feedbacks`（客户反馈）
- 新增字段: `event_logs.loop_id`（事件关联闭环ID）
- 新增索引: `ix_event_logs_loop_id`

**所有变更通过 SQLite ALTER TABLE 自动迁移，无需手动操作。**

## 使用方式

### 查看护城河仪表盘

启动服务器后访问:
```
http://localhost:8000/moat
```

### 数据积累说明

由于是全新模块，初始状态下闭环数据为空是正常的。随着系统继续运行：

1. **痛点采集 → 研发** 的流程中会自动产生 DecisionLoop（Phase 2 将完善自动创建逻辑）
2. **订单交付** 后会自动创建反馈记录
3. 每完成一个完整闭环，速度监控数据会越来越准确

### 当前已知限制

1. **DecisionLoop 自动创建**: Phase 1 提供了 API 和数据模型，但还没有自动接入到痛点分析→研发队列的流程中。Phase 2 将完成自动串联。
2. **历史数据回填**: 现有的产品和订单数据还没有回溯关联到 DecisionLoop。Phase 2 将提供回填脚本。
3. **反馈邮件发送**: 目前只创建反馈记录和页面，还没有自动发送邮件给客户。Phase 2 将集成邮件发送。
4. **向量检索**: 商业判断知识库的相似案例检索（向量相似度）将在 Phase 2 实现。

## 下一步（Phase 2 规划）

1. **知识库 MVP**: 相似案例检索 + 置信度评分 + 决策推理链
2. **信任资产 MVP**: TrustAsset 模型 + 自动从反馈转化
3. **决策日志 MVP**: 在决策点增加判断依据输入
4. **DecisionLoop 全链路自动串联**: 从痛点到结果的自动闭环创建
5. **历史数据回填**: 把已有产品和订单关联到 DecisionLoop

---

**Phase 1 完成时间**: 2026-08-26
**代码行数**: 约 1500 行（新增）
**测试状态**: ✅ 所有 API 端点通过测试，服务器启动正常

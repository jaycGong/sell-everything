# 数字商品帝国 (Digital Goods Empire)

全自动"痛点消化"系统 — 从全网痛点挖掘到数字商品生产、上架、销售的全闭环流水线。

## 架构总览

```
[ 情报系统 ] ──> [ 研发流水线 ] ──> [ 生产工厂 ] ──> [ 销售矩阵 ]
     ^                                                    |
     └────────────── 数据反馈与自优化 ────────────────────┘
```

四大模块通过事件总线 (Event Bus) 解耦协作：

| 模块 | 职责 | 关键技术 |
|------|------|----------|
| **情报系统** | 监控 GitHub/Reddit/HN 的安装求助与工具抱怨，LLM 提取结构化痛点，向量聚类 + 评分排序 | httpx 异步采集, OpenAI API, DBSCAN 聚类, SimHash 去重 |
| **研发流水线** | LLM Agent 分析需求，搜索 GitHub 仓库，生成生产工单 (JSON) | Function Calling, 仓库分析, 产品形态匹配 |
| **生产工厂** | 沙箱化构建，Docker 封装，**自我修复循环** (LLM 修 Bug)，一键启动器生成，自动打包 | Docker, asyncio subprocess, LLM 自愈, tkinter 启动器 |
| **销售矩阵** | 自建无人店铺，自动发货，多臂老虎机动态定价，AI 客服 | FastAPI, Thompson Sampling, 签名下载链接 |

## 快速开始

### 1. 安装依赖

```bash
cd sell-everything
pip install -e .
```

### 2. 配置环境变量

```bash
cp .env.example .env
# 编辑 .env，填入 OPENAI_API_KEY（必需）和 GITHUB_TOKEN（推荐）
```

### 3. 运行 MVP 演示

```bash
python scripts/run_mvp.py
```

这会：种子化 5 个痛点 → 聚类评分 → R&D 生成工单 → 工厂生产商品 → 打印仪表盘。

### 4. 启动完整服务

```bash
empire serve
# 或: python -m empire.server
```

然后访问：
- **商店首页**: http://localhost:8000
- **控制台**: http://localhost:8000/dashboard
- **API 文档**: http://localhost:8000/api/docs
- **健康检查**: http://localhost:8000/api/health

### 5. 实时监控 (CLI)

```bash
empire monitor              # 打印一次管道监控
empire monitor --watch      # 5秒自动刷新
```

## 控制台仪表盘

Web 控制台 (`/dashboard`) 是一个 Grafana 风格的实时监控面板，包含：

| 面板 | 功能 |
|------|------|
| **KPI 卡片** | 收入、商品数、需求簇、原始信号、构建成功率、自我修复次数 |
| **收入趋势** | Chart.js 时序折线图，10分钟快照 |
| **管道漏斗** | 情报→分析→评分→研发→工厂→商店 六级漏斗 |
| **构建结果** | 成功/失败环形图 |
| **事件吞吐** | 各 Topic 事件/分钟速率 |
| **实时事件流** | 事件总线最近 50 条事件 |
| **告警日志** | 构建失败、退款等异常告警 |
| **定价实验** | MAB Thompson Sampling 各价格臂实验数据 |
| **需求队列** | Top 15 需求簇评分排名 |
| **商品目录** | 全部 SKU 及价格 |

API 端点：
- `GET /api/dashboard` — 核心数据（统计 + 需求 + 商品）
- `GET /api/dashboard/monitor` — 实时监控（管道 + 事件 + 构建 + 告警）
- `GET /api/dashboard/revenue` — 收入时序
- `GET /api/dashboard/pipeline` — 管道阶段健康
- `GET /api/dashboard/builds` — 构建统计
- `GET /api/dashboard/events` — 事件流
- `GET /api/dashboard/alerts` — 告警日志
- `GET /api/dashboard/pricing` — 定价实验
- `GET /api/health` — 健康检查

## CLI 命令

```bash
empire collect     # 运行一次情报采集
empire analyze     # 处理待分析的原始信号
empire score       # 重新聚类评分
empire dev         # 处理研发队列
empire build       # 处理生产队列
empire dashboard   # 控制台摘要
empire monitor     # 实时管道监控 (--watch 自动刷新)
empire seed "工具名" "痛点描述"  # 手动注入痛点
empire serve       # 启动完整服务
```

## 技术栈

**MVP (当前)**:
- Python 3.11+ / asyncio
- FastAPI + Uvicorn (Web 服务)
- SQLAlchemy + SQLite (数据库，可平滑迁移 PostgreSQL)
- APScheduler (定时调度，可迁移 Airflow)
- OpenAI API (LLM 分析/研发/自愈/客服)
- scikit-learn DBSCAN (痛点聚类)
- 事件总线 (内存 pub/sub，可迁移 Kafka)

**规模化路径**:
- SQLite → PostgreSQL + pgvector
- 内存事件总线 → Apache Kafka
- APScheduler → Apache Airflow
- 本地文件存储 → MinIO / S3
- 单机 Docker → Kubernetes + Firecracker microVM

## 目录结构

```
sell-everything/
├── config/settings.py          # 全局配置
├── empire/
│   ├── common/                 # 共享基础设施
│   │   ├── db.py               # 数据模型 (SQLAlchemy)
│   │   ├── llm.py              # LLM 客户端
│   │   ├── events.py           # 事件总线
│   │   ├── monitor.py          # 实时监控指标采集
│   │   └── simhash.py          # 去重指纹
│   ├── intelligence/           # 模块1: 情报系统
│   │   ├── collectors/         # GitHub/Reddit/HN 采集器
│   │   ├── analyzer.py         # 痛点提取 (双层漏斗)
│   │   ├── scorer.py           # 聚类 + 需求评分
│   │   └── scheduler.py        # 采集调度
│   ├── research/               # 模块2: 研发流水线
│   │   └── agent.py            # LLM Agent (工具调用)
│   ├── factory/                # 模块3: 生产工厂
│   │   ├── builder.py          # 构建管理器
│   │   ├── healer.py           # 自我修复循环
│   │   └── launcher.py         # 一键启动器生成
│   ├── store/                  # 模块4: 销售矩阵
│   │   ├── app.py              # 商店 + API + 仪表盘
│   │   ├── delivery.py         # 自动发货
│   │   ├── pricing.py          # 动态定价 (MAB)
│   │   └── support.py          # AI 客服
│   ├── server.py               # 主服务 (装配所有模块)
│   └── cli.py                  # 命令行工具
├── scripts/run_mvp.py          # MVP 演示脚本
├── docker-compose.yml          # 基础设施 (可选)
└── pyproject.toml
```

## 核心机制

### 自我修复构建循环

工厂的核心创新。当 Docker 构建命令失败时：
1. 截取 stderr 最后 2000 字符
2. 发送给 LLM ("你是 DevOps 专家，给出一条修复命令")
3. 执行修复命令
4. 重试原始命令
5. 最多循环 3 次

### 多臂老虎机定价

每个产品有多个价格"臂"(如 ¥29/¥39/¥49/¥69)。使用 Thompson Sampling：
- 探索阶段：随机展示不同价格
- 利用阶段：收敛到收益最高的价格
- 收益 = 转化率 × 价格

### 事件驱动架构

所有模块通过事件总线通信，完全解耦：
```
raw.pain.signals → analyzed.pain.items → product.dev.queue
→ product.build.start → product.build.complete → product.asset.ready
→ listing.created → order.placed → order.delivered
```

### 优雅降级 (Graceful Degradation)

系统在没有 LLM API Key 的情况下仍可完整运行，各模块自动降级：

| 模块 | 有 LLM Key | 无 LLM Key (降级模式) |
|------|-----------|---------------------|
| 痛点分析 | GPT-4o-mini 深度提取结构化痛点 | 启发式预过滤 + 关键词匹配 |
| 需求聚类 | OpenAI Embedding + DBSCAN 向量聚类 | 按 target_tool 关键词分组聚类 |
| 研发规划 | LLM Agent 搜索 GitHub + 生成工单 | 启发式规则生成基础工单 |
| Dockerfile | LLM 根据仓库内容生成 | 模板化 Dockerfile (Python slim 基础镜像) |
| 构建修复 | LLM 分析错误并给出修复命令 | 跳过修复，直接打包已有产物 |
| 营销文案 | LLM 生成标题/描述/封面提示词 | 空描述，手动补充 |

### 非阻塞服务启动

服务器启动时，Web 服务立即就绪（<1秒），情报采集和管道处理在后台异步执行：
1. 初始化数据库 + 注册事件处理器（同步，立即完成）
2. Web 服务绑定端口，开始接受请求
3. 后台任务启动：情报采集 → 研发队列 → 生产队列
4. 定时调度器启动：情报@30min、研发@15min、生产@20min、收入快照@10min

### 数据库并发

SQLite 启用 WAL 模式 + busy_timeout，支持并发读写：
- 写操作不阻塞读操作
- 30 秒超时自动重试
- SKU 使用 UUID 后缀保证唯一性

## 从 MVP 到完整帝国

当前 MVP 实现了核心闭环。要演进到完整系统：

1. **更多情报源**: 添加知乎/B站/StackOverflow 采集器
2. **RPA 上架**: 接入影刀/Playwright 自动上架闲鱼/淘宝
3. **视频营销**: ffmpeg + TTS 自动生成演示视频并发布
4. **账号矩阵**: 指纹浏览器 + 代理池管理多店铺
5. **强化学习**: 全局优化 Agent 最大化长期利润
6. **K8s 部署**: 容器化 + 自动扩缩容

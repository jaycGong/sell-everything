# V4.0 Phase B — 人设引擎 & 内容工厂 交付说明

## 概述

Phase B 完成了 V4 实物套利模块的**人设化内容生产体系**，让商品文案从"模板化"升级为"真人感"，提升转化率。

**核心目标**：
- 人设引擎：建立可复用的 Persona Card 模型，支持多套人设
- 内容工厂：基于人设自动生成多平台内容，自动人味处理
- 完整链路：选品 → 入库 → 人设化文案生成 → 上架 → 订单 → 库存 → 看板

**设计原则**：
- 真实感优先：宁可平淡，不可假大空
- 一致性：同一人设的语言风格、口头禅保持一致
- 平台适配：不同平台有不同的内容格式和调性
- 可扩展：预设人设可增删改，支持自定义人设

---

## 已实现功能

### 1. 人设引擎 (`persona_engine.py`)

**数据模型**：`persona_cards` 表 — 完整的人设画像

| 字段分类 | 字段 | 说明 |
|---------|------|------|
| 基础身份 | name, avatar_style, age_range, gender, location | 人设基本信息 |
| 人设调性 | tone, catchphrases, interests, personality_traits | 语言风格和性格 |
| 背景故事 | backstory, selling_style | 个人简介和卖货风格 |
| 语言参数 | emoji_frequency, sentence_length, formality_level | 精细化调节 |
| 适用范围 | categories, platforms | 哪些品类/平台用这个人设 |
| 状态统计 | status, is_default, use_count, avg_conversion_rate | 使用情况 |

**5 套预设人设**：

| 人设名称 | 调性 | 适用品类 | 适用平台 |
|---------|------|---------|---------|
| 佛系数码少年 | casual（随性日常） | 数码产品 | 闲鱼 |
| 精致生活小姐姐 | friendly（亲切邻家） | 美妆/穿搭/家居 | 闲鱼/小红书 |
| 靠谱二手玩家 | professional（专业靠谱） | 奢侈品/数码 | 闲鱼/转转 |
| 古灵精怪小卖家 | playful（活泼搞怪） | 潮玩/二次元 | 闲鱼/小红书/抖音 |
| 极简主义断舍离 | minimal（简洁克制） | 日常用品 | 闲鱼 |

**核心功能**：

| 功能 | 函数 | 说明 |
|------|------|------|
| 创建人设 | `create_persona()` | 自定义人设卡片 |
| 查询人设 | `get_persona()`, `list_personas()` | 按条件筛选 |
| 预设初始化 | `seed_preset_personas()` | 初始化 5 套预设人设 |
| 人设匹配 | `match_persona_for_product()` | 按品类+平台自动匹配最佳人设 |
| 人设化生成 | `generate_persona_description()` | 生成符合人设的商品描述 |
| 人味评估 | `evaluate_human_likeness()` | 4 维度评估文案真实度 |

**人味评估 4 维度**：
- 口语化程度：第一人称、口语化词汇使用
- 情感表达：情感词、表情符号使用
- 个人化：个人经历、感受表达
- 自然度：句子长度变化、节奏

---

### 2. 内容工厂 (`content_factory.py`)

**人味处理器 (Humanizer)**：
- 去除 AI 模板化表达（替换为口语化表达）
- 适度加入语气词（呀/呢/吧/哈/哦...）
- 适度加入填充词（嗯/那个/就是说/怎么说呢...）
- 增加小不完美（思考痕迹、偶尔重复）
- 调整段落节奏（避免过于工整）

**多平台内容生成**：

| 平台 | 内容类型 | 特点 |
|------|---------|------|
| 闲鱼 | 商品上架文案 | 关键词优化 + 交易说明 + 议价说明 |
| 小红书 | 种草笔记 | emoji 开头 + 互动引导 + 话题标签 |
| 抖音 | 视频文案 | 短平快钩子 + 评论引导 + 话题 |
| 微博 | 微博帖子 | 精简 140 字 + 话题标签 |

**核心功能**：

| 功能 | 函数 | 说明 |
|------|------|------|
| 单平台生成 | `generate_platform_content()` | 指定平台生成人设化内容 |
| 多平台生成 | `generate_multiplatform_content()` | 一次生成多个平台的内容 |
| A/B 测试变体 | `generate_ab_variants()` | 生成多个版本用于转化率测试 |
| 人味处理 | `Humanizer.process()` | 对文案进行人味化处理 |

---

### 3. API 端点（12 个）

**人设引擎 API**（6 个）：

| 端点 | 方法 | 说明 |
|------|------|------|
| `/api/v4/personas` | GET | 人设卡片列表（筛选+分页） |
| `/api/v4/personas/{id}` | GET | 人设卡片详情 |
| `/api/v4/personas` | POST | 创建人设卡片 |
| `/api/v4/personas/seed` | POST | 初始化预设人设 |
| `/api/v4/personas/match` | POST | 为商品匹配最合适的人设 |

**内容工厂 API**（6 个）：

| 端点 | 方法 | 说明 |
|------|------|------|
| `/api/v4/content/generate` | POST | 生成人设化内容（单平台） |
| `/api/v4/content/generate-multi` | POST | 批量生成多平台内容 |
| `/api/v4/content/ab-variants` | POST | 生成 A/B 测试多版本 |
| `/api/v4/content/evaluate-human` | POST | 评估文案人味程度 |

---

### 4. 数据库变更

- 新增表: `persona_cards`（人设卡片）
- 新增枚举: `PersonaStatus`（draft/active/archived）
- 新增枚举: `PersonaTone`（casual/professional/friendly/playful/minimal）

**所有变更通过 SQLAlchemy 自动创建，无需手动操作。**

---

## 完整端到端流程

8 个测试全部通过，验证完整链路：

```
选品决策 → SKU入库 → 订单创建 → 库存扣减 →
订单流转 → 退款回库 → 清仓止损 → 经营统计 →
人设引擎 → 内容工厂 → 多平台生成 → 人味评估 → 看板数据
```

**测试覆盖**：
1. ✅ 选品套利决策（毛利判定 + 周转估算 + 试错上限）
2. ✅ 库存管理（创建SKU + 采购入库 + 加权平均成本）
3. ✅ 订单流程（创建订单 + 库存扣减 + 状态流转）
4. ✅ 退款流程（库存回退 + 退款率统计）
5. ✅ 清仓止损（21天降价 + 35天清仓 + low_stock 兼容）
6. ✅ V4 看板数据（热点/策略/动作/库存/订单）
7. ✅ 人设引擎（预设人设 + 匹配 + 人设化生成 + 人味评估）
8. ✅ 内容工厂（单平台 + 多平台 + A/B变体 + 人味对比）

---

## 新增文件清单

```
empire/arbitrage/
├── persona_engine.py       # 人设引擎：Persona Card + 人设化生成 + 人味评估 (~500行)
└── content_factory.py      # 内容工厂：多平台生成 + 人味处理 + A/B变体 (~450行)
```

## 修改的文件

| 文件 | 修改内容 |
|------|---------|
| `empire/common/db.py` | 新增 PersonaCard 模型 + PersonaStatus/PersonaTone 枚举 |
| `empire/store/app.py` | 新增 12 个 API 端点（人设引擎 6 个 + 内容工厂 6 个） |
| `empire/arbitrage/test_e2e_flow.py` | 新增测试 7（人设引擎）+ 测试 8（内容工厂） |
| `empire/arbitrage/product_arbitrage_engine.py` | 修复清仓逻辑：low_stock 状态也触发降价 |

---

## 使用指南

### 初始化预设人设

```bash
# API 方式
POST /api/v4/personas/seed

# Python 方式
from empire.arbitrage.persona_engine import seed_preset_personas
count = await seed_preset_personas()
```

### 生成人设化商品描述

```python
from empire.arbitrage.persona_engine import generate_persona_description, ProductInfo

product = ProductInfo(
    name="蓝牙耳机 Pro",
    price_yuan=89.0,
    condition="99新",
    category="digital.accessory",
    brand="小米",
)

result = await generate_persona_description(product, platform="xianyu")
print(result["title"])
print(result["description"])
print(result["persona_name"])
```

### 生成多平台内容

```python
from empire.arbitrage.content_factory import generate_multiplatform_content

results = await generate_multiplatform_content(
    product_name="蓝牙耳机 Pro",
    price_yuan=89.0,
    category="digital.accessory",
    platforms=["xianyu", "xiaohongshu", "douyin"],
    humanize_level=0.5,
)

for platform, data in results.items():
    print(f"{platform}: {data['title']}")
```

### 评估文案人味程度

```python
from empire.arbitrage.persona_engine import evaluate_human_likeness

result = evaluate_human_likeness("自用闲置蓝牙耳机，99新，功能完好...")
print(f"人味评分: {result['score']} ({result['grade']})")
print(f"优化建议: {result['suggestions']}")
```

---

## 核心指标（E2E 测试数据）

| 指标 | 值 | 说明 |
|------|-----|------|
| 综合选品评分 | 84.5 分 (A) | 选品引擎输出 |
| 毛利率 | 60.7% | 蓝牙耳机示例 |
| 首批投入 | 175.00 元 | 5 件 × 35元 |
| 预期 ROI | 154.3% | 基于毛利和周转估算 |
| 预设人设 | 5 套 | 覆盖主流品类和调性 |
| 支持平台 | 4 个 | 闲鱼/小红书/抖音/微博 |
| 人味评估维度 | 4 个 | 口语化/情感/个人化/自然度 |
| 端到端测试 | 8/8 通过 | 完整链路验证 |

---

**Phase B 完成时间**: 2026-08-27
**新增代码**: 约 950 行（persona_engine ~500 + content_factory ~450）
**测试状态**: ✅ 8/8 端到端测试全部通过

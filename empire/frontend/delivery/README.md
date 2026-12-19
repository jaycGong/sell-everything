# SAIG 四单独立交付目录 · #20 / #22 / #23 / #24

> 交付日期：2026-12-19　｜　四单官方验收均 100 分一档

## 结构原则

**项目文件独立，公共组件共用。** 每个订单是一个可单独拷给甲方的交付目录，内含页面、前端依赖副本、专属交付说明、5 张实拍截图、README；后端路由、LLM、EventLog、RAG 桥、reportlab 等公共能力由 `sell-everything/empire` 统一提供，不随目录复制。拷走任一目录，在装有本服务环境的机器上即可按 README 巡场。

## 四单清单

| 单号 | 名称 | 分值/席 | 页面 | 交付说明 | 验收 |
|---|---|---|---|---|---|
| #20 | 门店海报和图文 | C·40 / T03 | `/static/delivery/order20/index.html` | `order20/交付说明.md` | 100 分一档 |
| #22 | 老街文创图案设计助手 | A·80 / T04 | `/static/delivery/order22/index.html` | `order22/交付说明.md` | 100 分一档 |
| #23 | 江岸老街故事讲解智能体 | B·60 / T04 | `/static/delivery/order23/index.html` | `order23/交付说明.md` | 100 分一档（20/20 问答） |
| #24 | 文化活动策划和报名助手 | B·60 / T04 | `/static/delivery/order24/index.html` | `order24/交付说明.md` | 100 分一档 |

## 总览页

打开 `/static/delivery/index.html`（若存在）或项目根 `交付物总览.html` 可一屏看四单文档与截图。

## 统一验收

```bash
curl -X POST http://127.0.0.1:8000/api/order/validate \
  -H "Content-Type: application/json" -d '{"order":"#22"}'   # #20/#22/#23/#24/T4C
```

## 公共底座位置

- 后端：`empire/store/tier2_routes.py`（#20）、`tier5_routes.py`（#22/#23/#24）、`spu_routes.py`（统一验收）
- LLM：`empire/common/llm.py`；审计：PostgreSQL EventLog；RAG：`:17188`
- 原梯度目录（仍是运行时真源）：`empire/frontend/tier2/`、`tier5/`

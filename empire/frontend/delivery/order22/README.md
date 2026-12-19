# #22 老街文创图案设计助手

## 这个目录是什么

本单的**独立交付目录**：页面、前端依赖副本、专属交付说明、5 张实拍截图、验收入口说明都在本目录内，可单独拷给甲方巡场。
公共组件（LLM / EventLog / RAG 桥 / reportlab / 后端路由 Python 源码）由 `sell-everything/empire` 统一提供，不随目录复制——**环境共用、项目文件独立**。

## 快速开始

1. 确认服务已启动：`http://127.0.0.1:8000/spu` 可打开。
2. 打开本单页面：`http://127.0.0.1:8000/static/delivery/order22/index.html`
3. 点页面内「一键验收」，实测 **100 分 / 4 项一档**。
4. 交付说明：`交付说明.md`（本目录）；截图：`screenshots/`（5 张）。

## 目录内容

```
order22/
├── index.html          # 交付页面（自洽，依赖本目录前端副本）
├── tier5-common.js + tier5.css                # 前端公共组件副本
├── 交付说明.md          # 本单专属：需求/实现/演示脚本/截图清单/验收
├── README.md           # 本文件
└── screenshots/        # 5 张实拍截图
```

## 依赖的公共组件

| 能力 | 位置 |
|------|------|
| 后端路由 | `empire/store/tier2_routes.py` 或 `tier5_routes.py`（`/api/tier5/culture/design`） |
| LLM | `empire/common/llm.py`，relay deepseek-v4.1-flash / qwen4-max |
| 统一验收 | `POST /api/order/validate` `{"order":"#22"}` |
| 审计导出 | `GET /api/tier5/audit/export?order=%2322` |

## 验收命令（curl）

```bash
curl -X POST http://127.0.0.1:8000/api/order/validate \
  -H "Content-Type: application/json" -d '{"order":"#22"}'
```

## 交付席位

T04 席 · A·80 分档 · 官方验收 100 分一档（2026-12-19 实测）

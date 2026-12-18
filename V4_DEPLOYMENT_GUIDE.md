# V4.0 实物套利系统 — 交付指南

> 本文档面向部署/运维人员，说明如何将 V4 实物套利系统部署到目标环境并启动运行。

---

## 一、系统架构概览

```
┌─────────────────────────────────────────────────────────┐
│                    Web 前端（浏览器）                      │
│  首页 / V4看板 / 内容工厂演示 / V5护城河 / API文档        │
└────────────────────────────┬────────────────────────────┘
                             │ HTTP (8000)
┌────────────────────────────▼────────────────────────────┐
│              FastAPI 后端服务 (empire.server)            │
│                                                          │
│  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌────────────┐  │
│  │  人设引擎 │ │ 内容工厂 │ │ 上架管理 │ │ 订单/发货   │  │
│  └────┬─────┘ └────┬─────┘ └────┬─────┘ └─────┬──────┘  │
│       │             │             │               │       │
│  ┌────▼─────────────▼─────────────▼───────────────▼───┐  │
│  │              业务逻辑层 (arbitrage/)               │  │
│  │  inventory / order / listing / persona / content  │  │
│  └───────────────────────┬───────────────────────────┘  │
│                          │ SQLAlchemy Async             │
│  ┌───────────────────────▼───────────────────────────┐  │
│  │              SQLite 数据库 (empire.db)             │  │
│  │  products / listings / orders / sku_inventory /    │  │
│  │  persona_cards / inventory_transactions           │  │
│  └───────────────────────────────────────────────────┘  │
│                                                          │
│  ┌──────────────────────────────────────────────────┐   │
│  │  Playwright 浏览器自动化 (xianyu_adapter.py)     │   │
│  │  闲鱼登录 / 商品上架 / 订单同步 / 价格采集         │   │
│  └──────────────────────────────────────────────────┘   │
│                                                          │
│  ┌──────────────────────────────────────────────────┐   │
│  │  APScheduler 定时任务                             │   │
│  │  热点检测/策略匹配/动作执行/清仓检查/营销发布      │   │
│  └──────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────┘
```

---

## 二、环境要求

| 项目 | 要求 | 说明 |
|------|------|------|
| 操作系统 | Windows 10/11 或 Linux | 推荐 Windows（闲鱼自动化更稳定） |
| Python | 3.10+ | 建议 3.10 或 3.11 |
| 内存 | 最低 2GB，推荐 4GB+ | Playwright 浏览器会占用 ~500MB |
| 磁盘 | 最低 500MB 可用 | 数据库 + 浏览器缓存 + 日志 |
| 网络 | 稳定互联网连接 | 闲鱼/淘宝页面加载需要外网 |

### 依赖包（核心）

```
fastapi          # Web 框架
uvicorn          # ASGI 服务器
sqlalchemy       # ORM + 异步
aiosqlite        # SQLite 异步驱动
playwright       # 浏览器自动化
apscheduler      # 定时任务
pydantic         # 数据校验
```

---

## 三、部署步骤

### 3.1 解压项目

将项目压缩包解压到目标目录，例如 `D:\sell-everything\`：

```
sell-everything/
├── empire/                  # 主程序包
│   ├── arbitrage/           # V4 实物套利模块
│   ├── common/              # 公共组件（数据库/工具）
│   ├── store/               # 前端 + API 服务
│   ├── frontend/            # 前端页面
│   └── server.py            # 服务入口
├── data/                    # 数据目录（数据库/缓存）
├── logs/                    # 日志目录
└── requirements.txt         # 依赖清单
```

### 3.2 安装 Python 依赖

```bash
cd D:\sell-everything
pip install -r requirements.txt
```

如果安装慢，可以使用国内镜像：
```bash
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

### 3.3 安装 Playwright 浏览器

```bash
playwright install chromium
```

> 这会下载 Chromium 浏览器（约 150MB），用于闲鱼自动化操作。

### 3.4 验证安装

```bash
python -c "import empire; print('OK')"
```

输出 `OK` 表示安装成功。

---

## 四、配置说明

### 4.1 配置文件

配置文件位置：`empire/config.py` 或环境变量

| 配置项 | 默认值 | 说明 |
|--------|--------|------|
| `DATABASE_URL` | `sqlite+aiosqlite:///data/empire.db` | 数据库连接串 |
| `SERVER_HOST` | `0.0.0.0` | 服务监听地址 |
| `SERVER_PORT` | `8000` | 服务监听端口 |
| `LOG_LEVEL` | `INFO` | 日志级别 |
| `XIANYU_HEADLESS` | `False` | 闲鱼浏览器是否无头模式（建议 False） |
| `XIANYU_LOGIN_TIMEOUT` | `120` | 扫码登录超时时间（秒） |

### 4.2 闲鱼账号配置

首次使用需要扫码登录闲鱼账号，登录态会自动保存。详细步骤见《使用指南》。

---

## 五、启动服务

### 5.1 快速启动

```bash
cd D:\sell-everything
python -m empire.server
```

看到以下输出表示启动成功：
```
INFO:     Application startup complete.
INFO:     Uvicorn running on http://0.0.0.0:8000 (Press CTRL+C to quit)
```

### 5.2 后台运行（Windows）

使用 PowerShell 后台运行：

```powershell
Start-Process python -ArgumentList "-m", "empire.server" -WindowStyle Hidden
```

或使用 `nssm` 注册为 Windows 服务（生产环境推荐）。

### 5.3 后台运行（Linux）

```bash
nohup python -m empire.server > logs/server.log 2>&1 &
```

### 5.4 验证服务

打开浏览器访问：
- 首页：`http://localhost:8000/`
- API 文档：`http://localhost:8000/api/docs`
- 内容工厂演示：`http://localhost:8000/content-demo`
- V5 护城河：`http://localhost:8000/moat`

---

## 六、数据库初始化

首次启动会自动创建数据库和所有表结构，无需手动操作。

### 6.1 初始化预设人设

首次使用需要初始化人设卡片（5 套预设人设）：

**方式一：API 调用**
```bash
curl -X POST http://localhost:8000/api/v4/personas/seed
```

**方式二：Python 脚本**
```python
import asyncio
from empire.arbitrage.persona_engine import seed_preset_personas
asyncio.run(seed_preset_personas())
```

### 6.2 数据备份

数据库文件位置：`data/empire.db`

**手动备份**：直接复制 `empire.db` 文件到备份目录。

**自动备份建议**：每天凌晨备份一次，保留最近 7 天。

---

## 七、端口与防火墙

| 端口 | 协议 | 用途 | 是否需要开放 |
|------|------|------|-------------|
| 8000 | TCP | Web 服务 | 本地访问不需要，远程管理需要 |

> **安全建议**：8000 端口不要直接暴露到公网，如需远程访问请使用 VPN 或配置 Nginx 反向代理 + HTTPS。

---

## 八、常见部署问题

### Q1: 启动时报 `ModuleNotFoundError`

**原因**：依赖未安装完整。
**解决**：
```bash
pip install -r requirements.txt --force-reinstall
```

### Q2: Playwright 浏览器启动失败

**原因**：Chromium 未安装或缺少系统依赖。
**解决**：
```bash
playwright install chromium
playwright install-deps   # Linux 下需要
```

### Q3: 数据库被锁定

**原因**：SQLite 只支持单写，并发写入时可能出现。
**解决**：正常运行中不会出现，若出现重启服务即可。生产环境高并发建议换 PostgreSQL。

### Q4: 闲鱼页面加载异常

**原因**：网络问题或浏览器指纹被识别。
**解决**：
- 检查网络是否能正常访问闲鱼
- 确保 `headless=False`（有头模式更稳定）
- 清除浏览器缓存重新登录

---

## 九、服务监控

### 9.1 日志位置

- 服务日志：控制台输出（重定向到文件见 5.2/5.3）
- 错误日志：同服务日志，按级别区分

### 9.2 健康检查

```bash
curl http://localhost:8000/api/v4/orders/stats
```

返回 `{"success": true, ...}` 表示服务正常。

### 9.3 进程检查

```powershell
# Windows
Get-Process python | Where-Object { $_.MainWindowTitle -like "*empire*" }
```

```bash
# Linux
ps aux | grep empire.server
```

---

## 十、升级与回滚

### 升级步骤

1. 备份数据库：`cp data/empire.db data/empire.db.bak`
2. 停止旧服务
3. 替换新代码
4. 安装新依赖：`pip install -r requirements.txt`
5. 启动新服务
6. 验证功能正常

### 回滚步骤

1. 停止新服务
2. 恢复旧代码
3. 恢复数据库备份（如有结构变更）
4. 启动旧服务

---

**文档版本**: V4.0 Phase B
**最后更新**: 2026-08-27

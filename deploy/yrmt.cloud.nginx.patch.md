# ============================================
# 云端 nginx 补丁 — SAIG 比赛订单补配
# 目标文件: 云服务器 /etc/nginx/conf.d/ 或主配置
# 操作: 把 location / 从 try_files 改成 proxy_pass，并补缺失的 location
# ============================================

# --- 修改 1: location / 从 try_files 改成 proxy_pass ---
# BEFORE (yrmt.ssl.fixed.conf L98-100):
#   location / { try_files $uri $uri/ /index.html; }
# AFTER:
#   location / { proxy_pass http://127.0.0.1:7788; ... }

# --- 修改 2: 缺的 location 补在 location / 前面 ---
# 注意: 已有的 location 优先级更高（^~ 前缀），不要删

# ============================================
# 比赛订单 + Tier 功能补配 — 全部 → frp 7788 → 本地 8000
# ============================================

location ^~ /opc/ {
    proxy_pass http://127.0.0.1:7788/opc/;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}

location ^~ /enterprise {
    proxy_pass http://127.0.0.1:7788/enterprise;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}

location ^~ /reports {
    proxy_pass http://127.0.0.1:7788/reports;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}

location ^~ /spu {
    proxy_pass http://127.0.0.1:7788/spu;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}

location ^~ /products {
    proxy_pass http://127.0.0.1:7788/products;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}

location ^~ /admin {
    proxy_pass http://127.0.0.1:7788/admin;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}

# ============================================
# 二维码 API — 确保正确代理
# ============================================
location ^~ /api/opc/ {
    proxy_pass http://127.0.0.1:7788/api/opc/;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}

# ============================================
# 根路径 — 改成 proxy_pass（让所有未匹配请求 → Store 服务）
# 替换原来的 location / { try_files ... }
# ============================================
location / {
    proxy_pass http://127.0.0.1:7788;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}

# ============================================
# 执行步骤（在云服务器上）:
# ============================================
# 1. SSH 登录云服务器: ssh root@175.178.182.59
# 2. 找到 nginx 主配置: nginx -T | grep "server_name www.yrmt.top" -B10 -A50
# 3. 备份: cp /etc/nginx/conf.d/default.conf /etc/nginx/conf.d/default.conf.bak_$(date +%s)
# 4. 编辑 vi /etc/nginx/conf.d/default.conf 或找到包含 server_name 的文件
# 5. 把上面的 location 块加入 server { ... } 内（在已有的 location /api/ 后面即可）
# 6. 测试: nginx -t
# 7. 重载: nginx -s reload
# 8. 验证: curl http://www.yrmt.top/opc/阿兰手作-dfae
# ============================================


# ============================================
# 🔴 P0 补丁（2026-12-19 · 真实用户交付级）：梯度三/全局底座 API 必须显式代理
# 原因：云端原配置 yrmt.ssl.fixed.conf L114 有 location ^~ /api/（优先级高于
#       location / 兜底）——会把 /api/tier3/*、/api/spu/*、/api/order/*、/api/events/*
#       全部劫持到云端旧后端 → 梯度三页面能开但所有 LLM/审计/验收请求 Failed to fetch。
# nginx ^~ 前缀匹配选"最长前缀"，故 /api/tier3/ 等更长前缀天然压过 ^~ /api/，与位置无关。
# 以下 4 条加入 server{} 内即可（建议放在 location /api/ 之前，便于阅读）。
# ============================================

# --- 梯度三：LLM 解析/审计/工单/RAG/接待员（真实底座核心）---
location ^~ /api/tier3/ {
    proxy_pass http://127.0.0.1:7788/api/tier3/;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_read_timeout 90s;   # LLM 生成最长 ~15s/次，批量验收 6 项需 ~60s
}

# --- SPU 统一控制台审计与看板 ---
location ^~ /api/spu/ {
    proxy_pass http://127.0.0.1:7788/api/spu/;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}

# --- 跨梯度一键验收（#30/#31/#17/#11/#12/#13/#27/T4/T2）---
location ^~ /api/order/ {
    proxy_pass http://127.0.0.1:7788/api/order/;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_read_timeout 180s;  # 多单串行验收耗时较长
}

# --- 事件总线（实时交付大屏轮询 /api/tier3/metrics 已含于 /api/tier3/，此处兜 events）---
location ^~ /api/events/ {
    proxy_pass http://127.0.0.1:7788/api/events/;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}

# --- 静态资源兜底确认：/static/tier3/* 走 location / 兜底即可（云端原配置无 ^~ /static/），
#     但若 yrmt.ssl.fixed.conf 未来新增 ^~ /static/ 规则，必须同步加：
#     location ^~ /static/ { proxy_pass http://127.0.0.1:7788/static/; ... }
# ============================================

"""Storefront API — self-hosted digital goods shop with auto-delivery.

Endpoints:
  GET  /                  — storefront page (HTML)
  GET  /api/products      — list active products
  GET  /api/products/{id} — product detail
  POST /api/orders        — create an order (pending payment)
  POST /api/orders/{id}/pay — simulate payment (MVP; swap for LemonSqueezy webhook)
  GET  /d/{token}         — secure download endpoint
  POST /api/webhook/ls    — Lemon Squeezy payment webhook

Dashboard:
  GET  /api/dashboard     — empire overview (demands, builds, revenue)
  GET  /dashboard         — dashboard HTML page
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select

from config.settings import settings
from empire.common import events
from empire.common.db import (
    ActionStatus, ArbitrageStrategy, BuildStatus, Category, Channel, DemandCluster, HotEvent, HotEventStatus,
    MonitorSource, Order, OrderStatus, PainItem, Product, RawSignal, SessionLocal, SignalPlatform, TradingAction, WorkOrder,
)
from empire.common.monitor import monitor
from empire.intelligence.adapters import generate_source_id, run_channel_collection, test_channel
from empire.intelligence.scorer import top_demands
from empire.store.delivery import deliver_order, generate_download_link, validate_token, get_artifact_path_async
from empire.store.pricing import pricing_engine
from empire.store.payment import (
    create_payment_service,
    LianLianPayError,
)

log = logging.getLogger("empire.store")

_payment_service = None

def get_payment_service():
    """懒加载支付服务"""
    global _payment_service
    if _payment_service is None:
        _payment_service = create_payment_service()
    return _payment_service

store_app = FastAPI(title="Digital Empire Store", docs_url="/api/docs")


@store_app.on_event("startup")
async def _on_startup():
    from empire.common.db import init_db
    await init_db()
    log.info("Database initialized")

# Serve cover images under /static/cover_images (must mount before /static)
_COVER_DIR = Path(__file__).parent.parent.parent / "data" / "cover_images"
_COVER_DIR.mkdir(parents=True, exist_ok=True)
store_app.mount("/static/cover_images", StaticFiles(directory=str(_COVER_DIR)), name="cover_images")

# Serve the frontend assets (static files) under /static
# Frontend dir is empire/frontend/ (parent of store/ + frontend)
_FRONTEND_DIR = Path(__file__).parent.parent / "frontend"


class _NoCacheHTMLStatic(StaticFiles):
    """HTML 页面禁缓存：改版后用户刷新即见新版（图片等资源仍走默认缓存）。"""
    def file_response(self, full_path, stat_result, scope, status_code=200):
        resp = super().file_response(full_path, stat_result, scope, status_code)
        if str(full_path).endswith(".html"):
            resp.headers["Cache-Control"] = "no-cache, must-revalidate"
        return resp


store_app.mount("/static", _NoCacheHTMLStatic(directory=str(_FRONTEND_DIR)), name="frontend")

# SAIG #30 OPC 市集开店
try:
    from empire.store.opc_routes import router as _opc_router
    store_app.include_router(_opc_router)
    log.info("OPC routes (#30) mounted")
except Exception as e:
    log.warning("OPC routes mount failed: %s", e)

try:
    from empire.store.enterprise_routes import router as _ent_router
    store_app.include_router(_ent_router)
    log.info("Enterprise routes (#31) mounted")
except Exception as e:
    log.warning("Enterprise routes mount failed: %s", e)

# SAIG 亮点：统一 SPU 控制台 + 一键验收 + 人机闸口
try:
    from empire.store.spu_routes import router as _spu_router
    store_app.include_router(_spu_router)
    log.info("SPU console routes (亮点设计) mounted")
except Exception as e:
    log.warning("SPU console routes mount failed: %s", e)

# SAIG 梯度三：真实底座赋能（LLM/DB/QR/PDF）—— 独立 router，失败不影响主服务
try:
    from empire.store.tier3_routes import router as _tier3_router
    store_app.include_router(_tier3_router)
    log.info("Tier3 real-base routes mounted")
except Exception as e:
    log.warning("Tier3 real-base routes mount failed: %s", e)

# SAIG 梯度四：真实底座赋能（#12隐私/#13担保/#27报价）—— 独立 router，失败不影响主服务
try:
    from empire.store.tier4_routes import router as _tier4_router
    store_app.include_router(_tier4_router)
    log.info("Tier4 real-base routes mounted")
except Exception as e:
    log.warning("Tier4 real-base routes mount failed: %s", e)

# SAIG #12 专业级安全管控（qwen4-max 语义识别 + wan2.7 图片素材 + 三级分级/证据/报告）
try:
    from empire.store.privacy_sem_routes import router as _psem_router
    store_app.include_router(_psem_router)
    log.info("Tier4 privacy-semantic routes mounted")
except Exception as e:
    log.warning("Tier4 privacy-semantic routes mount failed: %s", e)

# SAIG #25 AIGC 合规中枢（qwen4-max 看图识标 + 版权分级 + PDF 报告 + 审计）
try:
    from empire.store.aigc_routes import router as _aigc_router
    store_app.include_router(_aigc_router)
    log.info("AIGC compliance hub routes (#25) mounted")
except Exception as e:
    log.warning("AIGC compliance routes mount failed: %s", e)

# SAIG 梯度二：核心高分攻坚单（#17扫码点单 + #11豚豚A2A）—— 独立 router，失败不影响主服务
try:
    from empire.store.tier2_routes import router as _tier2_router
    store_app.include_router(_tier2_router)
    log.info("Tier2 real-base routes mounted")
except Exception as e:
    log.warning("Tier2 real-base routes mount failed: %s", e)

# SAIG T04 文化创意与内容席：#22 文创图案 / #23 老街故事 / #24 活动策划报名
try:
    from empire.store.tier5_routes import router as _tier5_router
    store_app.include_router(_tier5_router)
    log.info("Tier5 (T04 culture seat) routes mounted")
except Exception as e:
    log.warning("Tier5 routes mount failed: %s", e)

# SAIG #23 专业级文旅导览引擎（分层讲解/三语/溯源/二维码/讲解员稿/分享卡）
try:
    from empire.store.story_guide import router as _story_guide_router
    store_app.include_router(_story_guide_router)
    log.info("Story guide (#23 pro tour engine) routes mounted")
except Exception as e:
    log.warning("Story guide routes mount failed: %s", e)

# SAIG #33 Mark印时间胶囊
try:
    from empire.store.capsule_routes import router as _capsule_router
    store_app.include_router(_capsule_router)
    log.info("Time capsule routes (#33) mounted")
except Exception as e:
    log.warning("Capsule routes mount failed: %s", e)

# SAIG #24 文化活动全生命周期AI运营系统（策划→物料→报名→提醒→签到→复盘）
try:
    from empire.store.event_routes import router as _event_router
    store_app.include_router(_event_router)
    log.info("Event lifecycle routes (#24 pro) mounted")
except Exception as e:
    log.warning("Event routes mount failed: %s", e)

# SAIG #27 物料清单和报价自动核算（核算引擎/大小写联动/错漏诊断/A4报价单导出）
try:
    from empire.store.quote_routes import router as _quote_router
    store_app.include_router(_quote_router)
    log.info("Quote engine routes (#27 pro) mounted")
except Exception as e:
    log.warning("Quote routes mount failed: %s", e)

# SAIG #13 互助单担保结算沙盒（LLM 风控+智能备注+AI调解+账单解读）
try:
    from empire.store.settle_routes import router as _settle_router
    store_app.include_router(_settle_router)
    log.info("Settlement routes (#13 pro LLM-driven) mounted")
except Exception as e:
    log.warning("Settlement routes mount failed: %s", e)

# SAIG #10 统一预警看板与人工复核闭环（公共安全值班智能中枢）
try:
    from empire.store.watch_routes import router as _watch_router
    store_app.include_router(_watch_router)
    log.info("Watch dashboard routes (#10 pro) mounted")
except Exception as e:
    log.warning("Watch routes mount failed: %s", e)

STOREFRONT_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>数字工具商店</title>
<style>
*{margin:0;padding:0;box-sizing:border-box}
body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;background:#0f1117;color:#e4e6eb}
header{background:linear-gradient(135deg,#1a1d29,#252836);padding:20px 40px;display:flex;align-items:center;justify-content:space-between}
header h1{font-size:22px;background:linear-gradient(90deg,#6366f1,#a855f7);-webkit-background-clip:text;-webkit-text-fill-color:transparent}
header a{color:#8b8fa3;text-decoration:none;font-size:14px}
.grid{max-width:1200px;margin:30px auto;padding:0 20px;display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:20px}
.card{background:#1a1d29;border:1px solid #2a2d3a;border-radius:12px;overflow:hidden;transition:transform .2s,border-color .2s}
.card:hover{transform:translateY(-4px);border-color:#6366f1}
.card .cover{width:100%;height:160px;object-fit:cover;background:#0f1117}
.card .card-body{padding:20px}
.card .badge{display:inline-block;font-size:11px;padding:2px 8px;border-radius:4px;background:#2a2d3a;color:#a855f7;margin-bottom:8px}
.card h3{font-size:16px;margin-bottom:8px;line-height:1.4}
.card p{font-size:13px;color:#8b8fa3;line-height:1.6;margin-bottom:12px}
.card .price{font-size:24px;font-weight:700;color:#6366f1}
.card .price small{font-size:13px;color:#8b8fa3;font-weight:400}
.card .btn{display:inline-block;margin-top:12px;padding:10px 20px;background:linear-gradient(90deg,#6366f1,#a855f7);color:#fff;border:none;border-radius:8px;font-size:14px;cursor:pointer;text-decoration:none}
.empty{text-align:center;padding:80px 20px;color:#8b8fa3}
</style>
</head>
<body>
<header>
<h1>⚡ 数字工具商店</h1>
<a href="/dashboard">控制台 →</a>
</header>
<div id="app"><div class="empty">加载中...</div></div>
<script>
fetch('/api/products').then(r=>r.json()).then(data=>{
  const app=document.getElementById('app');
  if(!data.products||data.products.length===0){app.innerHTML='<div class="empty">暂无商品。系统正在自动生产中，请稍后再来。</div>';return;}
  app.innerHTML='<div class="grid">'+data.products.map(p=>`
    <div class="card">
      ${p.cover_image_url?`<img class="cover" src="${p.cover_image_url}" alt="${p.name}" loading="lazy">`:''}
      <div class="card-body">
        <span class="badge">${p.product_type}</span>
        <h3>${p.name}</h3>
        <p>${(p.description||'').substring(0,120)}</p>
        <div class="price">¥${(p.price/100).toFixed(0)} <small>起</small></div>
        <a class="btn" href="/product/${p.id}">查看详情</a>
      </div>
    </div>`).join('')+'</div>';
}).catch(()=>{document.getElementById('app').innerHTML='<div class="empty">加载失败</div>';});
</script>
</body>
</html>"""


DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>帝国控制台 · Digital Empire Control</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"></script>
<style>
:root{--bg:#0b0e14;--panel:#141821;--border:#1e2433;--text:#e4e6eb;--dim:#6b7280;--accent:#6366f1;--purple:#a855f7;--green:#10b981;--red:#ef4444;--yellow:#f59e0b;--blue:#3b82f6}
*{margin:0;padding:0;box-sizing:border-box}
body{font-family:'SF Mono',Monaco,'Cascadia Code','Roboto Mono',Consolas,monospace;background:var(--bg);color:var(--text);font-size:13px;overflow-x:hidden}
.header{background:linear-gradient(135deg,#0f1320,#1a1f2e);border-bottom:1px solid var(--border);padding:12px 24px;display:flex;align-items:center;justify-content:space-between;position:sticky;top:0;z-index:100}
.header .title{display:flex;align-items:center;gap:12px}
.header .title h1{font-size:16px;font-weight:600;background:linear-gradient(90deg,var(--accent),var(--purple));-webkit-background-clip:text;-webkit-text-fill-color:transparent}
.header .pulse{width:8px;height:8px;border-radius:50%;background:var(--green);animation:pulse 2s infinite}
@keyframes pulse{0%,100%{opacity:1;box-shadow:0 0 0 0 rgba(16,185,129,.4)}50%{opacity:.6;box-shadow:0 0 0 6px rgba(16,185,129,0)}}
.header .meta{display:flex;gap:20px;font-size:11px;color:var(--dim)}
.header .meta span b{color:var(--text);font-weight:600}
.header a{color:var(--dim);text-decoration:none;font-size:12px;padding:4px 12px;border:1px solid var(--border);border-radius:4px;transition:.2s}
.header a:hover{border-color:var(--accent);color:var(--accent)}
.toolbar{padding:8px 24px;background:#0d1018;border-bottom:1px solid var(--border);display:flex;gap:12px;align-items:center;font-size:11px;color:var(--dim)}
.toolbar .dot{width:6px;height:6px;border-radius:50%;display:inline-block;margin-right:4px}
.dot-green{background:var(--green)}.dot-red{background:var(--red)}.dot-yellow{background:var(--yellow)}
.grid{padding:16px 24px;display:grid;gap:12px;grid-template-columns:repeat(12,1fr)}
.kpi{grid-column:span 2;background:var(--panel);border:1px solid var(--border);border-radius:6px;padding:14px;position:relative;overflow:hidden}
.kpi::before{content:'';position:absolute;top:0;left:0;width:3px;height:100%;background:var(--accent)}
.kpi.green::before{background:var(--green)}.kpi.purple::before{background:var(--purple)}.kpi.blue::before{background:var(--blue)}.kpi.yellow::before{background:var(--yellow)}.kpi.red::before{background:var(--red)}
.kpi .label{font-size:10px;color:var(--dim);text-transform:uppercase;letter-spacing:1px;margin-bottom:6px}
.kpi .value{font-size:26px;font-weight:700;font-variant-numeric:tabular-nums}
.kpi .sub{font-size:10px;color:var(--dim);margin-top:4px}
.kpi .sub .up{color:var(--green)}.kpi .sub .down{color:var(--red)}
.panel{background:var(--panel);border:1px solid var(--border);border-radius:6px;padding:14px}
.panel .ph{display:flex;justify-content:space-between;align-items:center;margin-bottom:10px}
.panel .ph h3{font-size:12px;color:var(--text);font-weight:600}
.panel .ph .tag{font-size:10px;padding:2px 6px;border-radius:3px;background:#1e2433;color:var(--dim)}
.col-6{grid-column:span 6}.col-4{grid-column:span 4}.col-8{grid-column:span 8}.col-3{grid-column:span 3}.col-12{grid-column:span 12}
canvas{max-height:200px}
table{width:100%;border-collapse:collapse;font-size:11px}
th{text-align:left;padding:6px 8px;color:var(--dim);font-weight:500;border-bottom:1px solid var(--border);font-size:10px;text-transform:uppercase;letter-spacing:.5px}
td{padding:6px 8px;border-bottom:1px solid #11151c;font-variant-numeric:tabular-nums}
tr:hover td{background:#11151c}
.badge{display:inline-block;font-size:10px;padding:1px 6px;border-radius:3px;font-weight:500}
.b-green{background:rgba(16,185,129,.15);color:var(--green)}.b-red{background:rgba(239,68,68,.15);color:var(--red)}
.b-yellow{background:rgba(245,158,11,.15);color:var(--yellow)}.b-blue{background:rgba(59,130,246,.15);color:var(--blue)}
.b-purple{background:rgba(168,85,247,.15);color:var(--purple)}.b-dim{background:#1e2433;color:var(--dim)}
.funnel{display:flex;align-items:center;gap:2px;margin:8px 0}
.funnel .stage{flex:1;text-align:center;padding:8px 4px;border-radius:4px;font-size:10px;position:relative;min-height:50px;display:flex;flex-direction:column;justify-content:center}
.funnel .stage .n{font-size:18px;font-weight:700}
.funnel .stage .l{font-size:9px;color:var(--dim);margin-top:2px}
.funnel .arrow{color:var(--dim);font-size:14px}
.event-stream{max-height:220px;overflow-y:auto;font-size:10px}
.event-stream::-webkit-scrollbar{width:4px}.event-stream::-webkit-scrollbar-thumb{background:var(--border);border-radius:2px}
.event-row{display:flex;gap:8px;padding:3px 0;border-bottom:1px solid #0f1219}
.event-row .ts{color:var(--dim);white-space:nowrap;width:65px}
.event-row .topic{width:160px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.event-row .summary{color:var(--dim);flex:1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.alert-row{display:flex;gap:8px;padding:4px 0;border-bottom:1px solid #0f1219;font-size:10px}
.alert-row .lvl{width:50px;font-weight:600}
.alert-row .msg{flex:1;color:var(--dim)}
.alert-row .ts{color:var(--dim);white-space:nowrap}
.loading{text-align:center;padding:40px;color:var(--dim)}
.spinner{display:inline-block;width:20px;height:20px;border:2px solid var(--border);border-top-color:var(--accent);border-radius:50%;animation:spin 1s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}
@media(max-width:1200px){.col-6{grid-column:span 12}.col-4{grid-column:span 12}.col-8{grid-column:span 12}.col-3{grid-column:span 6}.kpi{grid-column:span 4}}
</style>
</head>
<body>
<div class="header">
<div class="title"><div class="pulse" id="pulse"></div><h1>Digital Empire Control</h1><span style="font-size:10px;color:var(--dim)">v0.1</span></div>
<div class="meta" id="meta">
<span>UPTIME <b id="uptime">--</b></span>
<span>HEARTBEAT <b id="heartbeat">--</b></span>
<span>EVENTS <b id="total-events">0</b></span>
</div>
<a href="/">Storefront →</a>
</div>
<div class="toolbar" id="toolbar">
<span><span class="dot dot-green"></span>Monitor</span>
<span><span class="dot dot-green" id="intel-dot"></span>Intelligence</span>
<span><span class="dot dot-green" id="rd-dot"></span>R&D</span>
<span><span class="dot dot-green" id="factory-dot"></span>Factory</span>
<span><span class="dot dot-green" id="store-dot"></span>Store</span>
<span style="margin-left:auto">Auto-refresh: <b id="refresh-status">5s</b></span>
</div>
<div class="grid" id="dashboard">
<div class="loading"><div class="spinner"></div><div style="margin-top:8px">Loading telemetry...</div></div>
</div>

<script>
const REFRESH_MS=5000;
let revenueChart=null,buildChart=null,pipelineChart=null;

function fmt(n){return new Intl.NumberFormat().format(n)}
function fmtTime(iso){if(!iso)return'--';const d=new Date(iso);return d.toLocaleTimeString('en',{hour12:false})}
function fmtUptime(sec){const h=Math.floor(sec/3600),m=Math.floor((sec%3600)/60),s=Math.floor(sec%60);return `${h}h ${m}m ${s}s`}
function ago(iso){if(!iso)return'never';const s=(Date.now()-new Date(iso))/1000;if(s<60)return Math.floor(s)+'s ago';if(s<3600)return Math.floor(s/60)+'m ago';return Math.floor(s/3600)+'h ago'}
function stageDot(iso){if(!iso)return'dot-yellow';const s=(Date.now()-new Date(iso))/1000;return s<120?'dot-green':s<600?'dot-yellow':'dot-red'}

async function fetchJSON(url){const r=await fetch(url);return r.json()}

async function refresh(){
try{
const [db,mon]=await Promise.all([fetchJSON('/api/dashboard'),fetchJSON('/api/dashboard/monitor')]);
renderKPIs(db,mon);
renderPipeline(mon);
renderBuilds(mon);
renderRevenue(mon);
renderEvents(mon);
renderAlerts(mon);
renderDemands(db);
renderProducts(db);
renderMeta(mon);
}catch(e){console.error('Dashboard refresh error:',e);document.getElementById('pulse').style.background='var(--red)'}
}

function renderMeta(mon){
document.getElementById('uptime').textContent=fmtUptime(mon.uptime_seconds);
document.getElementById('heartbeat').textContent=ago(mon.last_heartbeat);
const total=Object.values(mon.total_events).reduce((a,b)=>a+b,0);
document.getElementById('total-events').textContent=fmt(total);
const stages=mon.pipeline_stages;
const dot=(s)=>{const d=document.getElementById(s+'-dot');if(!d)return;if(stages[s]&&stages[s].last_activity){d.className='dot '+stageDot(stages[s].last_activity)}else{d.className='dot dot-yellow'}};
['intel','rd','factory','store'].forEach(s=>{const m={intel:'intelligence',rd:'research',factory:'factory',store:'store'}[s];dot2(m,s)});
function dot2(k,id){const d=document.getElementById(id+'-dot');if(!d)return;if(stages[k]&&stages[k].last_activity){d.className='dot '+stageDot(stages[k].last_activity)}else{d.className='dot dot-yellow'}}
}

function renderKPIs(db,mon){
const r=db.stats.revenue||0;
const html=`
<div class="kpi green"><div class="label">Revenue (¥)</div><div class="value">${(r/100).toFixed(0)}</div><div class="sub">${db.stats.orders} orders</div></div>
<div class="kpi blue"><div class="label">Products</div><div class="value">${db.stats.products}</div><div class="sub">${db.stats.queued_builds} queued</div></div>
<div class="kpi purple"><div class="label">Demand Clusters</div><div class="value">${db.stats.clusters}</div><div class="sub">${db.stats.pain_items} pain items</div></div>
<div class="kpi yellow"><div class="label">Raw Signals</div><div class="value">${db.stats.raw_signals}</div><div class="sub">collected</div></div>
<div class="kpi ${mon.build_stats.success_rate>0.7?'green':'red'}"><div class="label">Build Success</div><div class="value">${(mon.build_stats.success_rate*100).toFixed(0)}%</div><div class="sub">${mon.build_stats.success}/${mon.build_stats.total} builds</div></div>
<div class="kpi"><div class="label">Self-Heals</div><div class="value">${mon.build_stats.total_heal_attempts}</div><div class="sub">auto-fix attempts</div></div>
`;
const el=document.getElementById('dashboard');
el.innerHTML=html+`
<div class="panel col-6"><div class="ph"><h3>Revenue Trend</h3><span class="tag">time-series</span></div><canvas id="revChart"></canvas></div>
<div class="panel col-6"><div class="ph"><h3>Pipeline Funnel</h3><span class="tag">real-time</span></div><div id="funnel"></div></div>
<div class="panel col-4"><div class="ph"><h3>Build Outcomes</h3><span class="tag">success rate</span></div><canvas id="buildChart" style="max-height:160px"></canvas></div>
<div class="panel col-4"><div class="ph"><h3>Event Throughput</h3><span class="tag">events/min</span></div><div id="event-rates"></div></div>
<div class="panel col-4"><div class="ph"><h3>Alerts & Incidents</h3><span class="tag" id="alert-count">0</span></div><div class="event-stream" id="alerts" style="max-height:160px"></div></div>
<div class="panel col-8"><div class="ph"><h3>Live Event Stream</h3><span class="tag">bus traffic</span></div><div class="event-stream" id="events"></div></div>
<div class="panel col-4"><div class="ph"><h3>Pricing Experiments</h3><span class="tag">MAB Thompson</span></div><div id="pricing"></div></div>
<div class="panel col-12"><div class="ph"><h3>Demand R&D Queue (Top 15)</h3><span class="tag">ranked by score</span></div><div style="overflow-x:auto"><table id="demand-table"></table></div></div>
<div class="panel col-12"><div class="ph"><h3>Product Catalog</h3><span class="tag">${db.stats.products} SKUs</span></div><div style="overflow-x:auto"><table id="product-table"></table></div></div>
`;
}

function renderPipeline(mon){
const s=mon.pipeline_stages;
const stages=[
{k:'intelligence',l:'Intelligence',c:'#6366f1'},
{k:'analysis',l:'Analysis',c:'#3b82f6'},
{k:'scoring',l:'Scoring',c:'#8b5cf6'},
{k:'research',l:'R&D',c:'#a855f7'},
{k:'factory',l:'Factory',c:'#ec4899'},
{k:'store',l:'Store',c:'#10b981'},
];
const maxN=Math.max(...stages.map(x=>s[x.k]?.entered||0),1);
let html='<div class="funnel">';
stages.forEach((st,i)=>{
const d=s[st.k]||{};
const w=((d.entered||0)/maxN)*100;
html+=`<div class="stage" style="background:${st.c}22;border:1px solid ${st.c}44;width:${Math.max(w,15)}%"><div class="n" style="color:${st.c}">${d.entered||0}</div><div class="l">${st.l}</div><div class="l" style="color:var(--dim)">${d.completed||0} done</div></div>`;
if(i<stages.length-1)html+='<div class="arrow">→</div>';
});
html+='</div>';
const el=document.getElementById('funnel');
if(el)el.innerHTML=html;
}

function renderRevenue(mon){
const data=mon.revenue_series||[];
const labels=data.map(d=>fmtTime(d.timestamp));
const revData=data.map(d=>d.revenue/100);
const ctx=document.getElementById('revChart');
if(!ctx)return;
if(revenueChart)revenueChart.destroy();
revenueChart=new Chart(ctx,{type:'line',data:{labels,datasets:[{label:'Revenue (¥)',data:revData,borderColor:'#10b981',backgroundColor:'rgba(16,185,129,.1)',fill:true,tension:.3,pointRadius:2}]},options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{display:false}},scales:{x:{display:false},y:{grid:{color:'#1e2433'},ticks:{color:'#6b7280',font:{size:10}}}}}});
}

function renderBuilds(mon){
const bs=mon.build_stats;
const ctx=document.getElementById('buildChart');
if(!ctx)return;
if(buildChart)buildChart.destroy();
buildChart=new Chart(ctx,{type:'doughnut',data:{labels:['Success','Failed'],datasets:[{data:[bs.success,bs.failed],backgroundColor:['#10b981','#ef4444'],borderWidth:0}]},options:{responsive:true,maintainAspectRatio:false,cutout:'65%',plugins:{legend:{position:'bottom',labels:{color:'#6b7280',font:{size:10}}}}}});
}

function renderEvents(mon){
const evts=mon.recent_events||[];
const colorMap={'raw.pain.signals':'#6366f1','analyzed.pain.items':'#3b82f6','product.dev.queue':'#8b5cf6','product.build.start':'#a855f7','product.build.complete':'#10b981','product.build.fail':'#ef4444','product.asset.ready':'#ec4899','order.placed':'#f59e0b','order.delivered':'#10b981','order.refunded':'#ef4444'};
const el=document.getElementById('events');
if(el)el.innerHTML=evts.slice(0,30).map(e=>`<div class="event-row"><span class="ts">${fmtTime(e.timestamp)}</span><span class="topic" style="color:${colorMap[e.topic]||'#6b7280'}">${e.topic}</span><span class="summary">${e.summary.substring(0,80)}</span></div>`).join('')||'<div style="padding:20px;color:var(--dim);text-align:center">No events yet</div>';

// Event rates
const rates=mon.event_rates_per_min||{};
const ratesEl=document.getElementById('event-rates');
if(ratesEl){
const sorted=Object.entries(rates).sort((a,b)=>b[1]-a[1]).slice(0,6);
ratesEl.innerHTML=sorted.map(([t,r])=>`<div style="display:flex;justify-content:space-between;padding:3px 0;font-size:10px"><span style="color:${colorMap[t]||'#6b7280'}">${t}</span><span style="color:var(--text);font-weight:600">${r}/min</span></div>`).join('')||'<div style="color:var(--dim);text-align:center;padding:10px">No data</div>';
}
}

function renderAlerts(mon){
const alerts=mon.alerts||[];
const el=document.getElementById('alerts');
const cnt=document.getElementById('alert-count');
if(cnt)cnt.textContent=alerts.length;
if(el)el.innerHTML=alerts.slice(0,10).map(a=>`<div class="alert-row"><span class="lvl" style="color:${a.level==='error'?'var(--red)':a.level==='warning'?'var(--yellow)':'var(--blue)'}">${a.level.toUpperCase()}</span><span class="msg">${a.message}</span><span class="ts">${fmtTime(a.timestamp)}</span></div>`).join('')||'<div style="color:var(--dim);text-align:center;padding:10px">No alerts</div>';
}

function renderPricing(mon){
// Show pricing snapshots if available
const snaps=mon.pricing_snapshots||[];
const el=document.getElementById('pricing');
if(!el)return;
if(snaps.length===0){el.innerHTML='<div style="color:var(--dim);text-align:center;padding:10px">No pricing experiments yet</div>';return}
el.innerHTML=snaps.slice(-1)[0].products?.map(p=>`<div style="padding:4px 0;border-bottom:1px solid #11151c"><div style="font-size:10px;color:var(--text)">${p.name?.substring(0,30)}</div><div style="font-size:10px;color:var(--dim)">¥${(p.best_price/100).toFixed(0)} · ${p.conversions} conv · ${p.impressions} imp</div></div>`).join(3)||'<div style="color:var(--dim);text-align:center;padding:10px">No data</div>';
}

function renderDemands(db){
const demands=db.demands||[];
const el=document.getElementById('demand-table');
if(!el)return;
el.innerHTML=`<thead><tr><th>#</th><th>Target Tool</th><th>Pain Summary</th><th>Score</th><th>Vol</th><th>Pain</th><th>Feasibility</th><th>Price</th><th>Status</th></tr></thead><tbody>${demands.map((d,i)=>{const sc=d.score;const cls=sc>0.5?'b-green':sc>0.2?'b-yellow':'b-red';const stCls={new:'b-dim',queued:'b-blue',dev:'b-purple',done:'b-green'}[d.status]||'b-dim';return `<tr><td>${i+1}</td><td style="font-weight:600">${d.target_tool||'-'}</td><td style="color:var(--dim);max-width:300px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${d.summary||''}</td><td><span class="badge ${cls}">${d.score.toFixed(3)}</span></td><td>${d.volume.toFixed(2)}</td><td>${d.pain?.toFixed(2)||'-'}</td><td>${d.feasibility?.toFixed(2)||'-'}</td><td>¥${d.suggested_price}</td><td><span class="badge ${stCls}">${d.status}</span></td></tr>`}).join('')}</tbody>`;
}

function renderProducts(db){
const products=db.products||[];
const el=document.getElementById('product-table');
if(!el)return;
el.innerHTML=`<thead><tr><th>SKU</th><th>Name</th><th>Type</th><th>Price</th><th>SHA256</th><th>Created</th></tr></thead><tbody>${products.map(p=>`<tr><td style="font-size:10px;color:var(--dim)">${p.sku}</td><td style="font-weight:600">${p.name}</td><td><span class="badge b-purple">${p.product_type}</span></td><td>¥${(p.price/100).toFixed(0)}</td><td style="font-size:10px;color:var(--dim)">${p.sha256?.substring(0,16)}...</td><td style="color:var(--dim)">${fmtTime(p.created_at)}</td></tr>`).join('')}</tbody>`;
}

// Init
refresh();
setInterval(refresh,REFRESH_MS);
</script>
</body>
</html>"""


# ------------------------------------------------------------------ storefront
@store_app.get("/", response_class=HTMLResponse)
async def storefront():
    return STOREFRONT_HTML


PAY_SUCCESS_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>支付成功 - 数字工具商店</title>
<style>
*{margin:0;padding:0;box-sizing:border-box}
body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;background:#0f1117;color:#e4e6eb;line-height:1.6;min-height:100vh}
header{background:linear-gradient(135deg,#1a1d29,#252836);padding:16px 40px;display:flex;align-items:center;justify-content:space-between}
header h1{font-size:20px;background:linear-gradient(90deg,#6366f1,#a855f7);-webkit-background-clip:text;-webkit-text-fill-color:transparent}
header a{color:#8b8fa3;text-decoration:none;font-size:14px;transition:.2s}
header a:hover{color:#a855f7}
.wrap{max-width:520px;margin:80px auto;padding:0 20px;text-align:center}
.icon-box{width:80px;height:80px;border-radius:50%;background:linear-gradient(135deg,#22c55e,#16a34a);display:flex;align-items:center;justify-content:center;margin:0 auto 24px;font-size:40px;box-shadow:0 12px 32px rgba(34,197,94,.35)}
.title{font-size:28px;font-weight:800;color:#f8fafc;margin-bottom:8px}
.subtitle{font-size:14px;color:#94a3b8;margin-bottom:32px}
.card{background:#1a1d29;border:1px solid #2a2d3a;border-radius:16px;padding:28px;text-align:left;margin-bottom:20px}
.card-row{display:flex;justify-content:space-between;padding:10px 0;border-bottom:1px solid rgba(255,255,255,.04);font-size:14px}
.card-row:last-child{border-bottom:none}
.card-row span:first-child{color:#6b7280}
.card-row span:last-child{color:#e2e8f0;font-weight:500}
.amount{font-size:36px;font-weight:800;color:#4ade80;text-align:center;padding:16px 0}
.download-btn{display:block;width:100%;padding:16px;background:linear-gradient(135deg,#6366f1,#a855f7);color:#fff;border:none;border-radius:12px;font-size:16px;font-weight:700;cursor:pointer;transition:.2s;text-decoration:none;text-align:center;margin-bottom:12px}
.download-btn:hover{transform:translateY(-1px);box-shadow:0 8px 24px rgba(99,102,241,.35)}
.back-btn{display:block;width:100%;padding:14px;background:transparent;color:#8b8fa3;border:1px solid #2a2d3a;border-radius:12px;font-size:14px;cursor:pointer;transition:.2s;text-decoration:none;text-align:center}
.back-btn:hover{border-color:#6366f1;color:#a5b4fc}
.loading{color:#6b7280;font-size:13px;margin-top:8px}
.tips{background:rgba(99,102,241,.06);border:1px solid rgba(99,102,241,.12);border-radius:10px;padding:14px;font-size:12px;color:#94a3b8;margin-top:16px;text-align:left;line-height:1.7}
.tips strong{color:#a5b4fc}
</style>
</head>
<body>
<header>
<h1>⚡ 数字工具商店</h1>
<a href="/">返回首页</a>
</header>
<div class="wrap">
  <div class="icon-box">✓</div>
  <h2 class="title">支付成功！</h2>
  <p class="subtitle">感谢您的购买，正在准备您的下载文件...</p>

  <div class="card">
    <div class="card-row"><span>订单号</span><span id="orderNo">-</span></div>
    <div class="card-row"><span>产品名称</span><span id="productName">-</span></div>
    <div class="card-row"><span>支付金额</span><span id="payAmount">-</span></div>
    <div class="card-row"><span>支付方式</span><span id="payMethod">-</span></div>
  </div>

  <a id="downloadBtn" class="download-btn" style="display:none" href="#" onclick="trackDownload()">
    📥 立即下载
  </a>
  <p id="loadingText" class="loading">正在确认订单状态，请稍候...</p>

  <a href="/" class="back-btn">返回首页继续购物</a>

  <div class="tips">
    <strong>温馨提示：</strong><br>
    • 下载链接有效期 72 小时，请尽快保存文件<br>
    • 如遇下载问题，请联系客服：support@yrmt.top<br>
    • 邮件可能会延迟送达，请检查垃圾邮件箱
  </div>
</div>

<script>
// 从 URL 获取订单号或直接调用查询接口
const params = new URLSearchParams(window.location.search);
const orderId = params.get('order_id') || params.get('out_trade_no') || params.get('merchant_transaction_id');

async function checkOrder() {
  if (!orderId) {
    document.getElementById('loadingText').textContent = '未找到订单信息';
    return;
  }
  document.getElementById('orderNo').textContent = orderId;
  try {
    const resp = await fetch('/api/pay/query/' + encodeURIComponent(orderId));
    const data = await resp.json();
    if (data.code === 0 && data.data) {
      const o = data.data;
      document.getElementById('productName').textContent = o.product_name || '数字产品';
      document.getElementById('payAmount').textContent = '¥' + (o.amount / 100).toFixed(2);
      document.getElementById('payMethod').textContent = payMethodName(o.payment_method);
      if (o.status === 'delivered' && o.download_link) {
        showDownload(o.download_link);
      } else if (o.status === 'paid') {
        document.getElementById('loadingText').textContent = '正在生成下载链接...';
        setTimeout(checkOrder, 2000);
      } else if (o.status === 'pending') {
        document.getElementById('loadingText').textContent = '支付确认中，请稍候...';
        setTimeout(checkOrder, 3000);
      } else {
        document.getElementById('loadingText').textContent = '订单状态异常: ' + o.status;
      }
    } else {
      document.getElementById('loadingText').textContent = '查询失败: ' + (data.msg || '未知错误');
    }
  } catch (e) {
    document.getElementById('loadingText').textContent = '网络错误，正在重试...';
    setTimeout(checkOrder, 3000);
  }
}

function showDownload(link) {
  document.getElementById('downloadBtn').style.display = 'block';
  document.getElementById('downloadBtn').href = link;
  document.getElementById('loadingText').textContent = '';
}

function payMethodName(m) {
  const map = { wechat: '微信支付', alipay: '支付宝', lianlian: '连连支付' };
  return map[m] || m || '-';
}

function trackDownload() {
  // 简单埋点
  try { fetch('/api/analytics/download?order_id=' + encodeURIComponent(orderId), { method: 'POST' }); } catch(e) {}
}

checkOrder();
</script>
</body>
</html>
"""


PAY_CANCEL_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>支付已取消 - 数字工具商店</title>
<style>
*{margin:0;padding:0;box-sizing:border-box}
body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;background:#0f1117;color:#e4e6eb;line-height:1.6;min-height:100vh}
header{background:linear-gradient(135deg,#1a1d29,#252836);padding:16px 40px;display:flex;align-items:center;justify-content:space-between}
header h1{font-size:20px;background:linear-gradient(90deg,#6366f1,#a855f7);-webkit-background-clip:text;-webkit-text-fill-color:transparent}
header a{color:#8b8fa3;text-decoration:none;font-size:14px;transition:.2s}
header a:hover{color:#a855f7}
.wrap{max-width:480px;margin:80px auto;padding:0 20px;text-align:center}
.icon-box{width:80px;height:80px;border-radius:50%;background:linear-gradient(135deg,#f59e0b,#d97706);display:flex;align-items:center;justify-content:center;margin:0 auto 24px;font-size:40px;box-shadow:0 12px 32px rgba(245,158,11,.3)}
.title{font-size:28px;font-weight:800;color:#f8fafc;margin-bottom:8px}
.subtitle{font-size:14px;color:#94a3b8;margin-bottom:32px;line-height:1.8}
.card{background:#1a1d29;border:1px solid #2a2d3a;border-radius:16px;padding:24px;text-align:left;margin-bottom:24px;font-size:13px;color:#94a3b8;line-height:1.8}
.card strong{color:#e2e8f0}
.retry-btn{display:block;width:100%;padding:16px;background:linear-gradient(135deg,#6366f1,#a855f7);color:#fff;border:none;border-radius:12px;font-size:16px;font-weight:700;cursor:pointer;transition:.2s;text-decoration:none;text-align:center;margin-bottom:12px}
.retry-btn:hover{transform:translateY(-1px);box-shadow:0 8px 24px rgba(99,102,241,.35)}
.back-btn{display:block;width:100%;padding:14px;background:transparent;color:#8b8fa3;border:1px solid #2a2d3a;border-radius:12px;font-size:14px;cursor:pointer;transition:.2s;text-decoration:none;text-align:center}
.back-btn:hover{border-color:#6366f1;color:#a5b4fc}
</style>
</head>
<body>
<header>
<h1>⚡ 数字工具商店</h1>
<a href="/">返回首页</a>
</header>
<div class="wrap">
  <div class="icon-box">!</div>
  <h2 class="title">支付已取消</h2>
  <p class="subtitle">您的支付尚未完成，订单已保留。<br>如有任何问题，欢迎联系客服。</p>

  <div class="card">
    <strong>订单号：</strong><span id="orderNo">-</span><br>
    <strong>常见原因：</strong>
    <ul style="margin:8px 0 0 20px">
      <li>主动关闭了支付页面</li>
      <li>支付余额不足</li>
      <li>支付过程中超时</li>
    </ul>
  </div>

  <a id="retryBtn" href="#" class="retry-btn">重新支付</a>
  <a href="/" class="back-btn">返回首页</a>
</div>

<script>
const params = new URLSearchParams(window.location.search);
const orderId = params.get('order_id') || params.get('out_trade_no') || params.get('merchant_transaction_id');
if (orderId) {
  document.getElementById('orderNo').textContent = orderId;
  document.getElementById('retryBtn').href = '/order/' + orderId;
} else {
  document.getElementById('orderNo').textContent = '未知';
  document.getElementById('retryBtn').href = '/';
  document.getElementById('retryBtn').textContent = '返回首页';
}
</script>
</body>
</html>
"""


@store_app.get("/pay/success", response_class=HTMLResponse)
async def pay_success():
    return PAY_SUCCESS_HTML


@store_app.get("/pay/cancel", response_class=HTMLResponse)
async def pay_cancel():
    return PAY_CANCEL_HTML


PRODUCT_DETAIL_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>产品详情</title>
<style>
*{margin:0;padding:0;box-sizing:border-box}
body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;background:#0f1117;color:#e4e6eb;line-height:1.6}
header{background:linear-gradient(135deg,#1a1d29,#252836);padding:16px 40px;display:flex;align-items:center;justify-content:space-between;position:sticky;top:0;z-index:100}
header h1{font-size:20px;background:linear-gradient(90deg,#6366f1,#a855f7);-webkit-background-clip:text;-webkit-text-fill-color:transparent}
header a{color:#8b8fa3;text-decoration:none;font-size:14px;transition:.2s}
header a:hover{color:#a855f7}
.pd-container{max-width:1100px;margin:24px auto;padding:0 20px}
.pd-breadcrumb{display:flex;align-items:center;gap:6px;margin-bottom:16px;font-size:12px;color:#6b7280}
.pd-breadcrumb a{color:#6b7280;text-decoration:none;transition:.2s}
.pd-breadcrumb a:hover{color:#6366f1}
.pd-hero{background:linear-gradient(135deg,#1a1f2e 0%,#252b3d 50%,#1e293b 100%);border:1px solid rgba(99,102,241,.15);border-radius:16px;overflow:hidden;margin-bottom:20px}
.pd-cover{width:100%;height:360px;object-fit:cover;display:block;background:#0f1117}
.pd-hero-body{padding:32px}
.pd-hero-top{display:flex;gap:24px;align-items:flex-start}
.pd-hero-info{flex:1}
.pd-type{display:inline-flex;align-items:center;gap:6px;padding:5px 14px;background:rgba(99,102,241,.12);border:1px solid rgba(99,102,241,.25);border-radius:20px;font-size:11px;color:#a5b4fc;font-weight:500;margin-bottom:12px}
.pd-title{font-size:28px;font-weight:800;color:#f8fafc;line-height:1.3;margin-bottom:8px}
.pd-desc{font-size:14px;color:#94a3b8;line-height:1.7;margin-bottom:16px;max-width:600px}
.pd-tags{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:16px}
.pd-tag{padding:3px 10px;background:rgba(99,102,241,.08);border:1px solid rgba(99,102,241,.12);border-radius:12px;font-size:11px;color:#818cf8}
.pd-buy{width:280px;flex-shrink:0;background:rgba(0,0,0,.3);border:1px solid rgba(255,255,255,.08);border-radius:12px;padding:20px}
.pd-price{font-size:36px;font-weight:800;color:#4ade80;margin-bottom:4px}
.pd-price-old{font-size:14px;color:#64748b;text-decoration:line-through;margin-bottom:12px}
.pd-buy-btn{display:block;width:100%;padding:14px;background:linear-gradient(135deg,#22c55e,#16a34a);color:#fff;border:none;border-radius:10px;font-size:15px;font-weight:700;cursor:pointer;transition:.2s;margin-bottom:12px;text-decoration:none;text-align:center}
.pd-buy-btn:hover{transform:translateY(-1px);box-shadow:0 8px 24px rgba(34,197,94,.3)}
.pd-guarantee{display:flex;flex-direction:column;gap:6px;font-size:11px;color:#94a3b8}
.pd-guarantee-item{display:flex;align-items:center;gap:6px}
.pd-features{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-top:20px}
.pd-feature{padding:16px;background:rgba(99,102,241,.04);border:1px solid rgba(99,102,241,.08);border-radius:10px;text-align:center}
.pd-feature-icon{font-size:24px;margin-bottom:6px}
.pd-feature-title{font-size:13px;font-weight:600;color:#e2e8f0;margin-bottom:2px}
.pd-feature-desc{font-size:11px;color:#94a3b8}
.pd-layout{display:grid;grid-template-columns:1fr 280px;gap:20px}
.pd-card{background:#1a1d29;border:1px solid #2a2d3a;border-radius:12px;padding:24px;margin-bottom:16px}
.pd-card-title{font-size:15px;font-weight:700;color:#e2e8f0;margin-bottom:14px;display:flex;align-items:center;gap:8px;padding-bottom:12px;border-bottom:1px solid rgba(255,255,255,.05)}
.pd-card-icon{width:28px;height:28px;border-radius:8px;display:flex;align-items:center;justify-content:center;font-size:14px;flex-shrink:0}
.pd-content{font-size:14px;color:#cbd5e1;line-height:1.8}
.pd-content p{margin-bottom:10px}
.pd-content ul{margin:8px 0 12px 20px}
.pd-content li{margin-bottom:6px}
.pd-content strong{color:#a5b4fc;font-weight:600}
.pd-content h1,.pd-content h2,.pd-content h3{color:#a5b4fc;font-weight:600;margin:12px 0 6px}
.pd-content h1{font-size:16px}.pd-content h2{font-size:15px}.pd-content h3{font-size:14px}
.pd-guide{font-size:13px;color:#cbd5e1;line-height:1.8;background:rgba(0,0,0,.2);border-radius:8px;padding:16px;border:1px solid rgba(255,255,255,.05)}
.pd-guide p{margin-bottom:10px}
.pd-guide ul{margin:8px 0 12px 20px}
.pd-guide li{margin-bottom:6px}
.pd-guide strong{color:#a5b4fc;font-weight:600}
.pd-pain{padding:14px;background:rgba(239,68,68,.06);border:1px solid rgba(239,68,68,.12);border-radius:10px;font-size:13px;color:#fca5a5;line-height:1.7}
.pd-pain p{margin-bottom:8px}.pd-pain ul{margin:6px 0 10px 20px}.pd-pain li{margin-bottom:4px}
.pd-toc{list-style:none;padding:0;margin:0}
.pd-toc li{padding:10px 0;border-bottom:1px solid rgba(255,255,255,.04);font-size:13px;color:#cbd5e1;display:flex;align-items:center;gap:10px}
.pd-toc li:last-child{border-bottom:none}
.pd-toc-num{width:26px;height:26px;border-radius:8px;background:rgba(99,102,241,.15);border:1px solid rgba(99,102,241,.15);color:#a5b4fc;display:flex;align-items:center;justify-content:center;font-size:12px;font-weight:600;flex-shrink:0}
.pd-side-row{display:flex;justify-content:space-between;font-size:12px;padding:8px 0;border-bottom:1px solid rgba(255,255,255,.04)}
.pd-side-row:last-child{border-bottom:none}
.pd-side-row span:first-child{color:#6b7280}
.pd-side-row span:last-child{color:#e2e8f0;font-weight:500}
.pd-platform-tabs{margin-bottom:10px}
.pd-platform-tab{display:inline-block;padding:7px 16px;border-radius:8px;font-size:12px;cursor:pointer;margin-right:6px;margin-bottom:6px;border:1px solid #2a2d3a;color:#6b7280;transition:.2s;font-weight:500}
.pd-platform-tab.active{background:linear-gradient(135deg,#6366f1,#a855f7);color:#fff;border-color:transparent}
.pd-platform-content{display:none;font-size:13px;color:#cbd5e1;line-height:1.8;padding:14px;background:rgba(0,0,0,.2);border-radius:8px;border:1px solid rgba(255,255,255,.04)}
.pd-platform-content.active{display:block}
.pd-platform-content p{margin-bottom:10px}
.pd-platform-content ul{margin:8px 0 12px 20px}
.pd-platform-content li{margin-bottom:6px}
.pd-platform-content strong{color:#a5b4fc;font-weight:600}
@media(max-width:900px){.pd-layout{grid-template-columns:1fr}.pd-hero-top{flex-direction:column}.pd-buy{width:100%}.pd-cover{height:200px}.pd-features{grid-template-columns:1fr}}
</style>
</head>
<body>
<header>
<h1>⚡ 数字工具商店</h1>
<a href="/">返回商店 →</a>
</header>
<div id="app"><div style="text-align:center;padding:80px 20px;color:#6b7280;">加载中...</div></div>
<script>
function esc(s){return String(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;')}
function fmtText(s){
  if(!s)return'';
  let t=esc(s);
  const lines=t.split('\\n');
  let html='',inUl=false,inOl=false;
  for(let line of lines){
    line=line.trim();
    if(!line){if(inUl){html+='</ul>';inUl=false}if(inOl){html+='</ol>';inOl=false}continue}
    if(line.match(/^(#{1,3})\s+(.+)/)){
      if(inUl){html+='</ul>';inUl=false}if(inOl){html+='</ol>';inOl=false}
      const lvl=RegExp.$1.length;const txt=RegExp.$2;
      html+=`<h${lvl}>${txt}</h${lvl}>`;
    } else if(line.match(/^[-•*]\s+(.+)/)){
      if(inOl){html+='</ol>';inOl=false}
      if(!inUl){html+='<ul>';inUl=true}
      html+=`<li>${RegExp.$1}</li>`;
    } else if(line.match(/^\d+[.)]\s+(.+)/)){
      if(inUl){html+='</ul>';inUl=false}
      if(!inOl){html+='<ol>';inOl=true}
      html+=`<li>${RegExp.$1}</li>`;
    } else {
      if(inUl){html+='</ul>';inUl=false}if(inOl){html+='</ol>';inOl=false}
      html+=`<p>${line}</p>`;
    }
  }
  if(inUl)html+='</ul>';if(inOl)html+='</ol>';
  html=html.replace(/\*\*([^*]+)\*\*/g,'<strong>$1</strong>');
  return html;
}
function switchTab(el,platform){
  document.querySelectorAll('.pd-platform-tab').forEach(t=>t.classList.remove('active'));
  document.querySelectorAll('.pd-platform-content').forEach(c=>c.classList.remove('active'));
  el.classList.add('active');
  document.querySelector('.pd-platform-content[data-platform="'+platform+'"]').classList.add('active');
}
const path=window.location.pathname;
const match=path.match(/\\/product\\/(\\d+)/);
if(!match){document.getElementById('app').innerHTML='<div style="text-align:center;padding:80px;color:#6b7280;">无效的产品ID</div>'}
else{
  const pid=match[1];
  fetch('/api/products/'+pid).then(r=>r.json()).then(p=>{
    if(!p||p.detail){document.getElementById('app').innerHTML='<div style="text-align:center;padding:80px;color:#6b7280;">产品不存在</div>';return}
    const typeLabels={launcher_pack:'启动器包',template_pack:'模板包',info_guide:'信息指南',mini_web_app:'轻量工具',standard_product:'标准产品'};
    const typeLabel=typeLabels[p.product_type]||p.product_type||'产品';
    const priceYuan=((p.price||0)/100).toFixed(0);
    const delivery=p.delivery_info||{};
    const toc=Array.isArray(p.table_of_contents)?p.table_of_contents:[];
    const platforms=p.marketing_copy_platforms||{};
    const painPoints=typeof p.pain_points_solved==='string'?p.pain_points_solved:JSON.stringify(p.pain_points_solved||'');
    document.getElementById('app').innerHTML=`
      <div class="pd-container">
        <div class="pd-breadcrumb">
          <a href="/">商店</a><span>/</span><span style="color:#64748b;">${esc(p.name)}</span>
        </div>
        <div class="pd-hero">
          ${p.cover_image_url?`<img class="pd-cover" src="${p.cover_image_url}" alt="${esc(p.name)}" onerror="this.style.display='none'">`:''}
          <div class="pd-hero-body">
            <div class="pd-hero-top">
              <div class="pd-hero-info">
                <div class="pd-type"><span style="width:6px;height:6px;border-radius:50%;background:#a5b4fc;display:inline-block;"></span>${esc(typeLabel)}</div>
                <div class="pd-title">${esc(p.name)}</div>
                <div class="pd-desc">${esc(p.description||'')}</div>
                ${p.tags?`<div class="pd-tags">${p.tags.split(',').filter(t=>t.trim()).map(t=>`<span class="pd-tag">${esc(t.trim())}</span>`).join('')}</div>`:''}
              </div>
              <div class="pd-buy">
                <div class="pd-price">¥${priceYuan}</div>
                <div class="pd-price-old">¥${(parseInt(priceYuan)*1.5).toFixed(0)}</div>
                <a class="pd-buy-btn" href="/dashboard#/factory/products">立即购买</a>
                <div class="pd-guarantee">
                  <div class="pd-guarantee-item">✓ 即时自动发货</div>
                  <div class="pd-guarantee-item">✓ 72小时有效下载</div>
                  <div class="pd-guarantee-item">✓ 7天无理由退款</div>
                  <div class="pd-guarantee-item">✓ 安全加密传输</div>
                </div>
              </div>
            </div>
            <div class="pd-features">
              <div class="pd-feature"><div class="pd-feature-icon">⚡</div><div class="pd-feature-title">即买即用</div><div class="pd-feature-desc">支付后自动发货，秒级交付</div></div>
              <div class="pd-feature"><div class="pd-feature-icon">🔒</div><div class="pd-feature-title">安全可靠</div><div class="pd-feature-desc">SHA256校验，加密下载链接</div></div>
              <div class="pd-feature"><div class="pd-feature-icon">💡</div><div class="pd-feature-title">专业支持</div><div class="pd-feature-desc">含详细使用指南和技术文档</div></div>
            </div>
          </div>
        </div>
        <div class="pd-layout">
          <div>
            ${p.marketing_copy?`<div class="pd-card"><div class="pd-card-title"><div class="pd-card-icon" style="background:rgba(34,197,94,.1);color:#4ade80;">📝</div>产品卖点</div><div class="pd-content">${fmtText(p.marketing_copy)}</div></div>`:''}
            ${painPoints?`<div class="pd-card"><div class="pd-card-title"><div class="pd-card-icon" style="background:rgba(239,68,68,.1);color:#f87171;">🔥</div>解决的痛点</div><div class="pd-pain">${fmtText(painPoints)}</div></div>`:''}
            ${p.usage_guide?`<div class="pd-card"><div class="pd-card-title"><div class="pd-card-icon" style="background:rgba(99,102,241,.1);color:#a5b4fc;">📖</div>使用指南</div><div class="pd-guide">${fmtText(p.usage_guide)}</div></div>`:''}
            ${toc.length?`<div class="pd-card"><div class="pd-card-title"><div class="pd-card-icon" style="background:rgba(234,179,8,.1);color:#fbbf24;">📋</div>产品目录</div><ul class="pd-toc">${toc.map((item,i)=>`<li><span class="pd-toc-num">${i+1}</span>${esc(typeof item==='string'?item:(item.title||item.name||''))}</li>`).join('')}</ul></div>`:''}
            ${Object.keys(platforms).length?`<div class="pd-card"><div class="pd-card-title"><div class="pd-card-icon" style="background:rgba(168,85,247,.1);color:#c084fc;">📣</div>多平台营销文案</div><div class="pd-platform-tabs">${Object.entries(platforms).map(([k,v],i)=>`<span class="pd-platform-tab ${i===0?'active':''}" onclick="switchTab(this,'${k}')">${{xiaohongshu:'小红书',douyin:'抖音',weibo:'微博',zhihu:'知乎',bilibili:'B站'}[k]||k}</span>`).join('')}</div>${Object.entries(platforms).map(([k,v],i)=>`<div class="pd-platform-content ${i===0?'active':''}" data-platform="${k}">${fmtText(v)}</div>`).join('')}</div>`:''}
          </div>
          <div>
            <div class="pd-card">
              <div class="pd-card-title"><div class="pd-card-icon" style="background:rgba(34,197,94,.1);color:#4ade80;">🚚</div>交付信息</div>
              <div class="pd-side-row"><span>交付方式</span><span>${esc(delivery.delivery_method||'即时下载')}</span></div>
              <div class="pd-side-row"><span>文件格式</span><span>${esc(delivery.file_format||'ZIP')}</span></div>
              <div class="pd-side-row"><span>文件大小</span><span>${esc(delivery.file_size||'-')}</span></div>
              <div class="pd-side-row"><span>下载有效期</span><span>72小时</span></div>
              <div class="pd-side-row"><span>退款保障</span><span>7天无理由</span></div>
            </div>
            ${p.seo_keywords?`<div class="pd-card"><div class="pd-card-title"><div class="pd-card-icon" style="background:rgba(99,102,241,.1);color:#a5b4fc;">🔍</div>SEO关键词</div><div style="display:flex;flex-wrap:wrap;gap:4px;">${p.seo_keywords.split(',').filter(k=>k.trim()).map(k=>`<span class="pd-tag">${esc(k.trim())}</span>`).join('')}</div></div>`:''}
            <div class="pd-card">
              <div class="pd-card-title"><div class="pd-card-icon" style="background:rgba(148,163,184,.1);color:#94a3b8;">ℹ️</div>产品元数据</div>
              <div class="pd-side-row"><span>SKU</span><span style="font-family:monospace;font-size:11px;">${esc(p.sku)}</span></div>
              <div class="pd-side-row"><span>SHA256</span><span style="font-family:monospace;font-size:11px;">${esc((p.sha256||'').substring(0,16))}...</span></div>
            </div>
          </div>
        </div>
      </div>`;
  }).catch(()=>{document.getElementById('app').innerHTML='<div style="text-align:center;padding:80px;color:#6b7280;">加载失败</div>'});
}
</script>
</body>
</html>"""


@store_app.get("/product/{product_id}", response_class=HTMLResponse)
async def product_detail_page(product_id: int):
    return PRODUCT_DETAIL_HTML


@store_app.get("/dashboard", response_class=HTMLResponse)
@store_app.get("/admin", response_class=HTMLResponse)
async def dashboard_page():
    """Serve the SPA admin panel (index.html)."""
    index_path = _FRONTEND_DIR / "index.html"
    if index_path.exists():
        return FileResponse(str(index_path), media_type="text/html")
    return HTMLResponse("<h1>Frontend not built. Run the build script.</h1>", status_code=500)


# ------------------------------------------------------------------ API
@store_app.get("/api/products")
async def list_products():
    async with SessionLocal() as session:
        stmt = select(Product).where(Product.is_active == True).order_by(Product.created_at.desc())  # noqa: E712
        result = await session.execute(stmt)
        products = result.scalars().all()
        return {"products": [_product_dict(p) for p in products]}


@store_app.get("/api/products/{product_id}")
async def get_product(product_id: int):
    async with SessionLocal() as session:
        p = await session.get(Product, product_id)
        if not p:
            raise HTTPException(404, "Product not found")
        d = _product_dict(p)
        d["faq"] = p.faq_text
        d["marketing_points"] = []
        # 使用定价引擎获取动态价格（确保展示价与实际支付价一致）
        if p.id not in pricing_engine._arms:
            pricing_engine.init_product(p.id, p.price * 100)
        display_price = pricing_engine.select_price(p.id)
        pricing_engine.record_impression(p.id, display_price)
        d["price"] = display_price  # 覆盖为动态定价
        d["base_price"] = p.price * 100  # 保留基础价用于划线价展示
        return d


@store_app.post("/api/orders")
async def create_order(request: Request):
    body = await request.json()
    product_id = body.get("product_id")
    email = body.get("email", "")
    display_price = body.get("price")  # 前端传入的展示价（用于确保价格一致性）
    async with SessionLocal() as session:
        product = await session.get(Product, product_id)
        if not product:
            raise HTTPException(404, "Product not found")
        # 初始化定价引擎
        if product.id not in pricing_engine._arms:
            pricing_engine.init_product(product.id, product.price * 100)

        # 价格校验：如果前端传了展示价，验证其为有效价格档位或覆盖价格，防止篡改
        price = None
        if display_price is not None:
            display_price = int(display_price)
            arms = pricing_engine.get_arms(product.id)
            override = pricing_engine.get_override(product.id)
            is_valid_arm = any(p == display_price for p in arms)
            is_valid_override = (override is not None and display_price == override)
            if is_valid_arm or is_valid_override:
                price = display_price
            else:
                log.warning("订单价格 %s 不在有效档位中，使用动态定价", display_price)

        if price is None:
            price = pricing_engine.select_price(product.id)
            # 注意：不在此处记录曝光，商品详情页已经记录过了
            # 只有当没有前端传价时（兼容老逻辑）才记录
            if display_price is None:
                pricing_engine.record_impression(product.id, price)

        order = Order(
            product_id=product_id,
            channel="self_store",
            customer_email=email,
            amount=price,
            status=OrderStatus.PENDING,
        )
        session.add(order)
        await session.commit()
        return {"order_id": order.id, "amount": price, "status": "pending"}


@store_app.post("/api/orders/{order_id}/pay")
async def pay_order(order_id: int, request: Request):
    """创建支付并返回支付信息

    Body: {method?: "lianlian"|"wechat"|"alipay"} （可选，默认 lianlian）

    返回：
    - lianlian: {payment_url, ...} 前端跳转收银台
    - wechat/alipay: {qr_content, ...} 前端生成二维码
    - 已支付: {status: "delivered", download_link}
    """
    try:
        body = await request.json()
    except Exception:
        body = {}
    method = body.get("method", "lianlian")

    async with SessionLocal() as session:
        order = await session.get(Order, order_id)
        if not order:
            raise HTTPException(404, "Order not found")

        # 已支付直接返回
        if order.status in (OrderStatus.PAID, OrderStatus.DELIVERED):
            return {
                "order_id": order.id,
                "status": order.status.value,
                "download_link": order.download_link,
                "method": order.payment_method,
            }

        # 如果订单还没设置支付方式/外部交易号，先创建支付
        if not order.payment_method or not order.external_txn:
            svc = get_payment_service()
            if not svc.available_methods:
                # 没有配置真实支付，走模拟模式（兼容老逻辑）
                log.warning("未配置支付通道，使用模拟支付")
                order.status = OrderStatus.PAID
                pricing_engine.record_conversion(order.product_id, order.amount)
                await session.commit()
                await deliver_order(order_id)
                await session.refresh(order)
                await events.publish(events.TOPIC_ORDER_PLACED, {
                    "order_id": order.id, "product_id": order.product_id, "amount": order.amount,
                })
                return {"order_id": order.id, "status": "delivered", "download_link": order.download_link}

            out_trade_no = f"EMP{order_id:08d}{int(order.created_at.timestamp())}"
            subject = f"订单 #{order_id}"
            info_order = f'{{"order_id":{order_id},"product_id":{order.product_id}}}'

            try:
                pay_result = svc.create_payment(
                    method=method,
                    order_no=out_trade_no,
                    amount_fen=order.amount,
                    subject=subject,
                    info_order=info_order,
                )
            except LianLianPayError as e:
                log.error("创建支付失败: %s", e)
                raise HTTPException(500, f"支付创建失败: {e}")

            order.payment_method = method
            order.external_txn = out_trade_no
            await session.commit()
        else:
            # 已有外部交易号，重新生成支付链接（幂等：同一个订单支持切换支付方式？）
            # 注意：连连的 merchant_transaction_id 是幂等的，同一个ID重复创单返回相同结果
            # 所以更换支付方式需要重新生成 external_txn
            if order.payment_method != method:
                # 支付方式变了，用新的 external_txn 重新创单
                svc = get_payment_service()
                out_trade_no = f"EMP{order_id:08d}{int(order.created_at.timestamp())}{method}"
                subject = f"订单 #{order_id}"
                info_order = f'{{"order_id":{order_id},"product_id":{order.product_id}}}'
                try:
                    pay_result = svc.create_payment(
                        method=method,
                        order_no=out_trade_no,
                        amount_fen=order.amount,
                        subject=subject,
                        info_order=info_order,
                    )
                except LianLianPayError as e:
                    log.error("切换支付方式失败: %s", e)
                    raise HTTPException(500, f"支付创建失败: {e}")
                order.payment_method = method
                order.external_txn = out_trade_no
                await session.commit()
            else:
                # 同一种支付方式重复点击，查询现有订单的支付链接
                # 连连创单接口是幂等的，重新调一次获取 payment_url
                svc = get_payment_service()
                out_trade_no = order.external_txn
                subject = f"订单 #{order_id}"
                info_order = f'{{"order_id":{order_id},"product_id":{order.product_id}}}'
                try:
                    pay_result = svc.create_payment(
                        method=method,
                        order_no=out_trade_no,
                        amount_fen=order.amount,
                        subject=subject,
                        info_order=info_order,
                    )
                except LianLianPayError as e:
                    log.error("重新获取支付链接失败: %s", e)
                    raise HTTPException(500, f"支付创建失败: {e}")

        resp = {
            "order_id": order_id,
            "status": "pending",
            "method": method,
            "actual_method": pay_result.get("actual_method", method),
            "amount": order.amount,
            "amount_yuan": order.amount / 100,
            "payment_url": pay_result.get("payment_url", ""),
        }

        return resp


@store_app.get("/d/{token}")
async def download(token: str):
    """Secure download endpoint — 持久化 token，服务重启不失效。"""
    product_id = await validate_token(token)
    if product_id is None:
        raise HTTPException(403, "Invalid or expired download link")
    path = await get_artifact_path_async(product_id)
    if not path or not path.exists():
        raise HTTPException(404, "File not found")
    return FileResponse(path, filename=path.name)


@store_app.post("/api/webhook/ls")
async def lemonsqueezy_webhook(request: Request):
    """Lemon Squeezy payment webhook handler."""
    # MVP: just log. Production: verify signature, extract order, deliver.
    body = await request.body()
    log.info("LemonSqueezy webhook received: %s", body[:200])
    return {"status": "ok"}


# ================================================================== 支付 API

@store_app.get("/api/pay/methods")
async def available_payment_methods():
    """获取可用的支付方式列表"""
    svc = get_payment_service()
    return {
        "methods": svc.available_methods,
        "has_wechat": "wechat" in svc.available_methods,
        "has_alipay": "alipay" in svc.available_methods,
    }


@store_app.post("/api/pay/create")
async def create_payment(request: Request):
    """创建支付订单，返回跳转地址（连连）或二维码内容（微信/支付宝）

    Body: {order_id: int, method: "lianlian"|"wechat"|"alipay"}
    - lianlian: 托管收银台，返回 payment_url，前端跳转
    - wechat / alipay: 扫码支付，返回 qr_content，前端生成二维码
    """
    data = await request.json()
    order_id = data.get("order_id")
    method = data.get("method", "lianlian")

    if not order_id:
        raise HTTPException(400, "缺少 order_id")
    if method not in ("lianlian", "wechat", "alipay"):
        raise HTTPException(400, "不支持的支付方式")

    async with SessionLocal() as session:
        order = await session.get(Order, order_id)
        if not order:
            raise HTTPException(404, "订单不存在")
        if order.status == OrderStatus.PAID or order.status == OrderStatus.DELIVERED:
            return {"order_id": order_id, "status": "paid", "download_link": order.download_link}
        if order.status != OrderStatus.PENDING:
            raise HTTPException(400, f"订单状态不支持支付: {order.status}")

        svc = get_payment_service()
        if not svc.available_methods:
            # 没有配置真实支付，走模拟模式
            log.warning("未配置支付通道，使用模拟支付")
            return {
                "order_id": order_id,
                "status": "mock",
                "payment_url": "",
                "qr_content": "",
                "message": "未配置支付通道，可调用 /api/orders/{id}/pay 模拟支付",
            }

        # 生成商户订单号
        out_trade_no = f"EMP{order_id:08d}{int(order.created_at.timestamp())}"
        subject = f"订单 #{order_id}"
        info_order = f'{{"order_id":{order_id},"product_id":{order.product_id}}}'

        try:
            pay_result = svc.create_payment(
                method=method,
                order_no=out_trade_no,
                amount_fen=order.amount,
                subject=subject,
                info_order=info_order,
            )
        except LianLianPayError as e:
            log.error("创建支付失败: %s", e)
            raise HTTPException(500, f"支付创建失败: {e}")

        # 更新订单的支付方式和外部交易号
        order.payment_method = method
        order.external_txn = out_trade_no
        await session.commit()

        resp = {
            "order_id": order_id,
            "status": "pending",
            "method": method,
            "amount": order.amount,
            "amount_yuan": order.amount / 100,
            "payment_url": pay_result.get("payment_url", ""),
        }

        return resp


@store_app.get("/api/pay/query/{order_id}")
async def query_payment(order_id: str):
    """查询订单支付状态（前端轮询用）

    order_id 支持两种格式：
    - 纯数字：内部订单 ID
    - 字符串：外部交易号（merchant_transaction_id / out_trade_no）
    """
    async with SessionLocal() as session:
        from sqlalchemy import select
        # 根据格式查找订单
        if order_id.isdigit():
            order = await session.get(Order, int(order_id))
        else:
            stmt = select(Order).where(Order.external_txn == order_id)
            result_obj = await session.execute(stmt)
            order = result_obj.scalar_one_or_none()

        if not order:
            return {"code": 404, "msg": "订单不存在", "data": None}

        # 取产品信息
        product = await session.get(Product, order.product_id)
        product_name = product.name if product else ""

        def _resp(paid: bool):
            return {
                "code": 0,
                "msg": "ok",
                "data": {
                    "order_id": order.id,
                    "paid": paid,
                    "status": order.status.value,
                    "download_link": order.download_link,
                    "amount": order.amount,
                    "product_name": product_name,
                    "payment_method": order.payment_method,
                    "external_txn": order.external_txn,
                },
            }

        # 如果已经支付成功，直接返回
        if order.status in (OrderStatus.PAID, OrderStatus.DELIVERED):
            return _resp(True)

        # 如果有外部交易号，去第三方查询
        if order.external_txn and order.payment_method:
            svc = get_payment_service()
            try:
                result = svc.query_order(order.payment_method, order.external_txn)
                # 全部走连连 v3 格式判断
                order_info = result.get("order", {})
                payment_data = order_info.get("payment_data", {})
                is_paid = (
                    result.get("return_code") == "SUCCESS"
                    and payment_data.get("payment_status") == "PS"
                )

                if is_paid:
                    # 确认支付成功，更新订单
                    await _confirm_payment(session, order, result)
                    return _resp(True)
            except Exception as e:
                log.warning("查询支付状态失败: %s", e)

        return _resp(False)


@store_app.post("/api/pay/notify/wechat")
async def wechat_pay_notify(request: Request):
    """微信支付回调（已迁移至连连支付）

    所有支付方式均通过连连支付聚合，统一回调走 /api/pay/notify/lianlian。
    保留此接口以防旧配置调用，返回成功避免对方重试。
    """
    log.warning("收到微信原生支付回调（已迁移至连连），请确认回调地址配置")
    return {"code": "SUCCESS", "message": "OK"}


@store_app.post("/api/pay/notify/alipay")
async def alipay_pay_notify(request: Request):
    """支付宝支付回调（已迁移至连连支付）

    所有支付方式均通过连连支付聚合，统一回调走 /api/pay/notify/lianlian。
    保留此接口以防旧配置调用，返回成功避免对方重试。
    """
    log.warning("收到支付宝原生支付回调（已迁移至连连），请确认回调地址配置")
    return "success"


@store_app.post("/api/pay/notify/lianlian")
async def lianlian_pay_notify(request: Request):
    """连连支付异步回调（最重要，订单状态以此为准）

    连连 v3 API：POST JSON，header 带 signature/timezone/timestamp/sign-type。
    验签通过且 payment_data.payment_status == "PS" 则确认支付成功。
    必须返回 {"code":"200","message":"success"} 否则连连会重试 15 次。
    """
    body_raw = await request.body()
    body_str = body_raw.decode("utf-8")
    signature = request.headers.get("signature", "")

    try:
        body_data = json.loads(body_str)
    except json.JSONDecodeError:
        log.error("连连回调: JSON 解析失败")
        return {"code": "9999", "message": "invalid json"}

    svc = get_payment_service()
    try:
        svc.verify_lianlian_notify(body_data, signature)
    except LianLianPayError as e:
        log.error("连连回调验签失败: %s", e)
        return {"code": "9999", "message": "sign verify failed"}

    merchant_transaction_id = body_data.get("merchant_transaction_id", "")
    payment_data = body_data.get("payment_data", {})
    payment_status = payment_data.get("payment_status", "")
    txn_id = body_data.get("ll_transaction_id", "")  # 连连流水号

    if payment_status != "PS":
        log.info("连连回调: 订单 %s 状态 %s", merchant_transaction_id, payment_status)
        return {"code": "200", "message": "success"}

    async with SessionLocal() as session:
        from sqlalchemy import select
        stmt = select(Order).where(Order.external_txn == merchant_transaction_id)
        result_obj = await session.execute(stmt)
        order = result_obj.scalar_one_or_none()

        if not order:
            log.warning("连连回调: 找不到订单 %s", merchant_transaction_id)
            return {"code": "200", "message": "success"}

        # 幂等：已支付则直接返回成功
        if order.status in (OrderStatus.PAID, OrderStatus.DELIVERED):
            return {"code": "200", "message": "success"}

        await _confirm_payment(session, order, body_data, txn_id=txn_id)

    return {"code": "200", "message": "success"}


async def _confirm_payment(session, order: Order, pay_result: dict, txn_id: str = ""):
    """确认支付成功：更新订单、记录转化、自动交付"""
    from datetime import datetime, timezone
    order.status = OrderStatus.PAID
    order.paid_at = datetime.now(timezone.utc)
    if txn_id:
        order.external_txn = txn_id

    pricing_engine.record_conversion(order.product_id, order.amount)
    await session.commit()  # 先提交状态变更，发货逻辑依赖 PAID 状态

    await deliver_order(order.id)
    await session.refresh(order)

    await events.publish(events.TOPIC_ORDER_PLACED, {
        "order_id": order.id,
        "product_id": order.product_id,
        "amount": order.amount,
    })
    log.info("订单 #%s 支付确认成功，金额 %d 分", order.id, order.amount)


# ================================================================== V5.0 产品富化 API
@store_app.post("/api/products/{product_id}/enrich")
async def enrich_product_api(product_id: int):
    """为单个产品生成完整的痛点、用法、目录、营销文案等内容。"""
    try:
        from empire.store.product_enricher import enrich_product
        ok = await enrich_product(product_id)
        if ok:
            return {"success": True, "message": f"产品 #{product_id} 富化完成"}
        else:
            return {"success": False, "error": f"产品 #{product_id} 富化失败"}
    except Exception as exc:
        log.error("Enrich product API error: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/products/enrich-all")
async def enrich_all_products_api():
    """批量为所有未富化的产品生成完整内容。"""
    try:
        from empire.store.product_enricher import enrich_all_products
        result = await enrich_all_products(max_count=100)
        return {"success": True, **result}
    except Exception as exc:
        log.error("Enrich all API error: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.get("/api/enrichment/status")
async def enrichment_status():
    """获取所有产品的富化状态。"""
    async with SessionLocal() as session:
        stmt = select(Product)
        result = await session.execute(stmt)
        products = result.scalars().all()
        total = len(products)
        enriched = sum(1 for p in products if p.enriched)
        pending = total - enriched
        return {
            "total": total,
            "enriched": enriched,
            "pending": pending,
            "progress": f"{enriched}/{total}",
            "products": [
                {
                    "id": p.id,
                    "name": p.name,
                    "enriched": p.enriched,
                    "enriched_at": p.enriched_at.isoformat() if p.enriched_at else None,
                }
                for p in products
            ],
        }


@store_app.get("/api/products/{product_id}/marketing")
async def get_marketing_copy(product_id: int):
    """获取产品的多平台营销文案。"""
    async with SessionLocal() as session:
        p = await session.get(Product, product_id)
        if not p:
            raise HTTPException(404, "Product not found")

        import json as _json
        platforms = {}
        if p.marketing_copy_platforms:
            try:
                platforms = _json.loads(p.marketing_copy_platforms)
            except Exception:
                platforms = {}

        return {
            "product_id": p.id,
            "product_name": p.name,
            "main_copy": p.marketing_copy or "",
            "platforms": platforms,
        }


# ================================================================== V5.0 营销发布 API

@store_app.post("/api/marketing/publish/{product_id}/{platform}")
async def publish_marketing_api(product_id: int, platform: str):
    """发布产品营销文案到指定社交平台。"""
    try:
        from empire.store.marketing_publisher import publish_to_platform
        result = await publish_to_platform(product_id, platform, headless=True)
        return result
    except Exception as exc:
        log.error("Marketing publish API error: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc), "platform": platform}


@store_app.post("/api/marketing/publish-all/{product_id}")
async def publish_all_platforms_api(product_id: int):
    """发布产品营销文案到所有支持的平台。"""
    try:
        from empire.store.marketing_publisher import publish_product_all_platforms
        result = await publish_product_all_platforms(product_id, headless=True)
        return {"success": True, **result}
    except Exception as exc:
        log.error("Marketing publish-all API error: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/marketing/batch-publish")
async def batch_publish_api():
    """批量发布所有已富化产品的营销文案。"""
    try:
        from empire.store.marketing_publisher import batch_publish
        result = await batch_publish(headless=True, max_count=10)
        return {"success": True, **result}
    except Exception as exc:
        log.error("Batch publish API error: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.get("/api/marketing/platforms")
async def marketing_platforms_api():
    """获取支持发布营销文案的平台列表。"""
    from empire.store.marketing_publisher import PUBLISH_PLATFORMS
    return {
        "platforms": [
            {
                "id": pid,
                "name": cfg["name"],
                "max_length": cfg["max_length"],
                "publish_url": cfg["publish_url"],
            }
            for pid, cfg in PUBLISH_PLATFORMS.items()
        ]
    }


# ------------------------------------------------------------------ schedule task API
@store_app.get("/api/schedule/tasks")
async def list_schedule_tasks_api():
    """获取所有定时任务列表。"""
    from empire.store.marketing_scheduler import list_tasks
    tasks = await list_tasks()
    return {"tasks": tasks}


@store_app.get("/api/schedule/tasks/{task_id}")
async def get_schedule_task_api(task_id: int):
    """获取单个定时任务详情。"""
    from empire.store.marketing_scheduler import get_task
    task = await get_task(task_id)
    if not task:
        return {"detail": "Task not found"}, 404
    return {"task": task}


@store_app.post("/api/schedule/tasks")
async def create_schedule_task_api(request: Request):
    """创建新的定时任务。"""
    from empire.store.marketing_scheduler import create_task
    data = await request.json()
    try:
        task = await create_task(data)
        return {"success": True, "task_id": task.id}
    except Exception as exc:
        log.error("Create schedule task error: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.put("/api/schedule/tasks/{task_id}")
async def update_schedule_task_api(task_id: int, request: Request):
    """更新定时任务配置。"""
    from empire.store.marketing_scheduler import update_task
    data = await request.json()
    try:
        task = await update_task(task_id, data)
        if not task:
            return {"detail": "Task not found"}, 404
        return {"success": True}
    except Exception as exc:
        log.error("Update schedule task error: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.delete("/api/schedule/tasks/{task_id}")
async def delete_schedule_task_api(task_id: int):
    """删除定时任务。"""
    from empire.store.marketing_scheduler import delete_task
    try:
        ok = await delete_task(task_id)
        if not ok:
            return {"detail": "Task not found"}, 404
        return {"success": True}
    except Exception as exc:
        log.error("Delete schedule task error: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/schedule/tasks/{task_id}/toggle")
async def toggle_schedule_task_api(task_id: int, request: Request):
    """启用/禁用定时任务。"""
    from empire.store.marketing_scheduler import toggle_task
    data = await request.json()
    enabled = data.get("enabled", True)
    try:
        task = await toggle_task(task_id, enabled)
        if not task:
            return {"detail": "Task not found"}, 404
        return {"success": True, "status": task.status}
    except Exception as exc:
        log.error("Toggle schedule task error: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/schedule/tasks/{task_id}/run")
async def run_schedule_task_api(task_id: int):
    """立即手动触发定时任务执行。"""
    from empire.store.marketing_scheduler import run_task_now
    try:
        result = await run_task_now(task_id)
        return result
    except Exception as exc:
        log.error("Run schedule task error: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.get("/api/schedule/tasks/{task_id}/logs")
async def get_schedule_task_logs_api(task_id: int, limit: int = 20):
    """获取定时任务执行日志。"""
    from empire.store.marketing_scheduler import get_task_logs
    try:
        logs = await get_task_logs(task_id, limit=limit)
        return {"logs": logs}
    except Exception as exc:
        log.error("Get schedule task logs error: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


# ------------------------------------------------------------------ dashboard API
@store_app.get("/api/dashboard")
async def dashboard_api():
    async with SessionLocal() as session:
        # Stats
        raw_count = await session.scalar(select(func.count()).select_from(RawSignal))
        pain_count = await session.scalar(select(func.count()).select_from(PainItem))
        cluster_count = await session.scalar(select(func.count()).select_from(DemandCluster))
        queued = await session.scalar(select(func.count()).select_from(WorkOrder).where(WorkOrder.status == BuildStatus.QUEUED))
        product_count = await session.scalar(select(func.count()).select_from(Product))
        order_count = await session.scalar(select(func.count()).select_from(Order))
        revenue = await session.scalar(select(func.coalesce(func.sum(Order.amount), 0)).where(Order.status == OrderStatus.DELIVERED))

        # Products
        prod_result = await session.execute(select(Product).order_by(Product.created_at.desc()).limit(20))
        products = prod_result.scalars().all()

    demands = await top_demands(limit=15)

    return {
        "stats": {
            "raw_signals": raw_count or 0,
            "pain_items": pain_count or 0,
            "clusters": cluster_count or 0,
            "queued_builds": queued or 0,
            "products": product_count or 0,
            "orders": order_count or 0,
            "revenue": revenue or 0,
        },
        "demands": demands,
        "products": [_product_dict(p) for p in products],
    }


# ------------------------------------------------------------------ monitoring API
@store_app.get("/api/dashboard/monitor")
async def monitor_api():
    """Real-time monitoring data — pipeline health, events, builds, alerts."""
    return monitor.get_summary()


@store_app.get("/api/dashboard/revenue")
async def revenue_api():
    """Revenue time-series data."""
    return {"series": monitor.get_summary().get("revenue_series", [])}


@store_app.get("/api/dashboard/pipeline")
async def pipeline_api():
    """Pipeline stage health — entered/completed/failed per stage."""
    return {"stages": monitor.get_summary().get("pipeline_stages", {})}


@store_app.get("/api/dashboard/builds")
async def builds_api():
    """Build statistics — success rate, avg time, heal attempts."""
    return monitor.get_summary().get("build_stats", {})


@store_app.get("/api/dashboard/events")
async def events_api():
    """Recent event stream from the bus."""
    return {"events": monitor.get_summary().get("recent_events", [])}


@store_app.get("/api/dashboard/alerts")
async def alerts_api():
    """Alert and incident log."""
    return {"alerts": monitor.get_summary().get("alerts", [])}


@store_app.get("/api/dashboard/pricing")
async def pricing_api():
    """Pricing experiment snapshots from the MAB engine."""
    # Gather live pricing stats for all known products
    async with SessionLocal() as session:
        stmt = select(Product).where(Product.is_active == True).order_by(Product.created_at.desc()).limit(20)  # noqa: E712
        result = await session.execute(stmt)
        products = result.scalars().all()

    product_pricing = []
    for p in products:
        stats = pricing_engine.get_stats(p.id)
        override_price = pricing_engine.get_override(p.id)
        if stats:
            best = max(stats, key=lambda s: s["revenue_estimate"])
            total_imp = sum(s["impressions"] for s in stats)
            total_conv = sum(s["conversions"] for s in stats)
            product_pricing.append({
                "product_id": p.id,
                "name": p.name,
                "base_price": p.price * 100,
                "arms": stats,
                "best_price": best["price"],
                "override_price": override_price,
                "total_impressions": total_imp,
                "total_conversions": total_conv,
                "conversion_rate": round(total_conv / max(total_imp, 1), 3),
            })
        else:
            # 没有MAB数据的产品也返回（用于价格覆盖功能）
            product_pricing.append({
                "product_id": p.id,
                "name": p.name,
                "base_price": p.price * 100,
                "arms": [],
                "best_price": p.price * 100,
                "override_price": override_price,
                "total_impressions": 0,
                "total_conversions": 0,
                "conversion_rate": 0,
            })

    snapshot = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "products": product_pricing,
    }
    monitor.record_pricing_snapshot(snapshot)
    return snapshot


@store_app.post("/api/dashboard/pricing/override/{product_id}")
async def set_price_override(product_id: int, request: Request):
    """设置产品的手动覆盖价格（绕过MAB动态定价）

    Body: {price: 3900}  价格单位：分
    """
    body = await request.json()
    price = body.get("price")
    if price is None:
        raise HTTPException(400, "price is required")
    try:
        price = int(price)
        if price < 1 or price > 1000000:
            raise ValueError
    except (ValueError, TypeError):
        raise HTTPException(400, "价格必须为 1-1000000 之间的整数（单位：分）")

    async with SessionLocal() as session:
        p = await session.get(Product, product_id)
        if not p:
            raise HTTPException(404, "Product not found")
        # 确保产品已初始化
        if p.id not in pricing_engine._arms:
            pricing_engine.init_product(p.id, p.price * 100)
        # 设置覆盖价格
        pricing_engine.set_override(p.id, price)
        return {
            "product_id": p.id,
            "override_price": price,
            "message": f"价格已覆盖为 ¥{price/100:.2f}",
        }


@store_app.delete("/api/dashboard/pricing/override/{product_id}")
async def clear_price_override(product_id: int):
    """清除产品的手动覆盖价格，恢复MAB动态定价"""
    async with SessionLocal() as session:
        p = await session.get(Product, product_id)
        if not p:
            raise HTTPException(404, "Product not found")
        pricing_engine.clear_override(p.id)
        return {
            "product_id": p.id,
            "override_price": None,
            "message": "已恢复动态定价",
        }


@store_app.get("/api/health")
async def health_check():
    """Health check endpoint — for load balancers / uptime monitors."""
    return {
        "status": "ok",
        "uptime_seconds": monitor.uptime_seconds,
        "last_heartbeat": monitor.last_heartbeat.isoformat(),
        "started_at": monitor.started_at.isoformat(),
    }


# ------------------------------------------------------------------ new frontend API
@store_app.get("/api/pain-items")
async def list_pain_items(
    platform: str | None = None,
    target_tool: str | None = None,
    limit: int = 50,
    offset: int = 0,
):
    """List pain items with optional filtering by platform and target tool.

    Returns paginated pain items ordered by created_at DESC together with the
    total count of matching rows (ignoring the pagination window).
    """
    async with SessionLocal() as session:
        stmt = select(PainItem)
        count_stmt = select(func.count(PainItem.id))
        if platform:
            stmt = stmt.where(PainItem.platform == platform)
            count_stmt = count_stmt.where(PainItem.platform == platform)
        if target_tool:
            stmt = stmt.where(PainItem.target_tool == target_tool)
            count_stmt = count_stmt.where(PainItem.target_tool == target_tool)

        total = await session.scalar(count_stmt)
        stmt = stmt.order_by(PainItem.created_at.desc()).limit(limit).offset(offset)
        result = await session.execute(stmt)
        items = result.scalars().all()

        return {
            "items": [
                {
                    "id": p.id,
                    "platform": p.platform,
                    "target_tool": p.target_tool,
                    "pain_summary": p.pain_summary,
                    "tool_category": p.tool_category,
                    "desired_solution_type": p.desired_solution_type,
                    "sentiment_intensity": p.sentiment_intensity,
                    "language": p.language,
                    "occurrence_count": p.occurrence_count,
                    "cluster_id": p.cluster_id,
                    "created_at": p.created_at.isoformat() if p.created_at else None,
                }
                for p in items
            ],
            "total": total or 0,
        }


@store_app.get("/api/work-orders")
async def list_work_orders(
    status: str | None = None,
    limit: int = 50,
):
    """List work orders, optionally filtered by build status.

    Ordered by created_at DESC.
    """
    async with SessionLocal() as session:
        stmt = select(WorkOrder)
        if status:
            stmt = stmt.where(WorkOrder.status == status)
        stmt = stmt.order_by(WorkOrder.created_at.desc()).limit(limit)
        result = await session.execute(stmt)
        items = result.scalars().all()

        return {
            "items": [
                {
                    "id": w.id,
                    "cluster_id": w.cluster_id,
                    "product_type": w.product_type.value,
                    "product_name": w.product_name,
                    "plan": w.plan,
                    "test_scenario": w.test_scenario,
                    "marketing_points": w.marketing_points,
                    "status": w.status.value,
                    "error_log": w.error_log,
                    "created_at": w.created_at.isoformat() if w.created_at else None,
                }
                for w in items
            ]
        }


@store_app.get("/api/orders")
async def list_orders(
    status: str | None = None,
    limit: int = 50,
):
    """List orders, optionally filtered by order status.

    Ordered by created_at DESC.
    """
    async with SessionLocal() as session:
        stmt = select(Order)
        if status:
            stmt = stmt.where(Order.status == status)
        stmt = stmt.order_by(Order.created_at.desc()).limit(limit)
        result = await session.execute(stmt)
        items = result.scalars().all()

        return {
            "items": [
                {
                    "id": o.id,
                    "product_id": o.product_id,
                    "channel": o.channel,
                    "customer_email": o.customer_email,
                    "amount": o.amount,
                    "status": o.status.value,
                    "download_link": o.download_link,
                    "created_at": o.created_at.isoformat() if o.created_at else None,
                    "delivered_at": o.delivered_at.isoformat() if o.delivered_at else None,
                }
                for o in items
            ]
        }


@store_app.get("/api/products/{product_id}/trace")
async def product_trace(product_id: int):
    """Full chain traceability for a product.

    Traces the chain: Product -> WorkOrder -> DemandCluster -> PainItems.
    If any link in the chain is missing, that section is returned as null.
    """
    async with SessionLocal() as session:
        product = await session.get(Product, product_id)
        if not product:
            raise HTTPException(404, "Product not found")

        product_info = {
            "id": product.id,
            "sku": product.sku,
            "name": product.name,
            "description": product.description,
            "product_type": product.product_type.value,
            "price": product.price,
            "work_order_id": product.work_order_id,
            "created_at": product.created_at.isoformat() if product.created_at else None,
        }

        work_order: dict | None = None
        cluster: dict | None = None
        pain_items: list = []

        if product.work_order_id:
            wo = await session.get(WorkOrder, product.work_order_id)
            if wo:
                work_order = {
                    "id": wo.id,
                    "cluster_id": wo.cluster_id,
                    "product_type": wo.product_type.value,
                    "product_name": wo.product_name,
                    "plan": wo.plan,
                    "test_scenario": wo.test_scenario,
                    "marketing_points": wo.marketing_points,
                    "status": wo.status.value,
                    "error_log": wo.error_log,
                    "created_at": wo.created_at.isoformat() if wo.created_at else None,
                }

                if wo.cluster_id:
                    dc = await session.get(DemandCluster, wo.cluster_id)
                    if dc:
                        cluster = {
                            "id": dc.id,
                            "representative_summary": dc.representative_summary,
                            "target_tool": dc.target_tool,
                            "vol_index": dc.vol_index,
                            "trend_index": dc.trend_index,
                            "pain_index": dc.pain_index,
                            "gap_index": dc.gap_index,
                            "feasibility": dc.feasibility,
                            "final_score": dc.final_score,
                            "suggested_price": dc.suggested_price,
                            "status": dc.status,
                            "created_at": dc.created_at.isoformat() if dc.created_at else None,
                        }

                        # Gather all pain items assigned to this cluster
                        pi_stmt = (
                            select(PainItem)
                            .where(PainItem.cluster_id == dc.id)
                            .order_by(PainItem.created_at.desc())
                        )
                        pi_result = await session.execute(pi_stmt)
                        pis = pi_result.scalars().all()
                        pain_items = [
                            {
                                "id": p.id,
                                "platform": p.platform,
                                "target_tool": p.target_tool,
                                "pain_summary": p.pain_summary,
                                "tool_category": p.tool_category,
                                "desired_solution_type": p.desired_solution_type,
                                "sentiment_intensity": p.sentiment_intensity,
                                "language": p.language,
                                "occurrence_count": p.occurrence_count,
                                "created_at": p.created_at.isoformat() if p.created_at else None,
                            }
                            for p in pis
                        ]

        return {
            "product": product_info,
            "work_order": work_order,
            "cluster": cluster,
            "pain_items": pain_items,
        }


@store_app.get("/api/events")
async def list_events():
    """Recent events from the monitor's summary."""
    return {"events": monitor.get_summary().get("recent_events", [])}


# Mock account farm data — realistic Chinese platform accounts.
_MOCK_ACCOUNTS = [
    {
        "id": 1, "platform": "闲鱼", "nickname": "数码小铺一号",
        "registered_at": "2026-07-15T08:30:00Z", "stage": "active",
        "ip_location": "杭州", "health_score": 92, "risk_score": 8,
        "last_activity": "2026-08-02T10:15:00Z", "listings_count": 23,
    },
    {
        "id": 2, "platform": "闲鱼", "nickname": "工具百宝箱",
        "registered_at": "2026-07-16T11:20:00Z", "stage": "active",
        "ip_location": "深圳", "health_score": 88, "risk_score": 12,
        "last_activity": "2026-08-02T09:42:00Z", "listings_count": 18,
    },
    {
        "id": 3, "platform": "淘宝", "nickname": "效率工具旗舰店",
        "registered_at": "2026-07-10T14:05:00Z", "stage": "active",
        "ip_location": "上海", "health_score": 95, "risk_score": 5,
        "last_activity": "2026-08-02T11:03:00Z", "listings_count": 41,
    },
    {
        "id": 4, "platform": "淘宝", "nickname": "极客数码专营店",
        "registered_at": "2026-07-12T09:48:00Z", "stage": "active",
        "ip_location": "北京", "health_score": 84, "risk_score": 16,
        "last_activity": "2026-08-02T08:30:00Z", "listings_count": 32,
    },
    {
        "id": 5, "platform": "闲鱼", "nickname": "副业搞钱研究所",
        "registered_at": "2026-07-18T16:12:00Z", "stage": "warming",
        "ip_location": "成都", "health_score": 76, "risk_score": 24,
        "last_activity": "2026-08-01T22:18:00Z", "listings_count": 9,
    },
    {
        "id": 6, "platform": "淘宝", "nickname": "懒人工具小铺",
        "registered_at": "2026-07-20T10:00:00Z", "stage": "active",
        "ip_location": "广州", "health_score": 90, "risk_score": 10,
        "last_activity": "2026-08-02T07:55:00Z", "listings_count": 27,
    },
    {
        "id": 7, "platform": "闲鱼", "nickname": "软件资源补给站",
        "registered_at": "2026-07-22T13:33:00Z", "stage": "cooling",
        "ip_location": "武汉", "health_score": 62, "risk_score": 38,
        "last_activity": "2026-07-30T19:40:00Z", "listings_count": 14,
    },
    {
        "id": 8, "platform": "淘宝", "nickname": "办公神器专卖店",
        "registered_at": "2026-07-25T15:21:00Z", "stage": "active",
        "ip_location": "南京", "health_score": 87, "risk_score": 13,
        "last_activity": "2026-08-02T10:48:00Z", "listings_count": 22,
    },
    {
        "id": 9, "platform": "闲鱼", "nickname": "效率提升实验室",
        "registered_at": "2026-07-28T09:10:00Z", "stage": "warming",
        "ip_location": "西安", "health_score": 71, "risk_score": 29,
        "last_activity": "2026-08-01T17:25:00Z", "listings_count": 6,
    },
    {
        "id": 10, "platform": "淘宝", "nickname": "数字工坊官方店",
        "registered_at": "2026-07-05T08:00:00Z", "stage": "active",
        "ip_location": "杭州", "health_score": 97, "risk_score": 3,
        "last_activity": "2026-08-02T11:30:00Z", "listings_count": 56,
    },
]


@store_app.get("/api/accounts")
async def list_accounts():
    """Mock account farm data for the frontend dashboard.

    Returns a static list of simulated store-front accounts across Chinese
    platforms (闲鱼 / 淘宝) with health and risk scores.
    """
    return _MOCK_ACCOUNTS


# Mock channel dashboard data — revenue/health per sales channel.
_MOCK_CHANNELS = [
    {
        "name": "xianyu", "today_revenue": 12800, "today_orders": 36,
        "today_refunds": 1, "active_accounts": 4, "health_status": "healthy",
    },
    {
        "name": "taobao", "today_revenue": 25600, "today_orders": 72,
        "today_refunds": 2, "active_accounts": 4, "health_status": "healthy",
    },
    {
        "name": "self_store", "today_revenue": 8900, "today_orders": 25,
        "today_refunds": 0, "active_accounts": 1, "health_status": "healthy",
    },
    {
        "name": "bilibili", "today_revenue": 4200, "today_orders": 12,
        "today_refunds": 0, "active_accounts": 2, "health_status": "warning",
    },
    {
        "name": "xiaohongshu", "today_revenue": 3100, "today_orders": 9,
        "today_refunds": 1, "active_accounts": 2, "health_status": "warning",
    },
]


@store_app.get("/api/channels")
async def list_channels():
    """Mock channel dashboard data for the frontend.

    Returns per-channel (xianyu, taobao, self_store, bilibili, xiaohongshu)
    revenue, orders, refunds, active accounts and health status.
    """
    return _MOCK_CHANNELS


# ==================================================================
# Channel Configuration Engine — CRUD + test + sentiment
# ==================================================================

def _channel_dict(ch: Channel) -> dict:
    """Serialize a Channel ORM object to a dict for the API."""
    return {
        "id": ch.id,
        "name": ch.name,
        "platform_type": ch.platform_type,
        "icon_url": ch.icon_url,
        "status": ch.status,
        "sales_config": ch.sales_config or {},
        "sentiment_config": ch.sentiment_config or {},
        "source_id": ch.source_id,
        "last_collected_at": ch.last_collected_at.isoformat() if ch.last_collected_at else None,
        "total_pains_collected": ch.total_pains_collected,
        "last_error": ch.last_error,
        "created_at": ch.created_at.isoformat() if ch.created_at else None,
        "updated_at": ch.updated_at.isoformat() if ch.updated_at else None,
    }


@store_app.get("/api/channels/config")
async def list_channel_configs():
    """List all configured channels from the database."""
    async with SessionLocal() as session:
        result = await session.execute(select(Channel).order_by(Channel.created_at.desc()))
        channels = result.scalars().all()
    return {"channels": [_channel_dict(ch) for ch in channels], "total": len(channels)}


@store_app.get("/api/channels/config/{channel_id}")
async def get_channel_config(channel_id: int):
    """Get a single channel configuration by ID."""
    async with SessionLocal() as session:
        ch = await session.get(Channel, channel_id)
        if not ch:
            raise HTTPException(status_code=404, detail="Channel not found")
        return _channel_dict(ch)


@store_app.post("/api/channels/config")
async def create_channel_config(request: Request):
    """Create a new channel configuration.

    Body:
        name: str — channel display name
        platform_type: str — douyin|kuaishou|xiaohongshu|instagram|twitter|reddit|youtube|facebook|forum|other
        icon_url: str (optional)
        sales_config: dict (optional) — store_url, api_key, api_secret, order_sync_method
        sentiment_config: dict — mode, urls, selectors, frequency_minutes, max_depth, keywords, proxy
    """
    body = await request.json()
    name = body.get("name", "").strip()
    platform_type = body.get("platform_type", "").strip()
    if not name or not platform_type:
        raise HTTPException(status_code=400, detail="name and platform_type are required")

    source_id = generate_source_id(platform_type, name)
    ch = Channel(
        name=name,
        platform_type=platform_type,
        icon_url=body.get("icon_url", ""),
        status="active",
        sales_config=body.get("sales_config", {}),
        sentiment_config=body.get("sentiment_config", {}),
        source_id=source_id,
    )
    async with SessionLocal() as session:
        session.add(ch)
        await session.commit()
        await session.refresh(ch)
    log.info("Created channel '%s' (%s) source_id=%s", name, platform_type, source_id)
    return _channel_dict(ch)


@store_app.put("/api/channels/config/{channel_id}")
async def update_channel_config(channel_id: int, request: Request):
    """Update an existing channel configuration."""
    body = await request.json()
    async with SessionLocal() as session:
        ch = await session.get(Channel, channel_id)
        if not ch:
            raise HTTPException(status_code=404, detail="Channel not found")
        if "name" in body:
            ch.name = body["name"]
        if "platform_type" in body:
            ch.platform_type = body["platform_type"]
        if "icon_url" in body:
            ch.icon_url = body["icon_url"]
        if "status" in body:
            ch.status = body["status"]
        if "sales_config" in body:
            ch.sales_config = body["sales_config"]
        if "sentiment_config" in body:
            ch.sentiment_config = body["sentiment_config"]
        await session.commit()
        await session.refresh(ch)
    log.info("Updated channel %d '%s'", channel_id, ch.name)
    return _channel_dict(ch)


@store_app.delete("/api/channels/config/{channel_id}")
async def delete_channel_config(channel_id: int):
    """Delete a channel configuration."""
    async with SessionLocal() as session:
        ch = await session.get(Channel, channel_id)
        if not ch:
            raise HTTPException(status_code=404, detail="Channel not found")
        name = ch.name
        await session.delete(ch)
        await session.commit()
    log.info("Deleted channel %d '%s'", channel_id, name)
    return {"success": True, "deleted": channel_id}


@store_app.post("/api/channels/test")
async def test_channel_config(request: Request):
    """Test a channel sentiment configuration without saving.

    Body:
        platform_type: str
        sentiment_config: dict
    """
    body = await request.json()
    platform_type = body.get("platform_type", "")
    sentiment_config = body.get("sentiment_config", {})
    if not platform_type:
        raise HTTPException(status_code=400, detail="platform_type is required")
    try:
        result = await test_channel(sentiment_config, platform_type)
        return result
    except Exception as exc:
        log.error("Channel test failed: %s", exc, exc_info=True)
        return {"success": False, "message": str(exc), "sample_count": 0, "samples": []}


@store_app.post("/api/channels/config/{channel_id}/test")
async def test_existing_channel(channel_id: int):
    """Test an already-saved channel's sentiment configuration."""
    async with SessionLocal() as session:
        ch = await session.get(Channel, channel_id)
        if not ch:
            raise HTTPException(status_code=404, detail="Channel not found")
        platform_type = ch.platform_type
        sentiment_config = ch.sentiment_config or {}
    try:
        result = await test_channel(sentiment_config, platform_type)
        return result
    except Exception as exc:
        log.error("Channel test failed: %s", exc, exc_info=True)
        return {"success": False, "message": str(exc), "sample_count": 0, "samples": []}


@store_app.post("/api/channels/collect")
async def trigger_channel_collection():
    """Manually trigger a collection cycle for all active channels."""
    try:
        summary = await run_channel_collection()
        return {"success": True, "summary": summary}
    except Exception as exc:
        log.error("Channel collection failed: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/analyze")
async def trigger_analysis():
    """Manually trigger analysis of pending raw signals."""
    try:
        from empire.intelligence.analyzer import process_pending
        from empire.intelligence.scorer import cluster_and_score
        created = await process_pending(max_batch=100)
        await cluster_and_score(min_cluster_size=2)
        return {"success": True, "processed": created}
    except Exception as exc:
        log.error("Analysis failed: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


# ────────────────────────────────────────────── 社交媒体采集 API

@store_app.get("/api/social/platforms")
async def list_social_platforms():
    """列出所有支持的社交媒体平台及状态。"""
    from empire.intelligence.adapters.social_playwright_adapter import PLATFORMS, _check_playwright
    from empire.intelligence.adapters.bilibili_adapter import BilibiliAdapter

    pw_available = _check_playwright()
    platforms = []

    # B站（API方式，无需登录）
    platforms.append({
        "platform": "bilibili",
        "name": "B站",
        "type": "api",
        "needs_login": False,
        "available": True,
        "description": "通过公开API搜索视频和评论，无需登录",
    })

    # Playwright 平台
    for key, config in PLATFORMS.items():
        profile_exists = Path(config.profile_dir).exists()
        platforms.append({
            "platform": key,
            "name": config.name,
            "type": "playwright",
            "needs_login": True,
            "available": pw_available,
            "logged_in": profile_exists,
            "profile_dir": config.profile_dir,
            "login_status": "unknown" if not profile_exists else "needs_check",
            "description": f"通过浏览器自动化采集{config.name}内容",
        })

    return {
        "success": True,
        "playwright_installed": pw_available,
        "platforms": platforms,
    }


@store_app.post("/api/social/search")
async def social_search(request: Request):
    """在指定社交媒体平台搜索关键词。

    Body:
        platform: str       平台名 (bilibili/xiaohongshu/douyin/weibo/zhihu/tiktok/twitter/instagram/facebook)
        keywords: list[str] 搜索关键词
        max_depth: int      最大结果数 (默认30)
    """
    body = await request.json()
    platform = body.get("platform", "")
    keywords = body.get("keywords", [])
    max_depth = body.get("max_depth", 30)

    if not platform or not keywords:
        return {"success": False, "error": "需要提供 platform 和 keywords"}

    try:
        from empire.intelligence.adapters import get_adapter

        adapter = get_adapter(platform)

        # 先检查登录状态（Playwright 平台）
        if hasattr(adapter, "test_connection"):
            conn_result = await adapter.test_connection({"platform": platform})
            if not conn_result.get("logged_in", True):
                return {
                    "success": False,
                    "error": conn_result.get("error_reason", "登录失效"),
                    "message": conn_result.get("message", "登录态已失效"),
                    "login_required": True,
                    "platform": platform,
                }

        config = {
            "platform": platform,
            "keywords": keywords,
            "max_depth": max_depth,
            "headless": True,
        }

        texts = await adapter.fetch(config, source_id=f"api_social_{platform}")
        results = [
            {
                "text": t.text[:500],
                "title": t.title,
                "author": t.author,
                "url": t.url,
                "platform": t.platform,
                "extra": t.extra,
            }
            for t in texts
        ]

        # 关闭httpx客户端
        if hasattr(adapter, "client"):
            await adapter.client.aclose()

        return {
            "success": True,
            "platform": platform,
            "keywords": keywords,
            "count": len(results),
            "results": results,
        }
    except Exception as exc:
        log.error("Social search failed: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/social/login/{platform}")
async def social_login_status(platform: str):
    """检查社交媒体平台登录状态。

    返回该平台的登录信息和profile目录状态。
    实际登录需要通过命令行运行:
        python -m empire.intelligence.adapters.social_playwright_adapter login <platform>
    """
    from empire.intelligence.adapters.social_playwright_adapter import PLATFORMS, _check_playwright

    config = PLATFORMS.get(platform)
    if not config:
        return {"success": False, "error": f"不支持的平台: {platform}"}

    pw_available = _check_playwright()
    profile_exists = Path(config.profile_dir).exists()
    profile_size = 0
    if profile_exists:
        for f in Path(config.profile_dir).rglob("*"):
            if f.is_file():
                profile_size += f.stat().st_size

    return {
        "success": True,
        "platform": platform,
        "name": config.name,
        "playwright_installed": pw_available,
        "logged_in": profile_exists and profile_size > 100000,  # >100KB说明有登录态
        "profile_dir": config.profile_dir,
        "profile_size_mb": round(profile_size / 1024 / 1024, 2),
        "login_command": f"python -m empire.intelligence.adapters.social_playwright_adapter login {platform}",
        "login_url": config.login_url,
    }


@store_app.post("/api/social/ingest")
async def social_ingest(request: Request):
    """接收外部采集的社交媒体内容并注入智能流水线。

    使用 raw sqlite3 连接绕过 SQLAlchemy 连接池，避免数据库锁定。
    """
    from empire.common.simhash import simhash
    import sqlite3 as _sqlite3
    from config.settings import settings as _settings
    from pathlib import Path as _Path

    body = await request.json()
    platform = body.get("platform", "other")
    items = body.get("items", [])

    if not items:
        return {"success": False, "error": "没有提供采集内容"}

    # 从 database_url 提取文件路径
    db_url = _settings.database_url
    if ":///" in db_url:
        db_path = db_url.split(":///")[1]
    else:
        db_path = db_url.replace("sqlite://", "")

    # 平台名映射
    platform_str_map = {
        "weibo": "OTHER", "xiaohongshu": "OTHER", "douyin": "OTHER",
        "zhihu": "ZHIHU", "tiktok": "OTHER", "twitter": "OTHER",
        "instagram": "OTHER", "facebook": "OTHER", "bilibili": "BILIBILI",
        "reddit": "REDDIT", "hackernews": "HACKERNEWS", "other": "OTHER",
    }
    sig_platform_str = platform_str_map.get(platform, "OTHER")

    new_count = 0
    dup_count = 0
    errors = []
    published_events = []

    # 使用 raw sqlite3 连接，短超时，自动提交
    conn = _sqlite3.connect(db_path, timeout=15, isolation_level=None)
    conn.execute("PRAGMA busy_timeout=15000")
    conn.execute("PRAGMA journal_mode=WAL")

    try:
        for item in items:
            text = (item.get("text") or "").strip()
            if len(text) < 15:
                errors.append("text too short")
                continue

            title = item.get("title", "")
            author = item.get("author", "")
            url = item.get("url", "")
            source_id = item.get("source_id", f"ingest_{platform}")

            ext_id = url or f"ingest_{platform}_{simhash(text)[:16]}"

            # 检查重复
            c = conn.cursor()
            c.execute(
                "SELECT id FROM raw_signals WHERE external_id = ? AND platform = ?",
                (ext_id, sig_platform_str),
            )
            if c.fetchone():
                dup_count += 1
                continue

            sh = simhash(f"{title} {text}")
            import json as _json
            from datetime import datetime as _dt, timezone as _tz
            meta = _json.dumps({
                "source_id": source_id,
                "channel_name": f"{platform}_ingest",
                "channel_platform": platform,
                "ingested": True,
            }, ensure_ascii=False)
            now = _dt.now(_tz.utc).isoformat()

            c.execute(
                """INSERT INTO raw_signals (platform, external_id, url, author, raw_text, title, meta, simhash, processed, collected_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)""",
                (sig_platform_str, ext_id, url, author, text, title, meta, sh, now),
            )
            new_count += 1

            published_events.append({
                "platform": platform,
                "external_id": ext_id,
                "url": url,
                "title": title,
                "text": text[:500],
                "simhash": sh,
                "source_id": source_id,
                "channel_name": f"{platform}_ingest",
            })

        conn.commit()
    except Exception as exc:
        log.error("Social ingest DB error: %s", exc)
        return {"success": False, "error": str(exc), "new_signals": new_count, "duplicates": dup_count}
    finally:
        conn.close()

    # 在数据库事务外发布事件（不占用数据库连接）
    for evt_data in published_events:
        try:
            await events.publish(events.TOPIC_RAW_PAIN, evt_data)
        except Exception:
            pass

    log.info("Social ingest: platform=%s, new=%d, dup=%d, errors=%d", platform, new_count, dup_count, len(errors))

    return {
        "success": True,
        "platform": platform,
        "total_items": len(items),
        "new_signals": new_count,
        "duplicates": dup_count,
        "errors": errors[:5] if errors else [],
    }


@store_app.post("/api/social/test/{platform}")
async def social_test_connection(platform: str):
    """测试社交媒体平台连接。"""
    from empire.intelligence.adapters import get_adapter

    try:
        adapter = get_adapter(platform)
        result = await adapter.test_connection({"platform": platform, "keywords": ["测试"]})
        if hasattr(adapter, "client"):
            await adapter.client.aclose()
        return {"success": True, "result": result}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@store_app.get("/api/channels/{channel_id}/sentiment")
async def channel_sentiment_data(channel_id: int):
    """Get pain-point / sentiment data collected from a specific channel.

    Returns recent pain signals sourced from this channel, plus summary stats.
    """
    async with SessionLocal() as session:
        ch = await session.get(Channel, channel_id)
        if not ch:
            raise HTTPException(status_code=404, detail="Channel not found")
        source_id = ch.source_id

        # Query raw signals — filter by source_id in meta (SQLite-compatible)
        # Use a broad query then filter in Python for JSON meta compatibility
        stmt = (
            select(RawSignal)
            .order_by(RawSignal.collected_at.desc())
            .limit(500)
        )
        result = await session.execute(stmt)
        all_signals = result.scalars().all()
        # Filter signals whose meta contains this channel's source_id
        signals = [
            s for s in all_signals
            if (s.meta or {}).get("source_id") == source_id
        ][:50]

        # Get pain items associated with these signals
        signal_ids = [s.id for s in signals]
        pain_items = []
        if signal_ids:
            pain_stmt = (
                select(PainItem)
                .where(PainItem.signal_id.in_(signal_ids))
                .order_by(PainItem.sentiment_intensity.desc())
                .limit(20)
            )
            pain_result = await session.execute(pain_stmt)
            pain_items = pain_result.scalars().all()

    # Build summary
    total_pains = len(signals)
    # Extract top phrases from pain summaries
    phrase_counts: dict[str, int] = {}
    for p in pain_items:
        summary = p.pain_summary or ""
        # Use the pain summary itself as a phrase (truncated)
        phrase = summary[:50] if len(summary) > 50 else summary
        if phrase:
            phrase_counts[phrase] = phrase_counts.get(phrase, 0) + 1
    top_3 = sorted(phrase_counts.items(), key=lambda x: x[1], reverse=True)[:3]

    # Build 7-day trend (mock if no data)
    trend = [total_pains // 7 + i for i in range(7)] if total_pains > 0 else [0] * 7

    return {
        "channel_id": channel_id,
        "channel_name": ch.name,
        "source_id": source_id,
        "total_pains_today": total_pains,
        "trend_7d": trend,
        "top_phrases": [{"phrase": p, "count": c} for p, c in top_3],
        "recent_signals": [
            {
                "id": s.id,
                "title": s.title,
                "text": s.raw_text[:200] if s.raw_text else "",
                "url": s.url,
                "created_at": s.collected_at.isoformat() if s.collected_at else None,
            }
            for s in signals[:10]
        ],
    }


# ------------------------------------------------------------------ auto-listing handler
async def on_asset_ready(payload: dict) -> None:
    """When a product asset is ready, auto-list it on the self-store (already done by builder).
    In production, this would also trigger RPA to list on Xianyu/Taobao.
    """
    log.info("Auto-listing product: %s (SKU %s)", payload.get("name"), payload.get("sku"))
    # The product is already in the DB and visible on the storefront.
    # For RPA listing on external platforms, add that logic here.


def _product_dict(p: Product) -> dict:
    import json as _json
    return {
        "id": p.id,
        "sku": p.sku,
        "name": p.name,
        "description": p.description,
        "product_type": p.product_type.value,
        "price": p.price * 100,  # DB stores yuan, API returns fen
        "sha256": p.sha256,
        "created_at": p.created_at.isoformat() if p.created_at else None,
        # V5.0 enrichment fields
        "pain_points_solved": _safe_json(p.pain_points_solved) if p.pain_points_solved else "",
        "usage_guide": p.usage_guide or "",
        "table_of_contents": _safe_json(p.table_of_contents) if p.table_of_contents else [],
        "marketing_copy": p.marketing_copy or "",
        "marketing_copy_platforms": _safe_json(p.marketing_copy_platforms) if p.marketing_copy_platforms else {},
        "cover_image_url": p.cover_image_url or "",
        "seo_keywords": p.seo_keywords or "",
        "tags": p.tags or "",
        "delivery_info": _safe_json(p.delivery_info) if p.delivery_info else {},
        "enriched": p.enriched,
        "enriched_at": p.enriched_at.isoformat() if p.enriched_at else None,
    }


def _safe_json(s: str):
    """Safely parse a JSON string, return original on failure."""
    if not s:
        return None
    try:
        import json as _json
        return _json.loads(s)
    except Exception:
        return s


# ================================================================== V4.0 全品类热点-套利系统 API
# 以下端点为 V4.0 全新功能，涵盖品类管理、监控源管理、热点事件、
# 套利策略、交易动作及总览仪表盘。相关引擎模块尚在开发中，
# 端点通过 try/except 优雅降级，返回明确错误而非崩溃。


# ------------------------------------------------------------------ V4.0 序列化辅助
def _v4_monitor_source_dict(ms: MonitorSource) -> dict:
    """序列化 MonitorSource 为 API dict。"""
    return {
        "id": ms.id,
        "name": ms.name,
        "platform": ms.platform,
        "monitor_type": ms.monitor_type,
        "keyword_config": ms.keyword_config,
        "category_filter": ms.category_filter,
        "advanced_config": ms.advanced_config,
        "status": ms.status,
        "source_id": ms.source_id,
        "last_collected_at": ms.last_collected_at.isoformat() if ms.last_collected_at else None,
        "total_items_collected": ms.total_items_collected,
        "last_error": ms.last_error,
        "created_at": ms.created_at.isoformat() if ms.created_at else None,
        "updated_at": ms.updated_at.isoformat() if ms.updated_at else None,
    }


def _v4_hot_event_dict(he: HotEvent) -> dict:
    """序列化 HotEvent 为 API dict。"""
    return {
        "id": he.id,
        "event_id": he.event_id,
        "title": he.title,
        "summary": he.summary,
        "trigger_type": he.trigger_type,
        "trigger_details": he.trigger_details,
        "category_id": he.category_id,
        "category_name": he.category_name,
        "ai_analysis": he.ai_analysis,
        "status": he.status,
        "hotness_score": he.hotness_score,
        "related_urls": he.related_urls,
        "detected_at": he.detected_at.isoformat() if he.detected_at else None,
        "analyzed_at": he.analyzed_at.isoformat() if he.analyzed_at else None,
    }


def _v4_strategy_dict(s: ArbitrageStrategy) -> dict:
    """序列化 ArbitrageStrategy 为 API dict。"""
    return {
        "id": s.id,
        "hot_event_id": s.hot_event_id,
        "event_title": s.event_title,
        "strategy_mode": s.strategy_mode,
        "strategy_mode_name": s.strategy_mode_name,
        "category_name": s.category_name,
        "profit_estimation": s.profit_estimation,
        "risk_assessment": s.risk_assessment,
        "overall_score": s.overall_score,
        "estimated_profit_rate": s.estimated_profit_rate,
        "action_plan": s.action_plan,
        "status": s.status,
        "risk_warning": s.risk_warning,
        "created_at": s.created_at.isoformat() if s.created_at else None,
    }


def _v4_action_dict(a: TradingAction) -> dict:
    """序列化 TradingAction 为 API dict。"""
    return {
        "id": a.id,
        "strategy_id": a.strategy_id,
        "hot_event_id": a.hot_event_id,
        "action_type": a.action_type,
        "action_name": a.action_name,
        "target_platform": a.target_platform,
        "params": a.params,
        "result": a.result,
        "status": a.status,
        "error_message": a.error_message,
        "priority": a.priority,
        "created_at": a.created_at.isoformat() if a.created_at else None,
        "completed_at": a.completed_at.isoformat() if a.completed_at else None,
    }


def _v4_category_dict(c: Category) -> dict:
    """序列化 Category 为 API dict。"""
    return {
        "id": c.id,
        "parent_id": c.parent_id,
        "code": c.code,
        "name": c.name,
        "level": c.level,
        "meta": c.meta,
        "is_active": c.is_active,
        "item_count": c.item_count,
        "children": [],
    }


# ------------------------------------------------------------------ 品类管理 API
@store_app.get("/api/v4/categories")
async def v4_get_category_tree():
    """获取品类树（完整层级结构）。"""
    # 尝试使用品类图谱模块
    try:
        from empire.arbitrage.category_graph import get_category_tree
        tree = await get_category_tree()
        if tree is not None:
            return {"categories": tree, "total": len(tree)}
    except ImportError:
        pass  # 降级到数据库直接查询
    except Exception as exc:
        log.warning("get_category_tree 调用失败，降级到DB查询: %s", exc)

    # 降级：从数据库构建树
    async with SessionLocal() as session:
        result = await session.execute(
            select(Category).where(Category.is_active == True).order_by(Category.level, Category.id)
        )
        cats = result.scalars().all()

    cat_map = {c.id: _v4_category_dict(c) for c in cats}
    roots = []
    for c in cats:
        node = cat_map[c.id]
        if c.parent_id and c.parent_id in cat_map:
            cat_map[c.parent_id]["children"].append(node)
        else:
            roots.append(node)
    return {"categories": roots, "total": len(roots)}


@store_app.get("/api/v4/categories/search")
async def v4_search_categories(keyword: str = ""):
    """关键词搜索品类。"""
    if not keyword.strip():
        raise HTTPException(status_code=400, detail="keyword 参数不能为空")

    # 尝试使用品类图谱模块
    try:
        from empire.arbitrage.category_graph import find_category_by_keyword
        matched = await find_category_by_keyword(keyword)
        if matched is not None:
            return {"keyword": keyword, "categories": matched, "total": len(matched)}
    except ImportError:
        pass
    except Exception as exc:
        log.warning("find_category_by_keyword 调用失败，降级到DB查询: %s", exc)

    # 降级：数据库模糊搜索
    async with SessionLocal() as session:
        pattern = f"%{keyword}%"
        result = await session.execute(
            select(Category).where(
                (Category.name.ilike(pattern)) | (Category.code.ilike(pattern))
            ).order_by(Category.level)
        )
        cats = result.scalars().all()
    return {"keyword": keyword, "categories": [_v4_category_dict(c) for c in cats], "total": len(cats)}


@store_app.post("/api/v4/categories/seed")
async def v4_seed_categories():
    """初始化种子品类数据。"""
    try:
        from empire.arbitrage.category_graph import seed_categories
    except ImportError as exc:
        raise HTTPException(status_code=503, detail=f"品类图谱模块未就绪: {exc}")
    try:
        result = await seed_categories()
        return {"success": True, "result": result}
    except Exception as exc:
        log.error("种子品类初始化失败: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"初始化失败: {exc}")


@store_app.post("/api/v4/categories")
async def v4_create_category(request: Request):
    """创建品类。

    Body:
        parent_id: int (optional)
        code: str — 唯一编码，如 "virtual.software"
        name: str
        level: int (optional, default=1)
        meta: dict (optional)
        is_active: bool (optional, default=True)
    """
    body = await request.json()
    code = body.get("code", "").strip()
    name = body.get("name", "").strip()
    if not code or not name:
        raise HTTPException(status_code=400, detail="code 和 name 为必填项")

    async with SessionLocal() as session:
        existing = await session.execute(select(Category).where(Category.code == code))
        if existing.scalars().first():
            raise HTTPException(status_code=409, detail=f"品类编码 '{code}' 已存在")

        cat = Category(
            parent_id=body.get("parent_id"),
            code=code,
            name=name,
            level=body.get("level", 1),
            meta=body.get("meta", {}),
            is_active=body.get("is_active", True),
        )
        session.add(cat)
        await session.commit()
        await session.refresh(cat)
    log.info("创建品类 '%s' (code=%s)", name, code)
    return _v4_category_dict(cat)


@store_app.put("/api/v4/categories/{category_id}")
async def v4_update_category(category_id: int, request: Request):
    """更新品类。"""
    body = await request.json()
    async with SessionLocal() as session:
        cat = await session.get(Category, category_id)
        if not cat:
            raise HTTPException(status_code=404, detail="品类不存在")
        if "name" in body:
            cat.name = body["name"]
        if "level" in body:
            cat.level = body["level"]
        if "parent_id" in body:
            cat.parent_id = body["parent_id"]
        if "meta" in body:
            cat.meta = body["meta"]
        if "is_active" in body:
            cat.is_active = body["is_active"]
        if "item_count" in body:
            cat.item_count = body["item_count"]
        await session.commit()
        await session.refresh(cat)
    return _v4_category_dict(cat)


@store_app.delete("/api/v4/categories/{category_id}")
async def v4_delete_category(category_id: int):
    """删除品类（若有子品类则拒绝删除）。"""
    async with SessionLocal() as session:
        cat = await session.get(Category, category_id)
        if not cat:
            raise HTTPException(status_code=404, detail="品类不存在")
        children = await session.execute(select(Category).where(Category.parent_id == category_id))
        if children.scalars().first():
            raise HTTPException(status_code=409, detail="该品类下存在子品类，无法删除")
        name = cat.name
        await session.delete(cat)
        await session.commit()
    log.info("删除品类 %d '%s'", category_id, name)
    return {"success": True, "deleted": category_id}


# ------------------------------------------------------------------ 监控源管理 API
@store_app.get("/api/v4/monitor-sources")
async def v4_list_monitor_sources(status: str | None = None):
    """列出所有监控源。"""
    async with SessionLocal() as session:
        stmt = select(MonitorSource).order_by(MonitorSource.created_at.desc())
        if status:
            stmt = stmt.where(MonitorSource.status == status)
        result = await session.execute(stmt)
        sources = result.scalars().all()
    return {"sources": [_v4_monitor_source_dict(ms) for ms in sources], "total": len(sources)}


@store_app.post("/api/v4/monitor-sources")
async def v4_create_monitor_source(request: Request):
    """创建监控源。

    Body:
        name: str
        platform: str — douyin|xiaohongshu|xianyu|taobao|weibo|reddit|twitter|youtube|google_trends|rss|custom
        monitor_type: str (optional, default="keyword")
        keyword_config: dict — 关键词组配置
        category_filter: dict — 品类筛选
        advanced_config: dict — 高级配置
        status: str (optional, default="active")
        source_id: str (optional, 自动生成)
    """
    body = await request.json()
    name = body.get("name", "").strip()
    platform = body.get("platform", "").strip()
    if not name or not platform:
        raise HTTPException(status_code=400, detail="name 和 platform 为必填项")

    ms = MonitorSource(
        name=name,
        platform=platform,
        monitor_type=body.get("monitor_type", "keyword"),
        keyword_config=body.get("keyword_config", {}),
        category_filter=body.get("category_filter", {}),
        advanced_config=body.get("advanced_config", {}),
        status=body.get("status", "active"),
        source_id=body.get("source_id", "") or generate_source_id(platform, name),
    )
    async with SessionLocal() as session:
        session.add(ms)
        await session.commit()
        await session.refresh(ms)
    log.info("创建监控源 '%s' (%s)", name, platform)
    return _v4_monitor_source_dict(ms)


@store_app.put("/api/v4/monitor-sources/{source_id}")
async def v4_update_monitor_source(source_id: int, request: Request):
    """更新监控源。"""
    body = await request.json()
    async with SessionLocal() as session:
        ms = await session.get(MonitorSource, source_id)
        if not ms:
            raise HTTPException(status_code=404, detail="监控源不存在")
        for field in ("name", "platform", "monitor_type", "status", "source_id"):
            if field in body:
                setattr(ms, field, body[field])
        for field in ("keyword_config", "category_filter", "advanced_config"):
            if field in body:
                setattr(ms, field, body[field])
        await session.commit()
        await session.refresh(ms)
    return _v4_monitor_source_dict(ms)


@store_app.delete("/api/v4/monitor-sources/{source_id}")
async def v4_delete_monitor_source(source_id: int):
    """删除监控源。"""
    async with SessionLocal() as session:
        ms = await session.get(MonitorSource, source_id)
        if not ms:
            raise HTTPException(status_code=404, detail="监控源不存在")
        name = ms.name
        await session.delete(ms)
        await session.commit()
    log.info("删除监控源 %d '%s'", source_id, name)
    return {"success": True, "deleted": source_id}


@store_app.post("/api/v4/monitor-sources/{source_id}/test")
async def v4_test_monitor_source(source_id: int):
    """测试监控源配置（验证关键词/采集可达性）。"""
    async with SessionLocal() as session:
        ms = await session.get(MonitorSource, source_id)
        if not ms:
            raise HTTPException(status_code=404, detail="监控源不存在")
        snapshot = {
            "platform": ms.platform,
            "monitor_type": ms.monitor_type,
            "keyword_config": ms.keyword_config or {},
            "advanced_config": ms.advanced_config or {},
        }
    try:
        sentiment_config = {
            "mode": snapshot["monitor_type"],
            "keywords": (snapshot["keyword_config"] or {}).get("keyword_groups", []),
            **(snapshot["advanced_config"] or {}),
        }
        result = await test_channel(sentiment_config, snapshot["platform"])
        return {"source_id": source_id, "test_result": result}
    except Exception as exc:
        log.error("监控源测试失败: %s", exc, exc_info=True)
        return {"source_id": source_id, "success": False, "error": str(exc)}


# ------------------------------------------------------------------ 热点事件 API
@store_app.get("/api/v4/hotspots")
async def v4_list_hotspots(
    status: str | None = None,
    hours: int | None = None,
    limit: int = 50,
):
    """列出热点事件，支持 status 和 hours（近N小时）过滤。"""
    async with SessionLocal() as session:
        stmt = select(HotEvent).order_by(HotEvent.detected_at.desc()).limit(limit)
        if status:
            stmt = stmt.where(HotEvent.status == status)
        if hours and hours > 0:
            cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
            stmt = stmt.where(HotEvent.detected_at >= cutoff)
        result = await session.execute(stmt)
        events = result.scalars().all()
    return {"hotspots": [_v4_hot_event_dict(he) for he in events], "total": len(events)}


@store_app.get("/api/v4/hotspots/trending")
async def v4_trending_keywords(hours: int = 24, limit: int = 20):
    """获取热门关键词。"""
    try:
        from empire.arbitrage.hotspot_engine import get_trending_keywords
    except ImportError as exc:
        return {"success": False, "error": f"热点引擎未就绪: {exc}", "keywords": []}
    try:
        keywords = await get_trending_keywords(hours=hours, limit=limit)
        return {"hours": hours, "keywords": keywords, "total": len(keywords)}
    except Exception as exc:
        log.error("获取热门关键词失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc), "keywords": []}


@store_app.post("/api/v4/hotspots/detect")
async def v4_detect_hotspots(request: Request):
    """手动触发热点检测。"""
    try:
        body = await request.json()
    except Exception:
        body = {}

    try:
        from empire.arbitrage.hotspot_engine import detect_hotspots
    except ImportError as exc:
        return {"success": False, "error": f"热点检测引擎未就绪: {exc}", "detected": 0}
    try:
        result = await detect_hotspots()
        count = len(result) if isinstance(result, list) else 0
        return {"success": True, "result": result, "total_hotspots": count}
    except Exception as exc:
        log.error("热点检测失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.get("/api/v4/hotspots/{hotspot_id}")
async def v4_get_hotspot(hotspot_id: int):
    """热点事件详情（含关联策略列表）。"""
    async with SessionLocal() as session:
        he = await session.get(HotEvent, hotspot_id)
        if not he:
            raise HTTPException(status_code=404, detail="热点事件不存在")
        strategies = await session.execute(
            select(ArbitrageStrategy).where(ArbitrageStrategy.hot_event_id == hotspot_id)
        )
        strategy_list = strategies.scalars().all()
    return {
        **_v4_hot_event_dict(he),
        "strategies": [_v4_strategy_dict(s) for s in strategy_list],
    }


@store_app.post("/api/v4/hotspots/{hotspot_id}/analyze")
async def v4_analyze_hotspot(hotspot_id: int):
    """分析热点事件（AI深度分析）。"""
    async with SessionLocal() as session:
        he = await session.get(HotEvent, hotspot_id)
        if not he:
            raise HTTPException(status_code=404, detail="热点事件不存在")
        event_snapshot = _v4_hot_event_dict(he)

    try:
        from empire.arbitrage.hotspot_engine import analyze_hot_event
    except ImportError as exc:
        return {"success": False, "error": f"热点分析引擎未就绪: {exc}"}
    try:
        result = await analyze_hot_event(he.event_id)
        return {"success": True, "hotspot": event_snapshot, "analysis": result}
    except Exception as exc:
        log.error("热点分析失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc), "hotspot": event_snapshot}


# ------------------------------------------------------------------ 套利策略 API
@store_app.get("/api/v4/strategies")
async def v4_list_strategies(
    status: str | None = None,
    hot_event_id: int | None = None,
    limit: int = 50,
):
    """列出套利策略。"""
    async with SessionLocal() as session:
        stmt = select(ArbitrageStrategy).order_by(ArbitrageStrategy.created_at.desc()).limit(limit)
        if status:
            stmt = stmt.where(ArbitrageStrategy.status == status)
        if hot_event_id:
            stmt = stmt.where(ArbitrageStrategy.hot_event_id == hot_event_id)
        result = await session.execute(stmt)
        strategies = result.scalars().all()
    return {"strategies": [_v4_strategy_dict(s) for s in strategies], "total": len(strategies)}


@store_app.post("/api/v4/strategies/match")
async def v4_match_strategy(request: Request):
    """为热点事件生成套利策略。

    Body:
        hot_event_id: int — 必填
        其他参数将透传给 match_strategy
    """
    body = await request.json()
    hot_event_id = body.get("hot_event_id")
    if not hot_event_id:
        raise HTTPException(status_code=400, detail="hot_event_id 为必填项")

    async with SessionLocal() as session:
        he = await session.get(HotEvent, hot_event_id)
        if not he:
            raise HTTPException(status_code=404, detail="热点事件不存在")

    try:
        from empire.arbitrage.strategy_matcher import match_strategy
    except ImportError as exc:
        return {"success": False, "error": f"策略匹配引擎未就绪: {exc}"}
    try:
        result = await match_strategy(hot_event_id)
        return {"success": True, "hot_event_id": hot_event_id, "strategy": result}
    except Exception as exc:
        log.error("策略匹配失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc), "hot_event_id": hot_event_id}


@store_app.get("/api/v4/strategies/{strategy_id}")
async def v4_get_strategy(strategy_id: int):
    """策略详情（含关联执行动作列表）。"""
    async with SessionLocal() as session:
        s = await session.get(ArbitrageStrategy, strategy_id)
        if not s:
            raise HTTPException(status_code=404, detail="策略不存在")
        actions = await session.execute(
            select(TradingAction).where(TradingAction.strategy_id == strategy_id)
        )
        action_list = actions.scalars().all()
    return {**_v4_strategy_dict(s), "actions": [_v4_action_dict(a) for a in action_list]}


@store_app.post("/api/v4/strategies/{strategy_id}/approve")
async def v4_approve_strategy(strategy_id: int, request: Request):
    """审批策略。

    Body:
        approved_by: str (optional, default="admin")
    """
    try:
        body = await request.json()
    except Exception:
        body = {}
    approved_by = body.get("approved_by", "admin")

    async with SessionLocal() as session:
        s = await session.get(ArbitrageStrategy, strategy_id)
        if not s:
            raise HTTPException(status_code=404, detail="策略不存在")
        if s.status != "pending":
            raise HTTPException(status_code=409, detail=f"策略当前状态为 '{s.status}'，无法审批")
        s.status = "approved"
        s.approved_by = approved_by
        s.approved_at = datetime.now(timezone.utc)
        await session.commit()
        await session.refresh(s)
    log.info("策略 %d 已审批通过 (by %s)", strategy_id, approved_by)
    return _v4_strategy_dict(s)


@store_app.post("/api/v4/strategies/{strategy_id}/reject")
async def v4_reject_strategy(strategy_id: int, request: Request):
    """拒绝策略。

    Body:
        reason: str (optional)
    """
    try:
        body = await request.json()
    except Exception:
        body = {}
    reason = body.get("reason", "")

    async with SessionLocal() as session:
        s = await session.get(ArbitrageStrategy, strategy_id)
        if not s:
            raise HTTPException(status_code=404, detail="策略不存在")
        if s.status != "pending":
            raise HTTPException(status_code=409, detail=f"策略当前状态为 '{s.status}'，无法拒绝")
        s.status = "rejected"
        if reason:
            existing_warning = s.risk_warning or ""
            s.risk_warning = f"{existing_warning}\n[拒绝原因] {reason}".strip()
        await session.commit()
        await session.refresh(s)
    log.info("策略 %d 已被拒绝 (reason: %s)", strategy_id, reason)
    return _v4_strategy_dict(s)


# ------------------------------------------------------------------ 交易动作 API
@store_app.get("/api/v4/actions/stats")
async def v4_action_stats():
    """动作统计。"""
    try:
        from empire.arbitrage.action_executor import get_action_stats
        stats = await get_action_stats()
        return {"success": True, "stats": stats}
    except ImportError as exc:
        log.info("action_executor 未就绪，降级到DB统计: %s", exc)
    except Exception as exc:
        log.warning("action_executor.get_action_stats 调用失败，降级到DB统计: %s", exc)

    # 降级：数据库直接统计
    async with SessionLocal() as session:
        total = (await session.execute(select(func.count(TradingAction.id)))).scalar() or 0
        status_rows = (await session.execute(
            select(TradingAction.status, func.count(TradingAction.id)).group_by(TradingAction.status)
        )).all()
        type_rows = (await session.execute(
            select(TradingAction.action_type, func.count(TradingAction.id)).group_by(TradingAction.action_type)
        )).all()

    return {
        "total": total,
        "by_status": {row[0]: row[1] for row in status_rows},
        "by_type": {row[0]: row[1] for row in type_rows},
    }


@store_app.get("/api/v4/actions")
async def v4_list_actions(
    status: str | None = None,
    strategy_id: int | None = None,
    hot_event_id: int | None = None,
    limit: int = 100,
):
    """列出交易动作。"""
    async with SessionLocal() as session:
        stmt = select(TradingAction).order_by(TradingAction.created_at.desc()).limit(limit)
        if status:
            stmt = stmt.where(TradingAction.status == status)
        if strategy_id:
            stmt = stmt.where(TradingAction.strategy_id == strategy_id)
        if hot_event_id:
            stmt = stmt.where(TradingAction.hot_event_id == hot_event_id)
        result = await session.execute(stmt)
        actions = result.scalars().all()
    return {"actions": [_v4_action_dict(a) for a in actions], "total": len(actions)}


@store_app.post("/api/v4/actions/execute-batch")
async def v4_execute_batch_actions(request: Request):
    """批量执行待处理动作。

    Body:
        limit: int (optional, default=20)
    """
    try:
        body = await request.json()
    except Exception:
        body = {}
    limit = body.get("limit", 20)

    try:
        from empire.arbitrage.action_executor import execute_pending_actions
    except ImportError as exc:
        return {"success": False, "error": f"动作执行引擎未就绪: {exc}", "executed": 0}
    try:
        result = await execute_pending_actions(max_batch=limit)
        return {"success": True, "result": result}
    except Exception as exc:
        log.error("批量执行失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/v4/actions/from-strategy/{strategy_id}")
async def v4_actions_from_strategy(strategy_id: int):
    """从已审批策略生成交易动作。"""
    async with SessionLocal() as session:
        s = await session.get(ArbitrageStrategy, strategy_id)
        if not s:
            raise HTTPException(status_code=404, detail="策略不存在")
        if s.status not in ("approved", "executing"):
            raise HTTPException(
                status_code=409,
                detail=f"策略状态为 '{s.status}'，需先审批通过后才能生成动作",
            )

    try:
        from empire.arbitrage.action_executor import create_actions_from_strategy
    except ImportError as exc:
        return {"success": False, "error": f"动作执行引擎未就绪: {exc}"}
    try:
        result = await create_actions_from_strategy(strategy_id)
        return {"success": True, "strategy_id": strategy_id, "result": result}
    except Exception as exc:
        log.error("从策略生成动作失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc), "strategy_id": strategy_id}


@store_app.post("/api/v4/actions/{action_id}/execute")
async def v4_execute_action(action_id: int):
    """执行单个交易动作。"""
    # Use synchronous SQLite to avoid async session lock contention
    import asyncio as _aio
    import sqlite3 as _sqlite3
    import json as _json
    import time as _time
    from config.settings import settings as _settings

    def _sync_check_action(aid: int):
        db_path = _settings.database_url.replace("sqlite+aiosqlite:///", "").replace("sqlite:///", "")
        for attempt in range(5):
            try:
                conn = _sqlite3.connect(db_path, timeout=5)
                conn.execute("PRAGMA busy_timeout=5000")
                conn.row_factory = _sqlite3.Row
                cursor = conn.cursor()
                cursor.execute("SELECT * FROM trading_actions WHERE id=?", (aid,))
                row = cursor.fetchone()
                conn.close()
                return dict(row) if row else None
            except _sqlite3.OperationalError as e:
                if "locked" in str(e).lower() and attempt < 4:
                    _time.sleep(1)
                    continue
                raise

    row = await _aio.to_thread(_sync_check_action, action_id)
    if not row:
        raise HTTPException(status_code=404, detail="动作不存在")
    if row["status"] in (ActionStatus.SUCCESS.value, ActionStatus.RUNNING.value):
        raise HTTPException(status_code=409, detail=f"动作当前状态为 '{row['status']}'，无法重复执行")

    try:
        from empire.arbitrage.action_executor import execute_action
    except ImportError as exc:
        return {"success": False, "error": f"动作执行引擎未就绪: {exc}"}
    try:
        result = await execute_action(action_id)
        return {"success": True, "action_id": action_id, "result": result}
    except Exception as exc:
        log.error("动作执行失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc), "action_id": action_id}


@store_app.post("/api/v4/actions/execute")
async def v4_execute_action_direct(request: Request):
    """直接执行动作（无需先创建DB记录）— 统一动作执行入口。

    Body:
        action_type: str (required) — 动作类型，如 monitor_price
        params: dict (optional) — 动作参数
        strategy_id: int (optional) — 关联策略ID
        hot_event_id: int (optional) — 关联热点事件ID
        persist: bool (optional, default=True) — 是否持久化到数据库
    """
    try:
        body = await request.json()
    except Exception:
        body = {}

    action_type = body.get("action_type", "")
    if not action_type:
        return {"success": False, "error": "缺少 action_type 参数"}

    params = body.get("params", {})
    strategy_id = body.get("strategy_id")
    hot_event_id = body.get("hot_event_id")
    persist = body.get("persist", True)

    try:
        from empire.arbitrage.action_executor import (
            ACTION_DEFINITIONS,
            _dispatch_action,
        )
    except ImportError as exc:
        return {"success": False, "error": f"动作执行引擎未就绪: {exc}"}

    # 验证动作类型
    if action_type not in ACTION_DEFINITIONS:
        return {
            "success": False,
            "error": f"未知动作类型: {action_type}",
            "available_types": list(ACTION_DEFINITIONS.keys()),
        }

    action_def = ACTION_DEFINITIONS[action_type]
    action_name = action_def.get("name_cn", action_type)

    # 合并默认参数
    merged_params = dict(action_def.get("default_params", {}))
    merged_params.update(params)

    try:
        result = await _dispatch_action(action_type, merged_params)
    except Exception as exc:
        log.error("直接执行动作 [%s] 失败: %s", action_type, exc, exc_info=True)
        return {
            "success": False,
            "error": str(exc),
            "action_type": action_type,
        }

    # 可选持久化
    action_id = None
    if persist:
        try:
            from empire.arbitrage.action_executor import ActionStatus
            action = TradingAction(
                strategy_id=strategy_id,
                hot_event_id=hot_event_id,
                action_type=action_type,
                action_name=action_name,
                target_platform=merged_params.get("platform", ""),
                params=merged_params,
                result=result,
                status=ActionStatus.SUCCESS.value,
                priority=body.get("priority", 5),
                scheduled_at=datetime.now(timezone.utc),
                started_at=datetime.now(timezone.utc),
                completed_at=datetime.now(timezone.utc),
            )
            async with SessionLocal() as session:
                session.add(action)
                await session.commit()
                action_id = action.id
        except Exception as exc:
            log.warning("动作持久化失败(非致命): %s", exc)

    return {
        "success": True,
        "action_type": action_type,
        "action_name": action_name,
        "action_id": action_id,
        "result": result,
    }


@store_app.post("/api/v4/actions/create")
async def v4_create_action(request: Request):
    """创建交易动作（不执行，仅入库待后续执行）。

    Body:
        action_type: str (required)
        params: dict (optional)
        strategy_id: int (optional)
        hot_event_id: int (optional)
        priority: int (optional, default=5)
    """
    try:
        body = await request.json()
    except Exception:
        body = {}

    action_type = body.get("action_type", "")
    if not action_type:
        return {"success": False, "error": "缺少 action_type 参数"}

    try:
        from empire.arbitrage.action_executor import ACTION_DEFINITIONS, ActionStatus
    except ImportError as exc:
        return {"success": False, "error": f"动作执行引擎未就绪: {exc}"}

    if action_type not in ACTION_DEFINITIONS:
        return {
            "success": False,
            "error": f"未知动作类型: {action_type}",
            "available_types": list(ACTION_DEFINITIONS.keys()),
        }

    action_def = ACTION_DEFINITIONS[action_type]
    action_name = action_def.get("name_cn", action_type)
    merged_params = dict(action_def.get("default_params", {}))
    merged_params.update(body.get("params", {}))

    # Use synchronous SQLite in a thread to avoid blocking the event loop
    import asyncio as _aio
    import sqlite3 as _sqlite3
    import json as _json
    import time as _time
    from config.settings import settings as _settings

    def _sync_insert_action():
        """Run in thread — uses own SQLite connection with retry on lock."""
        db_path = _settings.database_url.replace("sqlite+aiosqlite:///", "").replace("sqlite:///", "")
        last_err = None
        for attempt in range(5):
            try:
                conn = _sqlite3.connect(db_path, timeout=5)
                conn.execute("PRAGMA busy_timeout=5000")
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
                cursor = conn.cursor()
                cursor.execute(
                    """INSERT INTO trading_actions
                       (strategy_id, hot_event_id, action_type, action_name, target_platform,
                        params, status, result, error_message, priority, scheduled_at, started_at, completed_at, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        body.get("strategy_id"),
                        body.get("hot_event_id"),
                        action_type,
                        action_name,
                        merged_params.get("platform", ""),
                        _json.dumps(merged_params, ensure_ascii=False),
                        ActionStatus.PENDING.value,
                        "{}",
                        "",
                        body.get("priority", 5),
                        datetime.now(timezone.utc).isoformat(),
                        None,
                        None,
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
                aid = cursor.lastrowid
                conn.commit()
                conn.close()
                return aid
            except _sqlite3.OperationalError as e:
                last_err = e
                if "locked" in str(e).lower():
                    _time.sleep(1)
                    continue
                raise
            except Exception:
                raise
        raise last_err or RuntimeError("数据库写入失败")

    action_id = None
    try:
        action_id = await _aio.to_thread(_sync_insert_action)
    except Exception as exc:
        log.error("创建动作失败(sync): %s", exc, exc_info=True)
        err_str = str(exc)
        if "locked" in err_str.lower():
            return {"success": False, "error": "数据库繁忙，请稍后重试", "retryable": True}
        return {"success": False, "error": f"数据库写入失败: {exc}"}

    log.info("创建动作 #%d [%s] %s (待执行)", action_id, action_type, action_name)
    return {
        "success": True,
        "action_id": action_id,
        "action_type": action_type,
        "action_name": action_name,
        "status": "pending",
    }


@store_app.get("/api/v4/actions/types")
async def v4_action_types():
    """获取所有可用动作类型及其定义。"""
    try:
        from empire.arbitrage.action_executor import ACTION_DEFINITIONS
    except ImportError as exc:
        return {"success": False, "error": f"动作执行引擎未就绪: {exc}"}

    types = []
    for code, definition in ACTION_DEFINITIONS.items():
        types.append({
            "code": code,
            "name_cn": definition.get("name_cn", code),
            "category": definition.get("category", ""),
            "description": definition.get("description", ""),
            "requires_confirmation": definition.get("requires_confirmation", False),
            "default_params": definition.get("default_params", {}),
        })

    # 按类别分组
    categories: dict[str, list] = {}
    for t in types:
        cat = t["category"]
        if cat not in categories:
            categories[cat] = []
        categories[cat].append(t)

    return {
        "success": True,
        "total": len(types),
        "types": types,
        "categories": categories,
    }


# ------------------------------------------------------------------ V4.0 总览仪表盘 API
@store_app.get("/api/v4/dashboard")
async def v4_dashboard():
    """V4.0 总览数据：热点事件统计、策略统计、动作统计、品类分布、最近热点、待处理策略。"""
    async with SessionLocal() as session:
        # 热点事件统计
        hotspot_total = (await session.execute(select(func.count(HotEvent.id)))).scalar() or 0
        hotspot_by_status = {
            row[0]: row[1]
            for row in (await session.execute(
                select(HotEvent.status, func.count(HotEvent.id)).group_by(HotEvent.status)
            )).all()
        }

        # 策略统计
        strategy_total = (await session.execute(select(func.count(ArbitrageStrategy.id)))).scalar() or 0
        strategy_by_status = {
            row[0]: row[1]
            for row in (await session.execute(
                select(ArbitrageStrategy.status, func.count(ArbitrageStrategy.id))
                .group_by(ArbitrageStrategy.status)
            )).all()
        }

        # 动作统计
        action_total = (await session.execute(select(func.count(TradingAction.id)))).scalar() or 0
        action_by_status = {
            row[0]: row[1]
            for row in (await session.execute(
                select(TradingAction.status, func.count(TradingAction.id))
                .group_by(TradingAction.status)
            )).all()
        }

        # 品类分布（按热点事件关联品类统计，Top 10）
        category_dist = {
            (row[0] or "未分类"): row[1]
            for row in (await session.execute(
                select(HotEvent.category_name, func.count(HotEvent.id))
                .where(HotEvent.category_name != "")
                .group_by(HotEvent.category_name)
                .order_by(func.count(HotEvent.id).desc())
                .limit(10)
            )).all()
        }

        # 监控源统计
        monitor_total = (await session.execute(select(func.count(MonitorSource.id)))).scalar() or 0
        monitor_active = (await session.execute(
            select(func.count(MonitorSource.id)).where(MonitorSource.status == "active")
        )).scalar() or 0

        # 库存统计（Phase A 新增：真实库存数据）
        from empire.common.db import SkuInventory
        inv_total_skus = (await session.execute(select(func.count(SkuInventory.id)))).scalar() or 0
        inv_total_qty = (await session.execute(select(func.coalesce(func.sum(SkuInventory.quantity), 0)))).scalar() or 0
        inv_total_value = (await session.execute(
            select(func.coalesce(func.sum(SkuInventory.quantity * SkuInventory.avg_cost_price), 0))
        )).scalar() or 0
        inv_low_stock = (await session.execute(
            select(func.count(SkuInventory.id)).where(
                SkuInventory.available_qty > 0,
                SkuInventory.available_qty <= SkuInventory.min_stock,
            )
        )).scalar() or 0
        inv_out_of_stock = (await session.execute(
            select(func.count(SkuInventory.id)).where(SkuInventory.quantity == 0)
        )).scalar() or 0
        inv_clearance = (await session.execute(
            select(func.count(SkuInventory.id)).where(SkuInventory.is_clearance == True)
        )).scalar() or 0

        # 经营级指标（订单统计）
        from empire.common.db import Order as OrderModel, OrderStatus
        from datetime import timedelta as _td
        _thirty_days_ago = datetime.now(timezone.utc) - _td(days=30)
        _valid_statuses = [OrderStatus.PAID.value, OrderStatus.SHIPPED.value, OrderStatus.DELIVERED.value]

        _orders_30d_q = select(OrderModel).where(
            OrderModel.created_at >= _thirty_days_ago,
        )
        _total_orders_30d = (await session.execute(
            select(func.count(OrderModel.id)).select_from(_orders_30d_q.subquery())
        )).scalar() or 0

        _valid_orders_q = _orders_30d_q.where(OrderModel.status.in_(_valid_statuses))
        _valid_count = (await session.execute(
            select(func.count(OrderModel.id)).select_from(_valid_orders_q.subquery())
        )).scalar() or 0

        _total_revenue = (await session.execute(
            select(func.coalesce(func.sum(OrderModel.amount), 0)).select_from(_valid_orders_q.subquery())
        )).scalar() or 0

        _total_cost = (await session.execute(
            select(func.coalesce(func.sum(OrderModel.cost_amount), 0)).select_from(_valid_orders_q.subquery())
        )).scalar() or 0

        _total_profit = _total_revenue - _total_cost
        _profit_rate = round(_total_profit / _total_revenue, 4) if _total_revenue > 0 else 0
        _avg_order_value = round(_total_revenue / _valid_count, 0) if _valid_count > 0 else 0

        _refund_count = (await session.execute(
            select(func.count(OrderModel.id)).where(
                OrderModel.created_at >= _thirty_days_ago,
                OrderModel.status.in_([OrderStatus.REFUNDED.value, OrderStatus.CANCELLED.value]),
            )
        )).scalar() or 0
        _refund_rate = round(_refund_count / _total_orders_30d, 4) if _total_orders_30d > 0 else 0

        # 最近热点（10条）
        recent_hotspots = (
            await session.execute(
                select(HotEvent).order_by(HotEvent.detected_at.desc()).limit(10)
            )
        ).scalars().all()

        # 待处理策略（10条）
        pending_strategies = (
            await session.execute(
                select(ArbitrageStrategy)
                .where(ArbitrageStrategy.status == "pending")
                .order_by(ArbitrageStrategy.created_at.desc())
                .limit(10)
            )
        ).scalars().all()

    return {
        "hotspots": {
            "total": hotspot_total,
            "by_status": hotspot_by_status,
        },
        "strategies": {
            "total": strategy_total,
            "by_status": strategy_by_status,
        },
        "actions": {
            "total": action_total,
            "by_status": action_by_status,
        },
        "monitor_sources": {
            "total": monitor_total,
            "active": monitor_active,
        },
        "inventory": {
            "total_skus": inv_total_skus,
            "total_quantity": inv_total_qty,
            "total_value_cents": inv_total_value,
            "total_value_yuan": round(inv_total_value / 100, 2),
            "low_stock": inv_low_stock,
            "out_of_stock": inv_out_of_stock,
            "clearance": inv_clearance,
        },
        "orders": {
            "total_30d": _total_orders_30d,
            "valid_30d": _valid_count,
            "total_revenue_cents": _total_revenue,
            "total_revenue_yuan": round(_total_revenue / 100, 2),
            "total_cost_cents": _total_cost,
            "total_cost_yuan": round(_total_cost / 100, 2),
            "total_profit_cents": _total_profit,
            "total_profit_yuan": round(_total_profit / 100, 2),
            "profit_rate": _profit_rate,
            "profit_rate_pct": round(_profit_rate * 100, 2),
            "avg_order_value_cents": int(_avg_order_value),
            "avg_order_value_yuan": round(_avg_order_value / 100, 2),
            "refund_count": _refund_count,
            "refund_rate": _refund_rate,
            "refund_rate_pct": round(_refund_rate * 100, 2),
        },
        "category_distribution": category_dist,
        "recent_hotspots": [_v4_hot_event_dict(he) for he in recent_hotspots],
        "pending_strategies": [_v4_strategy_dict(s) for s in pending_strategies],
    }


# ------------------------------------------------------------------ V4.0 意图分类 API
@store_app.post("/api/v4/intent/classify")
async def v4_classify_intent(request: Request):
    """对文本进行6类意图分类 (求购/出售/询问/抱怨/炫耀/新闻)。

    请求体: {"text": "待分类文本"}
    返回: {"intent": "...", "confidence": 0.0-1.0, "entities": {...}}
    """
    try:
        body = await request.json()
    except Exception:
        body = {}
    text = body.get("text", "")
    if not text.strip():
        raise HTTPException(status_code=400, detail="text 参数不能为空")

    from empire.intelligence.analyzer import classify_intent, extract_entities

    intent_result = classify_intent(text)
    entities = extract_entities(text)
    return {"success": True, "intent": intent_result, "entities": entities}


# ------------------------------------------------------------------ V4.0 候选品类管理 API
@store_app.get("/api/v4/categories/candidates")
async def v4_list_candidate_categories():
    """列出所有候选品类节点 (待审核)。"""
    async with SessionLocal() as session:
        result = await session.execute(
            select(Category).where(Category.code.like("candidate.%"))
            .order_by(Category.id.desc())
        )
        cats = result.scalars().all()
    return {
        "candidates": [
            {
                "id": c.id,
                "code": c.code,
                "name": c.name,
                "meta": c.meta or {},
                "is_active": c.is_active,
                "created_at": c.created_at.isoformat() if c.created_at else None,
            }
            for c in cats
        ],
        "total": len(cats),
    }


@store_app.post("/api/v4/categories/{category_id}/activate")
async def v4_activate_category(category_id: int):
    """激活候选品类 (审核通过后正式加入图谱)。"""
    async with SessionLocal() as session:
        cat = await session.get(Category, category_id)
        if not cat:
            raise HTTPException(status_code=404, detail="品类不存在")
        cat.is_active = True
        await session.commit()
    return {"success": True, "category_id": category_id, "is_active": True}


# ==================================================================
# 实时事件流与全量流量监控 API
# ==================================================================

@store_app.get("/api/events/stream")
async def event_stream_sse(
    module: str = "",
    severity: str = "",
    type: str = "",
    keyword: str = "",
):
    """SSE 实时事件流 — Server-Sent Events。

    查询参数作为筛选条件:
      module: 按模块筛选 (intelligence/factory/store/arbitrage/system)
      severity: 按严重级别筛选 (info/success/warning/error)
      type: 按事件类型筛选 (模糊匹配)
      keyword: 关键词搜索
    """
    from empire.common.event_bus import get_event_bus

    bus = get_event_bus()
    filt: dict = {}
    if module:
        filt["module"] = module
    if severity:
        filt["severity"] = severity
    if type:
        filt["type"] = type
    if keyword:
        filt["keyword"] = keyword

    sub_id, queue = bus.subscribe_sse(filt)

    async def event_generator():
        try:
            async for chunk in bus.sse_stream(sub_id, queue):
                yield chunk
        finally:
            bus.unsubscribe(sub_id)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@store_app.get("/api/events/history")
async def event_history(
    module: str = "",
    severity: str = "",
    type: str = "",
    keyword: str = "",
    limit: int = 100,
    offset: int = 0,
):
    """查询历史事件（分页 + 筛选）。"""
    from empire.common.event_bus import get_event_bus

    bus = get_event_bus()
    result = await bus.query_events(
        module=module,
        severity=severity,
        event_type=type,
        keyword=keyword,
        limit=min(limit, 500),
        offset=offset,
    )
    return result


@store_app.get("/api/events/stats")
async def event_stats():
    """全量流量统计 — 速率/分布/延迟/错误/健康评分。"""
    from empire.common.event_bus import get_event_bus

    bus = get_event_bus()
    return bus.get_traffic_stats()


@store_app.post("/api/events/query")
async def event_natural_language_query(request: Request):
    """智能查询 — LLM 自然语言查询事件数据。

    Body:
        question: str — 用户的自然语言问题
    """
    try:
        body = await request.json()
    except Exception:
        body = {}

    question = body.get("question", "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="question 为必填项")

    from empire.common.event_bus import get_event_bus

    bus = get_event_bus()
    try:
        result = await bus.natural_language_query(question)
        return {"success": True, **result}
    except Exception as exc:
        log.error("智能查询失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc), "question": question}


@store_app.post("/api/events/publish")
async def event_publish(request: Request):
    """手动发布事件（用于测试/调试）。

    Body:
        event_type: str — 事件类型 (如 "com.empire.test.custom")
        source: str — 事件来源
        data: dict — 业务数据
        subject: str — 事件主题
    """
    try:
        body = await request.json()
    except Exception:
        body = {}

    event_type = body.get("event_type", "com.empire.test.manual")
    source = body.get("source", "/api/manual")
    data = body.get("data", {})
    subject = body.get("subject", "")

    from empire.common.event_bus import publish_event

    try:
        event = await publish_event(event_type, source, data, subject)
        return {"success": True, "event": event}
    except Exception as exc:
        log.error("事件发布失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.get("/api/events/recent")
async def event_recent(limit: int = 50):
    """获取最近事件（从内存缓存，快速响应）。"""
    from empire.common.event_bus import get_event_bus

    bus = get_event_bus()
    recent = list(bus._recent_events)[-limit:]
    return {
        "events": recent,
        "count": len(recent),
    }


# ======================================================================
# PDF 报告导出 API
# ======================================================================

# 每日自动导出开关（存储在内存中，重启后默认关闭）
_pdf_auto_export_enabled: bool = False
_pdf_last_export_date: str = ""


@store_app.post("/api/pdf/export")
async def pdf_export():
    """手动触发 PDF 报告导出。返回文件供下载。"""
    try:
        from empire.store.pdf_report import generate_report_sync
        file_path = generate_report_sync()
        from pathlib import Path as _P
        p = _P(file_path)
        if not p.exists():
            return {"success": False, "error": "PDF 文件生成失败"}
        return FileResponse(
            path=str(p),
            media_type="application/pdf",
            filename=p.name,
            headers={"Content-Disposition": f'attachment; filename="{p.name}"'},
        )
    except Exception as exc:
        log.error("PDF 导出失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.get("/api/pdf/status")
async def pdf_status():
    """获取 PDF 自动导出的开关状态和上次导出日期。"""
    return {
        "auto_export_enabled": _pdf_auto_export_enabled,
        "last_export_date": _pdf_last_export_date,
    }


@store_app.post("/api/pdf/toggle")
async def pdf_toggle(request: Request):
    """切换每日自动导出 PDF 的开关。"""
    global _pdf_auto_export_enabled
    try:
        body = await request.json()
    except Exception:
        body = {}
    enabled = body.get("enabled", not _pdf_auto_export_enabled)
    _pdf_auto_export_enabled = bool(enabled)
    log.info("PDF 自动导出已%s", "开启" if _pdf_auto_export_enabled else "关闭")
    return {
        "success": True,
        "auto_export_enabled": _pdf_auto_export_enabled,
        "message": f"每日自动导出已{'开启' if _pdf_auto_export_enabled else '关闭'}",
    }


@store_app.get("/api/pdf/download/{filename}")
async def pdf_download(filename: str):
    """下载已生成的 PDF 报告文件。"""
    from pathlib import Path as _P
    reports_dir = _P("data/reports")
    file_path = reports_dir / filename
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="报告文件不存在")
    return FileResponse(
        path=str(file_path),
        media_type="application/pdf",
        filename=filename,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@store_app.get("/api/pdf/list")
async def pdf_list():
    """列出所有已生成的 PDF 报告。"""
    from pathlib import Path as _P
    reports_dir = _P("data/reports")
    if not reports_dir.exists():
        return {"reports": [], "total": 0}
    reports = []
    for f in sorted(reports_dir.glob("daily_report_*.pdf"), reverse=True):
        stat = f.stat()
        reports.append({
            "filename": f.name,
            "size_kb": round(stat.st_size / 1024, 1),
            "created_at": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            "url": f"/api/pdf/download/{f.name}",
        })
    return {"reports": reports, "total": len(reports)}


# ======================================================================
# V4 品类专属套利路径 API (Chapter 3)
# ======================================================================

@store_app.get("/api/v4/paths")
async def v4_list_paths():
    """列出所有可用的品类专属套利路径。"""
    try:
        from empire.arbitrage.category_paths import list_available_paths
        paths = list_available_paths()
        return {"success": True, "paths": paths, "total": len(paths)}
    except Exception as exc:
        log.error("列出套利路径失败: %s", exc)
        return {"success": False, "error": str(exc)}


@store_app.get("/api/v4/paths/{category_code}/config")
async def v4_get_path_config(category_code: str):
    """获取指定品类的套利路径配置。"""
    try:
        from empire.arbitrage.category_paths import get_path_for_category
        path = get_path_for_category(category_code)
        if path is None:
            raise HTTPException(status_code=404, detail=f"品类 '{category_code}' 无套利路径")
        return {"success": True, "category": category_code, "config": path.get_path_config()}
    except HTTPException:
        raise
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@store_app.post("/api/v4/paths/{category_code}/execute")
async def v4_execute_path(category_code: str):
    """执行指定品类的完整套利路径流水线。"""
    try:
        from empire.arbitrage.category_paths import execute_path
        result = await execute_path(category_code)
        return {"success": True, "category": category_code, "result": result}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        log.error("执行套利路径失败 [%s]: %s", category_code, exc)
        return {"success": False, "error": str(exc), "category": category_code}


# --- 日常用品 ---

@store_app.post("/api/v4/paths/daily/price-matrix")
async def v4_daily_price_matrix(request: Request):
    """日常用品：跨平台价格监控矩阵。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    products = body.get("products", [])
    from empire.arbitrage.category_paths import DailyGoodsPath
    path = DailyGoodsPath()
    result = await path.cross_platform_price_matrix(products)
    return {"success": True, "result": result}


@store_app.post("/api/v4/paths/daily/detect-deals")
async def v4_daily_detect_deals():
    """日常用品：检测薅羊毛机会（百亿补贴/临期特价/新用户0元购）。"""
    from empire.arbitrage.category_paths import DailyGoodsPath
    path = DailyGoodsPath()
    result = await path.detect_deals()
    return {"success": True, "result": result}


@store_app.post("/api/v4/paths/daily/group-buy-content")
async def v4_daily_group_buy_content(request: Request):
    """日常用品：生成私域社群团购图文内容。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    products = body.get("products", [])
    from empire.arbitrage.category_paths import DailyGoodsPath
    path = DailyGoodsPath()
    # Normalize products: request may use "price" instead of "base_price"
    normalized = []
    for item in products:
        if isinstance(item, dict):
            normalized.append({
                "name": item.get("name", "未知商品"),
                "base_price": item.get("base_price", item.get("price", 50.0)),
                "unit": item.get("unit", "件"),
                "category": item.get("category", "daily"),
            })
    result = await path.generate_group_buy_content(normalized if normalized else None)
    return {"success": True, "result": result}


# --- 二手车 ---

@store_app.post("/api/v4/paths/car/aggregate")
async def v4_car_aggregate():
    """二手车：聚合各大平台车源信息。"""
    from empire.arbitrage.category_paths import UsedCarPath
    path = UsedCarPath()
    result = await path.aggregate_car_sources()
    return {"success": True, "result": result}


@store_app.post("/api/v4/paths/car/find-leads")
async def v4_car_find_leads():
    """二手车：发现求购线索。"""
    from empire.arbitrage.category_paths import UsedCarPath
    path = UsedCarPath()
    result = await path.find_purchase_leads()
    return {"success": True, "result": result}


@store_app.post("/api/v4/paths/car/report")
async def v4_car_report(request: Request):
    """二手车：生成AI估价与车况报告。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    car_info = body.get("car_info", {})
    if not car_info:
        raise HTTPException(status_code=400, detail="car_info 为必填项")
    from empire.arbitrage.category_paths import UsedCarPath
    path = UsedCarPath()
    result = await path.generate_car_report(car_info)
    return {"success": True, "result": result}


@store_app.post("/api/v4/paths/car/match")
async def v4_car_match(request: Request):
    """二手车：将求购线索与车源进行匹配。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    from empire.arbitrage.category_paths import UsedCarPath
    path = UsedCarPath()
    leads = body.get("leads")
    sources = body.get("sources")
    if not leads:
        lead_result = await path.find_purchase_leads()
        leads = lead_result.get("leads", [])
    if not sources:
        source_result = await path.aggregate_car_sources()
        sources = source_result.get("sources", [])
    result = await path.match_leads_to_sources(leads, sources)
    return {"success": True, "result": result}


# --- 二手奢侈品 ---

@store_app.post("/api/v4/paths/luxury/monitor-urgent")
async def v4_luxury_monitor_urgent():
    """二手奢侈品：监控急售/低价信息。"""
    from empire.arbitrage.category_paths import LuxuryPath
    path = LuxuryPath()
    result = await path.monitor_urgent_sales()
    return {"success": True, "result": result}


@store_app.post("/api/v4/paths/luxury/monitor-japan")
async def v4_luxury_monitor_japan():
    """二手奢侈品：监控日本中古市场。"""
    from empire.arbitrage.category_paths import LuxuryPath
    path = LuxuryPath()
    result = await path.monitor_japan_market()
    return {"success": True, "result": result}


@store_app.post("/api/v4/paths/luxury/authenticate")
async def v4_luxury_authenticate(request: Request):
    """二手奢侈品：GPT-4V多模态鉴定初筛。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    image_urls = body.get("image_urls", [])
    brand = body.get("brand", "")
    category = body.get("category", "")
    if not image_urls:
        raise HTTPException(status_code=400, detail="image_urls 为必填项")
    from empire.arbitrage.category_paths import LuxuryPath
    path = LuxuryPath()
    result = await path.authenticate_with_vision(image_urls, brand, category)
    return {"success": True, "result": result}


@store_app.post("/api/v4/paths/luxury/content")
async def v4_luxury_content(request: Request):
    """二手奢侈品：生成科普内容。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    topic = body.get("topic", "奢侈品鉴定入门指南")
    from empire.arbitrage.category_paths import LuxuryPath
    path = LuxuryPath()
    result = await path.generate_luxury_content(topic)
    return {"success": True, "result": result}


@store_app.post("/api/v4/paths/luxury/consignment")
async def v4_luxury_consignment(request: Request):
    """二手奢侈品：寄售管理。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    item = body.get("item", {})
    if not item:
        raise HTTPException(status_code=400, detail="item 为必填项")
    from empire.arbitrage.category_paths import LuxuryPath
    path = LuxuryPath()
    result = await path.manage_consignment(item)
    return {"success": True, "result": result}


# --- 潮玩/球鞋 ---

@store_app.get("/api/v4/paths/trendy/release-calendar")
async def v4_trendy_release_calendar(weeks: int = 2):
    """潮玩/球鞋：获取发售日历。"""
    from empire.arbitrage.category_paths import TrendyPath
    path = TrendyPath()
    result = await path.get_release_calendar(weeks)
    return {"success": True, "result": result}


@store_app.post("/api/v4/paths/trendy/scan-secondary")
async def v4_trendy_scan_secondary():
    """潮玩/球鞋：扫描二级市场价格。"""
    from empire.arbitrage.category_paths import TrendyPath
    path = TrendyPath()
    result = await path.scan_secondary_market()
    return {"success": True, "result": result}


@store_app.post("/api/v4/paths/trendy/premium-estimate")
async def v4_trendy_premium_estimate(request: Request):
    """潮玩/球鞋：预估溢价率。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    product_name = body.get("product_name", "")
    if not product_name:
        raise HTTPException(status_code=400, detail="product_name 为必填项")
    from empire.arbitrage.category_paths import TrendyPath
    path = TrendyPath()
    result = await path.estimate_premium_rate(product_name)
    return {"success": True, "result": result}


# --- 虚拟数字商品 ---

@store_app.post("/api/v4/paths/virtual/hotspot-to-product")
async def v4_virtual_hotspot_to_product(request: Request):
    """虚拟数字商品：热点词→AI产品。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    keyword = body.get("keyword", "")
    if not keyword:
        raise HTTPException(status_code=400, detail="keyword 为必填项")
    from empire.arbitrage.category_paths import VirtualProductPath
    path = VirtualProductPath()
    result = await path.hotspot_to_product(keyword)
    return {"success": True, "result": result}


@store_app.post("/api/v4/paths/virtual/longtail-keywords")
async def v4_virtual_longtail_keywords():
    """虚拟数字商品：发现长尾关键词。"""
    from empire.arbitrage.category_paths import VirtualProductPath
    path = VirtualProductPath()
    result = await path.discover_longtail_keywords()
    return {"success": True, "result": result}


@store_app.post("/api/v4/paths/virtual/generate-product")
async def v4_virtual_generate_product(request: Request):
    """虚拟数字商品：生成数字产品内容。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    keyword = body.get("keyword", "")
    product_type = body.get("product_type", "prompt_pack")
    if not keyword:
        raise HTTPException(status_code=400, detail="keyword 为必填项")
    from empire.arbitrage.category_paths import VirtualProductPath
    path = VirtualProductPath()
    result = await path.generate_digital_product(keyword, product_type)
    return {"success": True, "result": result}


# ======================================================================
# V4.0 Phase A — 真实数据基建 API（库存 + 闲鱼）
# ======================================================================

# --- 库存管理 API ---

@store_app.get("/api/v4/inventory/skus")
async def v4_list_skus(
    category: str = "",
    status: str = "",
    low_stock_only: bool = False,
    limit: int = 50,
    offset: int = 0,
):
    """SKU 库存列表。"""
    from empire.arbitrage.inventory_manager import list_skus
    try:
        skus, total = await list_skus(
            category=category,
            status=status,
            low_stock_only=low_stock_only,
            limit=limit,
            offset=offset,
        )
        sku_list = []
        for s in skus:
            sku_list.append({
                "id": s.id,
                "sku_code": s.sku_code,
                "name": s.name,
                "category": s.category,
                "quantity": s.quantity,
                "available_qty": s.available_qty,
                "reserved_qty": s.reserved_qty,
                "cost_price": s.cost_price,
                "avg_cost_price": s.avg_cost_price,
                "selling_price": s.selling_price,
                "min_selling_price": s.min_selling_price,
                "status": s.status,
                "is_clearance": s.is_clearance,
                "price_cut_count": s.price_cut_count,
                "listed_at": s.listed_at.isoformat() if s.listed_at else None,
                "created_at": s.created_at.isoformat() if s.created_at else None,
            })
        return {"success": True, "skus": sku_list, "total": total, "limit": limit, "offset": offset}
    except Exception as exc:
        log.error("获取 SKU 列表失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/v4/inventory/skus")
async def v4_create_sku(request: Request):
    """创建新 SKU。"""
    try:
        body = await request.json()
    except Exception:
        body = {}

    sku_code = body.get("sku_code", "")
    name = body.get("name", "")
    if not sku_code or not name:
        raise HTTPException(status_code=400, detail="sku_code 和 name 为必填项")

    from empire.arbitrage.inventory_manager import create_sku
    try:
        sku = await create_sku(
            sku_code=sku_code,
            name=name,
            product_id=body.get("product_id"),
            category=body.get("category", ""),
            specs=body.get("specs", {}),
            cost_price=body.get("cost_price", 0),
            selling_price=body.get("selling_price", 0),
            min_selling_price=body.get("min_selling_price", 0),
            quantity=body.get("quantity", 0),
            supplier=body.get("supplier", ""),
            supplier_url=body.get("supplier_url", ""),
            min_stock=body.get("min_stock", 5),
            max_stock=body.get("max_stock", 100),
        )
        return {
            "success": True,
            "sku": {
                "id": sku.id,
                "sku_code": sku.sku_code,
                "name": sku.name,
                "quantity": sku.quantity,
            },
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as exc:
        log.error("创建 SKU 失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/v4/inventory/skus/{sku_code}/stock-in")
async def v4_stock_in(sku_code: str, request: Request):
    """入库操作。"""
    try:
        body = await request.json()
    except Exception:
        body = {}

    quantity = body.get("quantity", 0)
    unit_price = body.get("unit_price", 0)
    if quantity <= 0:
        raise HTTPException(status_code=400, detail="quantity 必须大于 0")

    from empire.arbitrage.inventory_manager import stock_in
    try:
        result = await stock_in(
            sku_code=sku_code,
            quantity=quantity,
            unit_price=unit_price,
            tx_type=body.get("tx_type", "purchase"),
            supplier=body.get("supplier", ""),
            remark=body.get("remark", ""),
        )
        return result
    except Exception as exc:
        log.error("入库失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/v4/inventory/skus/{sku_code}/stock-out")
async def v4_stock_out(sku_code: str, request: Request):
    """出库操作。"""
    try:
        body = await request.json()
    except Exception:
        body = {}

    quantity = body.get("quantity", 0)
    if quantity <= 0:
        raise HTTPException(status_code=400, detail="quantity 必须大于 0")

    from empire.arbitrage.inventory_manager import stock_out
    try:
        result = await stock_out(
            sku_code=sku_code,
            quantity=quantity,
            unit_price=body.get("unit_price", 0),
            tx_type=body.get("tx_type", "sale"),
            order_id=body.get("order_id"),
            listing_id=body.get("listing_id", ""),
            remark=body.get("remark", ""),
        )
        return result
    except Exception as exc:
        log.error("出库失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.get("/api/v4/inventory/stats")
async def v4_inventory_stats():
    """库存统计总览。"""
    from empire.arbitrage.inventory_manager import get_inventory_stats
    try:
        stats = await get_inventory_stats()
        return {"success": True, **stats}
    except Exception as exc:
        log.error("获取库存统计失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.get("/api/v4/inventory/transactions")
async def v4_inventory_transactions(
    sku_code: str = "",
    tx_type: str = "",
    limit: int = 50,
    offset: int = 0,
):
    """库存流水记录。"""
    from empire.arbitrage.inventory_manager import get_transaction_history
    try:
        txs, total = await get_transaction_history(
            sku_code=sku_code,
            tx_type=tx_type,
            limit=limit,
            offset=offset,
        )
        tx_list = []
        for t in txs:
            tx_list.append({
                "id": t.id,
                "sku_code": t.sku_code,
                "tx_type": t.tx_type,
                "tx_direction": t.tx_direction,
                "quantity_change": t.quantity_change,
                "unit_price": t.unit_price,
                "total_amount": t.total_amount,
                "balance_after": t.balance_after,
                "supplier": t.supplier,
                "order_id": t.order_id,
                "remark": t.remark,
                "created_at": t.created_at.isoformat() if t.created_at else None,
            })
        return {"success": True, "transactions": tx_list, "total": total, "limit": limit, "offset": offset}
    except Exception as exc:
        log.error("获取库存流水失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/v4/inventory/clearance/check")
async def v4_clearance_check():
    """执行清仓检查（批量处理所有符合条件的 SKU）。"""
    from empire.arbitrage.inventory_manager import run_clearance_check
    try:
        result = await run_clearance_check()
        return result
    except Exception as exc:
        log.error("清仓检查失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


# --- 闲鱼适配器 API ---

@store_app.post("/api/v4/xianyu/login")
async def v4_xianyu_login():
    """启动闲鱼扫码登录（打开浏览器显示二维码）。"""
    from empire.arbitrage.xianyu_adapter import login_qrcode
    try:
        # 登录是一个阻塞操作（需要用户扫码），所以这里返回一个任务状态
        # 实际使用时应该通过 CLI 执行登录
        result = await login_qrcode()
        return result
    except Exception as exc:
        log.error("闲鱼登录失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/v4/xianyu/publish")
async def v4_xianyu_publish(request: Request):
    """在闲鱼发布商品。"""
    try:
        body = await request.json()
    except Exception:
        body = {}

    title = body.get("title", "")
    price = body.get("price", 0)
    description = body.get("description", "")
    if not title or price <= 0:
        raise HTTPException(status_code=400, detail="title 和 price 为必填项")

    from empire.arbitrage.xianyu_adapter import publish_listing
    try:
        result = await publish_listing(
            title=title,
            price=float(price),
            description=description,
            images=body.get("images", []),
            category=body.get("category", ""),
            headless=body.get("headless", True),
        )
        return result
    except Exception as exc:
        log.error("闲鱼发布失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.get("/api/v4/xianyu/prices")
async def v4_xianyu_prices(
    keyword: str = "",
    max_items: int = 20,
):
    """采集闲鱼同类商品价格分布。"""
    if not keyword:
        raise HTTPException(status_code=400, detail="keyword 为必填项")

    from empire.arbitrage.xianyu_adapter import search_prices_cached
    try:
        result = await search_prices_cached(keyword, max_items=max_items)
        return result
    except Exception as exc:
        log.error("闲鱼价格采集失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc), "items": [], "price_stats": {}}


@store_app.post("/api/v4/xianyu/sync-orders")
async def v4_xianyu_sync_orders():
    """同步闲鱼订单状态（仅抓取，不入库）。"""
    from empire.arbitrage.xianyu_adapter import sync_orders
    try:
        result = await sync_orders()
        return result
    except Exception as exc:
        log.error("闲鱼订单同步失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc), "orders": [], "count": 0}


# ======================================================================
# V4.0 订单管理 API
# ======================================================================

@store_app.get("/api/v4/orders")
async def v4_list_orders(
    platform: str = "",
    status: str = "",
    sku_id: int | None = None,
    limit: int = 50,
    offset: int = 0,
):
    """订单列表。"""
    from empire.arbitrage.order_manager import list_orders
    try:
        orders, total = await list_orders(
            platform=platform,
            status=status,
            sku_id=sku_id,
            limit=limit,
            offset=offset,
        )
        order_list = []
        for order in orders:
            order_list.append({
                "id": order.id,
                "platform_order_id": order.platform_order_id,
                "platform": order.platform,
                "sku_id": order.sku_id,
                "product_id": order.product_id,
                "amount_cents": order.amount,
                "amount_yuan": round(order.amount / 100, 2),
                "cost_amount_cents": order.cost_amount,
                "cost_amount_yuan": round(order.cost_amount / 100, 2),
                "profit_cents": order.amount - order.cost_amount,
                "profit_yuan": round((order.amount - order.cost_amount) / 100, 2),
                "quantity": order.quantity,
                "buyer_nick": order.buyer_nick,
                "status": order.status.value if hasattr(order.status, 'value') else str(order.status),
                "shipping_fee": order.shipping_fee,
                "tracking_number": order.tracking_number,
                "remark": order.remark,
                "extra": order.extra,
                "created_at": order.created_at.isoformat() if order.created_at else None,
                "paid_at": order.paid_at.isoformat() if order.paid_at else None,
                "shipped_at": order.shipped_at.isoformat() if order.shipped_at else None,
                "delivered_at": order.delivered_at.isoformat() if order.delivered_at else None,
            })
        return {"success": True, "orders": order_list, "total": total, "limit": limit, "offset": offset}
    except Exception as exc:
        log.error("获取订单列表失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc), "orders": [], "total": 0}


@store_app.get("/api/v4/orders/stats")
async def v4_order_stats(days: int = 30):
    """订单统计（经营级指标：销售额/毛利/客单价/退款率）。"""
    from empire.arbitrage.order_manager import get_order_stats
    try:
        stats = await get_order_stats(days=days)
        return {"success": True, "stats": stats}
    except Exception as exc:
        log.error("获取订单统计失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/v4/orders/sync-xianyu")
async def v4_sync_xianyu_orders(account_id: str = "default"):
    """同步闲鱼订单并入库（自动去重 + 库存扣减）。"""
    from empire.arbitrage.order_manager import sync_xianyu_orders_to_db
    try:
        result = await sync_xianyu_orders_to_db(account_id=account_id)
        return result
    except Exception as exc:
        log.error("闲鱼订单同步入库失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/v4/orders/{order_id}/status")
async def v4_update_order_status(order_id: int, request: Request):
    """更新订单状态。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    new_status = body.get("status", "")
    remark = body.get("remark", "")
    if not new_status:
        raise HTTPException(status_code=400, detail="status 为必填项")

    from empire.arbitrage.order_manager import update_order_status
    from empire.common.db import OrderStatus
    try:
        status_enum = OrderStatus(new_status)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"无效的订单状态: {new_status}")

    try:
        order = await update_order_status(order_id, status_enum, remark=remark)
        if not order:
            raise HTTPException(status_code=404, detail="订单不存在")
        return {"success": True, "order_id": order.id, "status": order.status.value}
    except HTTPException:
        raise
    except Exception as exc:
        log.error("更新订单状态失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/v4/orders/{order_id}/ship")
async def v4_ship_order(order_id: int, request: Request):
    """订单发货：录入物流单号 + 标记已发货。"""
    try:
        body = await request.json()
    except Exception:
        body = {}

    tracking_number = body.get("tracking_number", "")
    if not tracking_number:
        raise HTTPException(status_code=400, detail="tracking_number 为必填项")

    tracking_company = body.get("tracking_company", "")
    remark = body.get("remark", "")

    from empire.arbitrage.order_manager import ship_order
    try:
        order = await ship_order(
            order_id=order_id,
            tracking_number=tracking_number,
            tracking_company=tracking_company,
            remark=remark,
        )
        if not order:
            raise HTTPException(status_code=400, detail="订单不存在或状态不允许发货")
        return {
            "success": True,
            "order_id": order.id,
            "status": order.status.value,
            "tracking_number": order.tracking_number,
            "tracking_company": order.tracking_company,
            "shipped_at": order.shipped_at.isoformat() if order.shipped_at else None,
        }
    except HTTPException:
        raise
    except Exception as exc:
        log.error("订单发货失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/v4/orders/batch-ship")
async def v4_batch_ship(request: Request):
    """批量发货。"""
    try:
        body = await request.json()
    except Exception:
        body = {}

    shipments = body.get("shipments", [])
    if not shipments:
        raise HTTPException(status_code=400, detail="shipments 为必填项")

    from empire.arbitrage.order_manager import batch_ship_orders
    try:
        result = await batch_ship_orders(shipments)
        return result
    except Exception as exc:
        log.error("批量发货失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


# ======================================================================
# V4.0 上架管理 API（Listing + 内容关联）
# ======================================================================

@store_app.get("/api/v4/listings")
async def v4_list_listings(
    channel: str = "",
    status: str = "",
    sku_code: str = "",
    persona_id: str = "",
    limit: int = 50,
    offset: int = 0,
):
    """上架记录列表（支持按渠道/状态/SKU/人设筛选）。"""
    from empire.arbitrage.listing_manager import list_listings
    try:
        listings, total = await list_listings(
            channel=channel if channel else None,
            status=status if status else None,
            sku_code=sku_code if sku_code else None,
            persona_id=persona_id if persona_id else None,
            limit=limit,
            offset=offset,
        )
        result = []
        for l in listings:
            result.append({
                "id": l.id,
                "sku_id": l.sku_id,
                "product_id": l.product_id,
                "channel": l.channel,
                "title": l.title,
                "price_yuan": l.price / 100,
                "persona_id": l.persona_id,
                "status": l.status,
                "external_id": l.external_id,
                "url": l.url,
                "view_count": l.view_count,
                "want_count": l.want_count,
                "sold_count": l.sold_count,
                "tags": l.tags if isinstance(l.tags, list) else [],
                "created_at": l.created_at.isoformat() if l.created_at else None,
            })
        return {"success": True, "listings": result, "total": total}
    except Exception as exc:
        log.error("获取上架列表失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.get("/api/v4/listings/{listing_id}")
async def v4_get_listing(listing_id: int):
    """上架记录详情。"""
    from empire.arbitrage.listing_manager import get_listing
    try:
        listing = await get_listing(listing_id)
        if not listing:
            raise HTTPException(status_code=404, detail="上架记录不存在")
        return {
            "success": True,
            "listing": {
                "id": listing.id,
                "sku_id": listing.sku_id,
                "product_id": listing.product_id,
                "channel": listing.channel,
                "title": listing.title,
                "description": listing.description,
                "price_yuan": listing.price / 100,
                "persona_id": listing.persona_id,
                "status": listing.status,
                "external_id": listing.external_id,
                "url": listing.url,
                "view_count": listing.view_count,
                "want_count": listing.want_count,
                "sold_count": listing.sold_count,
                "tags": listing.tags if isinstance(listing.tags, list) else [],
                "extra": listing.extra or {},
                "created_at": listing.created_at.isoformat() if listing.created_at else None,
                "updated_at": listing.updated_at.isoformat() if listing.updated_at else None,
            }
        }
    except HTTPException:
        raise
    except Exception as exc:
        log.error("获取上架详情失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/v4/listings")
async def v4_create_listing(request: Request):
    """创建上架记录（手动录入内容）。"""
    from empire.arbitrage.listing_manager import create_listing
    try:
        body = await request.json()
    except Exception:
        body = {}

    sku_code = body.get("sku_code", "")
    channel = body.get("channel", "")
    if not sku_code or not channel:
        raise HTTPException(status_code=400, detail="sku_code 和 channel 为必填项")

    try:
        listing = await create_listing(
            sku_code=sku_code,
            channel=channel,
            title=body.get("title", ""),
            description=body.get("description", ""),
            price_cents=int(float(body.get("price_yuan", 0)) * 100) if body.get("price_yuan") else 0,
            persona_id=body.get("persona_id", ""),
            tags=body.get("tags", []),
            external_id=body.get("external_id", ""),
            url=body.get("url", ""),
            extra=body.get("extra"),
        )
        return {"success": True, "listing_id": listing.id, "status": listing.status}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as exc:
        log.error("创建上架失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/v4/listings/create-with-content")
async def v4_create_listing_with_content(request: Request):
    """一键创建上架：自动生成人设化内容 + 创建 Listing。"""
    from empire.arbitrage.listing_manager import create_listing_with_content
    try:
        body = await request.json()
    except Exception:
        body = {}

    sku_code = body.get("sku_code", "")
    channel = body.get("channel", "")
    if not sku_code or not channel:
        raise HTTPException(status_code=400, detail="sku_code 和 channel 为必填项")

    try:
        result = await create_listing_with_content(
            sku_code=sku_code,
            channel=channel,
            persona_id=body.get("persona_id", ""),
            humanize_level=float(body.get("humanize_level", 0.5)),
            price_cents=int(float(body.get("price_yuan", 0)) * 100) if body.get("price_yuan") else 0,
        )
        return result
    except Exception as exc:
        log.error("一键创建上架失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/v4/listings/{listing_id}/status")
async def v4_update_listing_status(listing_id: int, request: Request):
    """更新上架状态（active/paused/sold_out/removed）。"""
    from empire.arbitrage.listing_manager import update_listing_status
    try:
        body = await request.json()
    except Exception:
        body = {}

    status = body.get("status", "")
    if not status:
        raise HTTPException(status_code=400, detail="status 为必填项")

    try:
        listing = await update_listing_status(
            listing_id, status, remark=body.get("remark", ""))
        if not listing:
            raise HTTPException(status_code=404, detail="上架记录不存在")
        return {"success": True, "listing_id": listing.id, "status": listing.status}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as exc:
        log.error("更新上架状态失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


# ======================================================================
# V4.0 选品套利引擎 API
# ======================================================================

@store_app.post("/api/v4/arbitrage/check-profit")
async def v4_check_profit(request: Request):
    """毛利判定：检查商品是否满足毛利要求。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    cost_price = body.get("cost_price", 0)
    selling_price = body.get("selling_price", 0)
    if cost_price <= 0 or selling_price <= 0:
        raise HTTPException(status_code=400, detail="cost_price 和 selling_price 必须大于 0")

    # 支持元或分：如果 > 1000 认为是分，否则认为是元
    cost_cents = int(cost_price) if cost_price > 1000 else int(cost_price * 100)
    selling_cents = int(selling_price) if selling_price > 1000 else int(selling_price * 100)

    from empire.arbitrage.product_arbitrage_engine import check_profitability
    try:
        result = await check_profitability(cost_cents, selling_cents)
        return {"success": True, **result}
    except Exception as exc:
        log.error("毛利检查失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/v4/arbitrage/estimate-turnover")
async def v4_estimate_turnover(request: Request):
    """周转估算：估算商品周转天数。"""
    try:
        body = await request.json()
    except Exception:
        body = {}

    sku_code = body.get("sku_code")
    category = body.get("category", "")
    selling_price = body.get("selling_price", 0)
    demand_score = body.get("demand_score", 0.5)

    selling_cents = int(selling_price) if selling_price > 1000 else int(selling_price * 100)

    from empire.arbitrage.product_arbitrage_engine import estimate_turnover
    try:
        result = await estimate_turnover(
            sku_code=sku_code,
            category=category,
            selling_price_cents=selling_cents,
            market_demand_score=demand_score,
        )
        return {"success": True, **result}
    except Exception as exc:
        log.error("周转估算失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/v4/arbitrage/check-trial-limit")
async def v4_check_trial_limit(request: Request):
    """试错上限检查。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    cost_price = body.get("cost_price", 0)
    quantity = body.get("quantity", 0)
    sku_code = body.get("sku_code")

    cost_cents = int(cost_price) if cost_price > 1000 else int(cost_price * 100)

    from empire.arbitrage.product_arbitrage_engine import check_trial_limit
    try:
        result = await check_trial_limit(cost_cents, quantity, sku_code=sku_code)
        return {"success": True, **result}
    except Exception as exc:
        log.error("试错上限检查失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/v4/arbitrage/score")
async def v4_score_product(request: Request):
    """选品综合评分。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    product_name = body.get("product_name", "")
    cost_price = body.get("cost_price", 0)
    selling_price = body.get("selling_price", 0)
    category = body.get("category", "")
    demand_score = body.get("demand_score", 0.5)
    sku_code = body.get("sku_code")

    if cost_price <= 0 or selling_price <= 0:
        raise HTTPException(status_code=400, detail="cost_price 和 selling_price 必须大于 0")

    cost_cents = int(cost_price) if cost_price > 1000 else int(cost_price * 100)
    selling_cents = int(selling_price) if selling_price > 1000 else int(selling_price * 100)

    from empire.arbitrage.product_arbitrage_engine import score_product
    try:
        result = await score_product(
            cost_price_cents=cost_cents,
            selling_price_cents=selling_cents,
            category=category,
            market_demand_score=demand_score,
            sku_code=sku_code,
        )
        return {"success": True, **result}
    except Exception as exc:
        log.error("选品评分失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/v4/arbitrage/decision")
async def v4_arbitrage_decision(request: Request):
    """选品套利决策：一站式判断能不能做、做多少。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    product_name = body.get("product_name", "")
    cost_price = body.get("cost_price", 0)
    selling_price = body.get("selling_price", 0)
    category = body.get("category", "")
    demand_score = body.get("demand_score", 0.5)
    sku_code = body.get("sku_code")

    if not product_name:
        raise HTTPException(status_code=400, detail="product_name 为必填项")
    if cost_price <= 0 or selling_price <= 0:
        raise HTTPException(status_code=400, detail="cost_price 和 selling_price 必须大于 0")

    cost_cents = int(cost_price) if cost_price > 1000 else int(cost_price * 100)
    selling_cents = int(selling_price) if selling_price > 1000 else int(selling_price * 100)

    from empire.arbitrage.product_arbitrage_engine import arbitrage_decision
    try:
        result = await arbitrage_decision(
            product_name=product_name,
            cost_price_cents=cost_cents,
            selling_price_cents=selling_cents,
            category=category,
            market_demand_score=demand_score,
            sku_code=sku_code,
        )
        return {"success": True, **result}
    except Exception as exc:
        log.error("选品决策失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/v4/inventory/clearance/run")
async def v4_run_clearance():
    """执行清仓止损检查（21天降价/35天清仓）。"""
    from empire.arbitrage.product_arbitrage_engine import run_clearance_check
    try:
        result = await run_clearance_check()
        return {"success": True, **result}
    except Exception as exc:
        log.error("清仓检查失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


# ======================================================================
# V4.0 Phase B: 人设引擎 API (Persona Engine)
# ======================================================================

@store_app.get("/api/v4/personas")
async def v4_list_personas(
    status: str = "",
    category: str = "",
    platform: str = "",
    limit: int = 50,
    offset: int = 0,
):
    """列出人设卡片列表。"""
    from empire.arbitrage.persona_engine import list_personas, PersonaStatus
    try:
        status_enum = PersonaStatus(status) if status else None
        personas = await list_personas(
            status=status_enum,
            category=category if category else None,
            platform=platform if platform else None,
            limit=limit,
            offset=offset,
        )
        result = []
        for p in personas:
            result.append({
                "id": p.id,
                "persona_id": p.persona_id,
                "name": p.name,
                "tone": p.tone.value if hasattr(p.tone, 'value') else str(p.tone),
                "status": p.status.value if hasattr(p.status, 'value') else str(p.status),
                "is_default": p.is_default,
                "categories": p.categories,
                "platforms": p.platforms,
                "use_count": p.use_count,
                "emoji_frequency": p.emoji_frequency,
                "created_at": p.created_at.isoformat() if p.created_at else None,
            })
        return {"success": True, "personas": result, "total": len(result)}
    except Exception as exc:
        log.error("获取人设列表失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.get("/api/v4/personas/{persona_id}")
async def v4_get_persona(persona_id: str):
    """获取人设卡片详情。"""
    from empire.arbitrage.persona_engine import get_persona
    try:
        persona = await get_persona(persona_id)
        if not persona:
            raise HTTPException(status_code=404, detail="人设不存在")
        return {
            "success": True,
            "persona": {
                "id": persona.id,
                "persona_id": persona.persona_id,
                "name": persona.name,
                "avatar_style": persona.avatar_style,
                "age_range": persona.age_range,
                "gender": persona.gender,
                "location": persona.location,
                "tone": persona.tone.value if hasattr(persona.tone, 'value') else str(persona.tone),
                "catchphrases": persona.catchphrases,
                "interests": persona.interests,
                "personality_traits": persona.personality_traits,
                "backstory": persona.backstory,
                "selling_style": persona.selling_style,
                "emoji_frequency": persona.emoji_frequency,
                "sentence_length": persona.sentence_length,
                "formality_level": persona.formality_level,
                "categories": persona.categories,
                "platforms": persona.platforms,
                "status": persona.status.value if hasattr(persona.status, 'value') else str(persona.status),
                "is_default": persona.is_default,
                "use_count": persona.use_count,
                "avg_conversion_rate": persona.avg_conversion_rate,
                "extra": persona.extra,
                "created_at": persona.created_at.isoformat() if persona.created_at else None,
            }
        }
    except HTTPException:
        raise
    except Exception as exc:
        log.error("获取人设详情失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/v4/personas")
async def v4_create_persona(request: Request):
    """创建人设卡片。"""
    from empire.arbitrage.persona_engine import create_persona, PersonaTone
    try:
        body = await request.json()
    except Exception:
        body = {}

    name = body.get("name", "")
    if not name:
        raise HTTPException(status_code=400, detail="name 为必填项")

    tone_str = body.get("tone", "casual")
    try:
        tone = PersonaTone(tone_str)
    except ValueError:
        tone = PersonaTone.CASUAL

    persona = await create_persona(
        name=name,
        tone=tone,
        categories=body.get("categories", []),
        platforms=body.get("platforms", []),
        backstory=body.get("backstory", ""),
        selling_style=body.get("selling_style", ""),
        catchphrases=body.get("catchphrases", []),
        interests=body.get("interests", []),
        personality_traits=body.get("personality_traits", []),
        emoji_frequency=body.get("emoji_frequency", 0.3),
        sentence_length=body.get("sentence_length", "medium"),
        formality_level=body.get("formality_level", 0.3),
        age_range=body.get("age_range", ""),
        gender=body.get("gender", ""),
        location=body.get("location", ""),
        avatar_style=body.get("avatar_style", ""),
        is_default=body.get("is_default", False),
        extra=body.get("extra", {}),
    )

    return {"success": True, "persona_id": persona.persona_id, "name": persona.name}


@store_app.post("/api/v4/personas/seed")
async def v4_seed_presets():
    """初始化预设人设卡片。"""
    from empire.arbitrage.persona_engine import seed_preset_personas
    try:
        count = await seed_preset_personas()
        return {"success": True, "created_count": count}
    except Exception as exc:
        log.error("初始化预设人设失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/v4/personas/match")
async def v4_match_persona(request: Request):
    """为商品匹配最合适的人设。"""
    from empire.arbitrage.persona_engine import match_persona_for_product
    try:
        body = await request.json()
    except Exception:
        body = {}

    category = body.get("category", "")
    platform = body.get("platform", "xianyu")

    persona = await match_persona_for_product(
        category=category,
        platform=platform,
    )

    if not persona:
        return {"success": True, "matched": False, "persona": None}

    return {
        "success": True,
        "matched": True,
        "persona": {
            "persona_id": persona.persona_id,
            "name": persona.name,
            "tone": persona.tone.value if hasattr(persona.tone, 'value') else str(persona.tone),
        }
    }


# ======================================================================
# V4.0 Phase B: 内容工厂 API (Content Factory)
# ======================================================================

@store_app.post("/api/v4/content/generate")
async def v4_generate_content(request: Request):
    """生成人设化内容（单平台）。"""
    from empire.arbitrage.content_factory import (
        generate_platform_content,
        ContentGenerationRequest,
    )
    try:
        body = await request.json()
    except Exception:
        body = {}

    product_name = body.get("product_name", "")
    if not product_name:
        raise HTTPException(status_code=400, detail="product_name 为必填项")

    price_yuan = body.get("price_yuan", 0)
    if price_yuan <= 0:
        raise HTTPException(status_code=400, detail="price_yuan 必须大于0")

    request_obj = ContentGenerationRequest(
        product_name=product_name,
        price_yuan=float(price_yuan),
        category=body.get("category", ""),
        condition=body.get("condition", "99新"),
        brand=body.get("brand", ""),
        platform=body.get("platform", "xianyu"),
        persona_id=body.get("persona_id"),
        humanize_level=body.get("humanize_level", 0.5),
        variant_count=body.get("variant_count", 1),
    )

    contents = await generate_platform_content(request_obj)

    result = []
    for c in contents:
        result.append({
            "variant_id": c.variant_id,
            "platform": c.platform,
            "title": c.title,
            "content": c.content,
            "tags": c.tags,
            "persona_id": c.persona_id,
            "persona_name": c.persona_name,
            "human_score": c.human_score,
        })

    return {"success": True, "contents": result}


@store_app.post("/api/v4/content/generate-multi")
async def v4_generate_multiplatform(request: Request):
    """批量生成多平台内容。"""
    from empire.arbitrage.content_factory import generate_multiplatform_content
    try:
        body = await request.json()
    except Exception:
        body = {}

    product_name = body.get("product_name", "")
    if not product_name:
        raise HTTPException(status_code=400, detail="product_name 为必填项")

    price_yuan = body.get("price_yuan", 0)
    if price_yuan <= 0:
        raise HTTPException(status_code=400, detail="price_yuan 必须大于0")

    results = await generate_multiplatform_content(
        product_name=product_name,
        price_yuan=float(price_yuan),
        category=body.get("category", ""),
        condition=body.get("condition", "99新"),
        brand=body.get("brand", ""),
        platforms=body.get("platforms"),
        persona_id=body.get("persona_id"),
        humanize_level=body.get("humanize_level", 0.5),
    )

    return {"success": True, "platforms": results}


@store_app.post("/api/v4/content/ab-variants")
async def v4_generate_ab_variants(request: Request):
    """生成 A/B 测试用的多版本内容。"""
    from empire.arbitrage.content_factory import generate_ab_variants
    try:
        body = await request.json()
    except Exception:
        body = {}

    product_name = body.get("product_name", "")
    if not product_name:
        raise HTTPException(status_code=400, detail="product_name 为必填项")

    price_yuan = body.get("price_yuan", 0)
    if price_yuan <= 0:
        raise HTTPException(status_code=400, detail="price_yuan 必须大于0")

    variants = await generate_ab_variants(
        product_name=product_name,
        price_yuan=float(price_yuan),
        category=body.get("category", ""),
        condition=body.get("condition", "99新"),
        platform=body.get("platform", "xianyu"),
        variant_count=body.get("variant_count", 3),
    )

    return {"success": True, "variants": variants}


@store_app.post("/api/v4/content/evaluate-human")
async def v4_evaluate_human_likeness(request: Request):
    """评估文案的人味程度。"""
    from empire.arbitrage.persona_engine import evaluate_human_likeness
    try:
        body = await request.json()
    except Exception:
        body = {}

    text = body.get("text", "")
    if not text:
        raise HTTPException(status_code=400, detail="text 为必填项")

    result = evaluate_human_likeness(text)
    return {"success": True, **result}


# ======================================================================
# V5.0 护城河模块 API (Moat Module)
# ======================================================================

# --- Decision Loop API ---

@store_app.get("/api/v5/loops")
async def v5_list_loops(
    status: str = "",
    limit: int = 50,
    offset: int = 0,
):
    """列出决策闭环列表。"""
    from empire.moat import list_loops
    try:
        loops, total = await list_loops(status=status, limit=limit, offset=offset)
        loop_list = []
        for loop in loops:
            loop_list.append({
                "id": loop.id,
                "loop_id": loop.loop_id,
                "status": loop.status,
                "pain_signal": loop.pain_signal,
                "decision": loop.decision,
                "result": loop.result,
                "product_id": loop.product_id,
                "cluster_id": loop.cluster_id,
                "detected_at": loop.detected_at.isoformat() if loop.detected_at else None,
                "decided_at": loop.decided_at.isoformat() if loop.decided_at else None,
                "build_started_at": loop.build_started_at.isoformat() if loop.build_started_at else None,
                "build_completed_at": loop.build_completed_at.isoformat() if loop.build_completed_at else None,
                "listed_at": loop.listed_at.isoformat() if loop.listed_at else None,
                "first_order_at": loop.first_order_at.isoformat() if loop.first_order_at else None,
                "completed_at": loop.completed_at.isoformat() if loop.completed_at else None,
                "created_at": loop.created_at.isoformat() if loop.created_at else None,
            })
        return {"success": True, "loops": loop_list, "total": total, "limit": limit, "offset": offset}
    except Exception as exc:
        log.error("获取闭环列表失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.get("/api/v5/loops/{loop_id}")
async def v5_get_loop(loop_id: str):
    """获取单个决策闭环详情。"""
    from empire.moat import get_loop_by_id
    try:
        loop = await get_loop_by_id(loop_id)
        if not loop:
            raise HTTPException(status_code=404, detail="闭环不存在")
        return {
            "success": True,
            "loop": {
                "id": loop.id,
                "loop_id": loop.loop_id,
                "status": loop.status,
                "pain_signal": loop.pain_signal,
                "decision": loop.decision,
                "execution": loop.execution,
                "result": loop.result,
                "product_id": loop.product_id,
                "cluster_id": loop.cluster_id,
                "detected_at": loop.detected_at.isoformat() if loop.detected_at else None,
                "decided_at": loop.decided_at.isoformat() if loop.decided_at else None,
                "build_started_at": loop.build_started_at.isoformat() if loop.build_started_at else None,
                "build_completed_at": loop.build_completed_at.isoformat() if loop.build_completed_at else None,
                "listed_at": loop.listed_at.isoformat() if loop.listed_at else None,
                "first_order_at": loop.first_order_at.isoformat() if loop.first_order_at else None,
                "completed_at": loop.completed_at.isoformat() if loop.completed_at else None,
            }
        }
    except HTTPException:
        raise
    except Exception as exc:
        log.error("获取闭环详情失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


# --- Cycle Time / Speed Monitoring API ---

@store_app.get("/api/v5/cycle-time/stats")
async def v5_cycle_time_stats(days: int = 30):
    """获取闭环速度整体统计。"""
    from empire.moat import get_cycle_time_stats
    try:
        stats = await get_cycle_time_stats(days=days)
        return {"success": True, "stats": stats}
    except Exception as exc:
        log.error("获取闭环速度统计失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.get("/api/v5/cycle-time/bottleneck")
async def v5_cycle_time_bottleneck(days: int = 14):
    """获取瓶颈分析报告。"""
    from empire.moat import get_bottleneck_analysis
    try:
        report = await get_bottleneck_analysis(days=days)
        return {"success": True, "report": report}
    except Exception as exc:
        log.error("获取瓶颈分析失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.get("/api/v5/cycle-time/loop/{loop_id}")
async def v5_loop_timeline(loop_id: str):
    """获取单个闭环的时间线分析。"""
    from empire.moat import get_loop_timeline
    try:
        timeline = await get_loop_timeline(loop_id)
        return {"success": True, "timeline": timeline}
    except Exception as exc:
        log.error("获取闭环时间线失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.get("/api/v5/cycle-time/trend")
async def v5_cycle_time_trend(days: int = 30):
    """获取闭环速度趋势。"""
    from empire.moat.cycle_time import CycleTimeAnalyzer
    try:
        analyzer = CycleTimeAnalyzer()
        trend = await analyzer.get_speed_trend(days=days)
        return {"success": True, "trend": trend}
    except Exception as exc:
        log.error("获取速度趋势失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


# --- Customer Feedback API ---

@store_app.get("/api/v5/feedback")
async def v5_list_feedback(
    status: str = "",
    limit: int = 50,
    offset: int = 0,
):
    """列出客户反馈。"""
    from sqlalchemy import select, desc
    from empire.common.db import CustomerFeedback, SessionLocal
    try:
        async with SessionLocal() as session:
            query = select(CustomerFeedback)
            if status:
                query = query.where(CustomerFeedback.status == status)
            count_q = select(CustomerFeedback.id).select_from(query.subquery())
            total = len((await session.execute(count_q)).scalars().all())
            query = query.order_by(desc(CustomerFeedback.created_at)).limit(limit).offset(offset)
            result = await session.execute(query)
            items = result.scalars().all()
            feedback_list = []
            for fb in items:
                feedback_list.append({
                    "id": fb.id,
                    "order_id": fb.order_id,
                    "product_id": fb.product_id,
                    "loop_id": fb.loop_id,
                    "customer_email": fb.customer_email,
                    "status": fb.status,
                    "rating": fb.rating,
                    "nps_score": fb.nps_score,
                    "positive_points": fb.positive_points,
                    "negative_points": fb.negative_points,
                    "suggestions": fb.suggestions,
                    "testimonial_text": fb.testimonial_text,
                    "consent_public": fb.consent_public,
                    "sent_at": fb.sent_at.isoformat() if fb.sent_at else None,
                    "received_at": fb.received_at.isoformat() if fb.received_at else None,
                    "created_at": fb.created_at.isoformat() if fb.created_at else None,
                })
            return {"success": True, "feedback": feedback_list, "total": total}
    except Exception as exc:
        log.error("获取反馈列表失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/v5/feedback/submit")
async def v5_submit_feedback(request: Request):
    """客户提交反馈（公开端点，用于反馈链接）。"""
    try:
        body = await request.json()
    except Exception:
        body = {}

    feedback_id = body.get("feedback_id")
    rating = body.get("rating", 0)
    nps_score = body.get("nps_score", 0)
    positive_points = body.get("positive_points", "")
    negative_points = body.get("negative_points", "")
    suggestions = body.get("suggestions", "")
    testimonial_text = body.get("testimonial_text", "")
    consent_public = body.get("consent_public", False)

    if not feedback_id:
        raise HTTPException(status_code=400, detail="feedback_id 为必填项")

    from sqlalchemy import select
    from empire.common.db import CustomerFeedback, FeedbackStatus, SessionLocal
    from datetime import datetime, timezone

    try:
        async with SessionLocal() as session:
            result = await session.execute(
                select(CustomerFeedback).where(CustomerFeedback.id == int(feedback_id))
            )
            fb = result.scalars().first()
            if not fb:
                raise HTTPException(status_code=404, detail="反馈记录不存在")

            fb.rating = int(rating)
            fb.nps_score = int(nps_score)
            fb.positive_points = positive_points
            fb.negative_points = negative_points
            fb.suggestions = suggestions
            fb.testimonial_text = testimonial_text
            fb.consent_public = bool(consent_public)
            fb.status = FeedbackStatus.RECEIVED.value
            fb.received_at = datetime.now(timezone.utc)

            await session.commit()
            log.info("客户反馈已提交: feedback_id=%s, rating=%d", feedback_id, rating)
            return {"success": True, "message": "感谢您的反馈！"}
    except HTTPException:
        raise
    except Exception as exc:
        log.error("提交反馈失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.get("/api/v5/dashboard")
async def v5_moat_dashboard():
    """V5.0 护城河仪表盘汇总数据。"""
    try:
        from empire.moat import list_loops, get_cycle_time_stats, get_bottleneck_analysis
        from sqlalchemy import select, func, desc
        from empire.common.db import (
            CustomerFeedback, FeedbackStatus, SessionLocal,
            DecisionLoop, DecisionLoopStatus,
        )

        # 闭环统计
        loops, total_loops = await list_loops(limit=10)

        # 速度统计
        speed_stats = await get_cycle_time_stats(days=30)

        # 瓶颈分析
        bottleneck = await get_bottleneck_analysis(days=14)

        # 状态分布 + 总收入
        async with SessionLocal() as session:
            # 状态分布
            status_result = await session.execute(
                select(DecisionLoop.status, func.count(DecisionLoop.id))
                .group_by(DecisionLoop.status)
                .order_by(desc(func.count(DecisionLoop.id)))
            )
            status_distribution = [
                {"status": s, "count": c}
                for s, c in status_result.all()
            ]

            # 总收入（所有闭环的 result.revenue_total 之和）
            # 简化：直接从订单表算总收入
            from empire.common.db import Order, OrderStatus
            total_revenue = await session.scalar(
                select(func.coalesce(func.sum(Order.amount), 0)).where(
                    Order.status == OrderStatus.DELIVERED
                )
            ) or 0

            # 进行中的闭环数（building + listed + first_order + marketing）
            active_statuses = [
                DecisionLoopStatus.BUILDING.value,
                DecisionLoopStatus.LISTED.value,
                DecisionLoopStatus.FIRST_ORDER.value,
                DecisionLoopStatus.MARKETING.value,
            ]
            active_loops = await session.scalar(
                select(func.count(DecisionLoop.id)).where(
                    DecisionLoop.status.in_(active_statuses)
                )
            ) or 0

            # 反馈统计
            total_feedback = await session.scalar(
                select(func.count(CustomerFeedback.id))
            ) or 0
            received_feedback = await session.scalar(
                select(func.count(CustomerFeedback.id)).where(
                    CustomerFeedback.status == FeedbackStatus.RECEIVED.value
                )
            ) or 0
            avg_rating = await session.scalar(
                select(func.avg(CustomerFeedback.rating)).where(
                    CustomerFeedback.rating > 0
                )
            ) or 0

            # 收入趋势（近7天，按天）
            from datetime import datetime, timezone, timedelta
            seven_days_ago = datetime.now(timezone.utc) - timedelta(days=7)
            revenue_trend_result = await session.execute(
                select(
                    func.date(Order.delivered_at).label("day"),
                    func.coalesce(func.sum(Order.amount), 0).label("revenue")
                ).where(
                    Order.status == OrderStatus.DELIVERED,
                    Order.delivered_at >= seven_days_ago,
                ).group_by(
                    func.date(Order.delivered_at)
                ).order_by("day")
            )
            revenue_trend = [
                {"day": str(r.day), "revenue": r.revenue}
                for r in revenue_trend_result.all()
            ]

            # 知识库统计
            from empire.common.db import KnowledgeCase, CaseStatus
            total_cases = await session.scalar(
                select(func.count(KnowledgeCase.id))
            ) or 0
            verified_cases = await session.scalar(
                select(func.count(KnowledgeCase.id)).where(
                    KnowledgeCase.status == CaseStatus.VERIFIED.value
                )
            ) or 0
            avg_quality = await session.scalar(
                func.avg(KnowledgeCase.quality_score)
            ) or 0

            # 信任资产统计
            from empire.common.db import TrustAsset, TrustAssetType, TrustAssetStatus
            total_ta = await session.scalar(
                select(func.count(TrustAsset.id))
            ) or 0
            approved_ta = await session.scalar(
                select(func.count(TrustAsset.id)).where(
                    TrustAsset.status == TrustAssetStatus.APPROVED.value
                )
            ) or 0
            testimonial_ta = await session.scalar(
                select(func.count(TrustAsset.id)).where(
                    TrustAsset.asset_type == TrustAssetType.TESTIMONIAL.value
                )
            ) or 0
            casestudy_ta = await session.scalar(
                select(func.count(TrustAsset.id)).where(
                    TrustAsset.asset_type == TrustAssetType.CASE_STUDY.value
                )
            ) or 0
            socialproof_ta = await session.scalar(
                select(func.count(TrustAsset.id)).where(
                    TrustAsset.asset_type == TrustAssetType.SOCIAL_PROOF.value
                )
            ) or 0

        return {
            "success": True,
            "overview": {
                "total_loops": total_loops,
                "active_loops": active_loops,
                "total_revenue": total_revenue,
                "total_revenue_human": f"¥{total_revenue / 100:.2f}",
                "total_feedback": total_feedback,
                "received_feedback": received_feedback,
                "avg_rating": round(float(avg_rating), 1) if avg_rating else 0,
                "avg_cycle_time": speed_stats.get("avg_total_cycle_time_human", "暂无数据"),
                "bottleneck_stage": bottleneck.get("top_3_bottlenecks", [{}])[0].get("stage_name", "暂无数据") if bottleneck.get("top_3_bottlenecks") else "暂无数据",
                "status_distribution": status_distribution,
                "revenue_trend": revenue_trend,
            },
            "recent_loops": [
                {
                    "loop_id": l.loop_id,
                    "status": l.status,
                    "pain_summary": (l.pain_signal or {}).get("analyzed_summary", "")[:80],
                    "created_at": l.created_at.isoformat() if l.created_at else None,
                    "revenue": (l.result or {}).get("revenue_total", 0),
                }
                for l in loops
            ],
            "speed_stats": speed_stats,
            "bottleneck": bottleneck,
            "knowledge_stats": {
                "total_cases": total_cases,
                "verified_cases": verified_cases,
                "avg_quality_score": round(avg_quality, 1),
            },
            "trust_stats": {
                "total_assets": total_ta,
                "approved_assets": approved_ta,
                "testimonial_count": testimonial_ta,
                "case_study_count": casestudy_ta,
                "social_proof_count": socialproof_ta,
            },
        }
    except Exception as exc:
        log.error("获取护城河仪表盘失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


# --- Knowledge Base API ---

@store_app.get("/api/v5/knowledge/cases")
async def v5_list_knowledge_cases(
    status: str = "",
    limit: int = 20,
    offset: int = 0,
):
    """列出知识案例。"""
    from empire.moat import list_cases
    try:
        cases, total = await list_cases(status=status, limit=limit, offset=offset)
        case_list = []
        for c in cases:
            case_list.append({
                "case_id": c.case_id,
                "scenario": c.scenario,
                "outcome": c.outcome,
                "quality_score": c.quality_score,
                "status": c.status,
                "loop_id": c.loop_id,
                "product_id": c.product_id,
                "created_at": c.created_at.isoformat() if c.created_at else None,
            })
        return {"success": True, "cases": case_list, "total": total, "limit": limit, "offset": offset}
    except Exception as exc:
        log.error("获取知识案例列表失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.get("/api/v5/knowledge/search")
async def v5_search_knowledge(
    q: str = "",
    limit: int = 5,
):
    """搜索相似案例。"""
    from empire.moat import search_similar_cases
    try:
        results = await search_similar_cases(q, limit=limit)
        return {"success": True, "results": results, "query": q}
    except Exception as exc:
        log.error("知识搜索失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.get("/api/v5/knowledge/confidence")
async def v5_decision_confidence(
    pain: str = "",
    product_type: str = "",
    category: str = "",
):
    """计算决策置信度（基于相似案例）。"""
    from empire.moat import calculate_decision_confidence
    try:
        result = await calculate_decision_confidence(
            pain_summary=pain,
            product_type=product_type,
            category=category,
        )
        return {"success": True, **result}
    except Exception as exc:
        log.error("计算决策置信度失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.get("/api/v5/knowledge/cases/{case_id}")
async def v5_get_case(case_id: str):
    """获取单个案例详情。"""
    from empire.moat import get_case
    try:
        case = await get_case(case_id)
        if not case:
            return {"success": False, "error": "案例不存在"}
        return {
            "success": True,
            "case": {
                "case_id": case.case_id,
                "scenario": case.scenario,
                "decision": case.decision,
                "outcome": case.outcome,
                "quality_score": case.quality_score,
                "status": case.status,
                "loop_id": case.loop_id,
                "product_id": case.product_id,
                "case_text": case.case_text,
                "created_at": case.created_at.isoformat() if case.created_at else None,
            }
        }
    except Exception as exc:
        log.error("获取案例详情失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


# --- Trust Assets API ---

@store_app.get("/api/v5/trust-assets")
async def v5_list_trust_assets(
    asset_type: str = "",
    status: str = "",
    product_id: int = 0,
    limit: int = 20,
    offset: int = 0,
):
    """列出信任资产。"""
    from empire.moat import list_trust_assets
    try:
        assets, total = await list_trust_assets(
            asset_type=asset_type,
            status=status,
            product_id=product_id if product_id > 0 else None,
            limit=limit,
            offset=offset,
        )
        asset_list = []
        for a in assets:
            asset_list.append({
                "asset_id": a.asset_id,
                "asset_type": a.asset_type,
                "title": a.title,
                "content": a.content[:200] + "..." if len(a.content) > 200 else a.content,
                "author_name": a.author_name,
                "rating": a.rating,
                "product_id": a.product_id,
                "loop_id": a.loop_id,
                "source": a.source,
                "status": a.status,
                "is_public": a.is_public,
                "use_count": a.use_count,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            })
        return {"success": True, "assets": asset_list, "total": total, "limit": limit, "offset": offset}
    except Exception as exc:
        log.error("获取信任资产列表失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.get("/api/v5/trust-assets/stats")
async def v5_trust_asset_stats():
    """信任资产统计。"""
    from sqlalchemy import select, func
    from empire.common.db import TrustAsset, TrustAssetType, TrustAssetStatus, SessionLocal
    try:
        async with SessionLocal() as session:
            total = await session.scalar(select(func.count(TrustAsset.id))) or 0
            approved = await session.scalar(
                select(func.count(TrustAsset.id)).where(
                    TrustAsset.status == TrustAssetStatus.APPROVED.value
                )
            ) or 0
            testimonial_count = await session.scalar(
                select(func.count(TrustAsset.id)).where(
                    TrustAsset.asset_type == TrustAssetType.TESTIMONIAL.value
                )
            ) or 0
            case_study_count = await session.scalar(
                select(func.count(TrustAsset.id)).where(
                    TrustAsset.asset_type == TrustAssetType.CASE_STUDY.value
                )
            ) or 0
            social_proof_count = await session.scalar(
                select(func.count(TrustAsset.id)).where(
                    TrustAsset.asset_type == TrustAssetType.SOCIAL_PROOF.value
                )
            ) or 0

        return {
            "success": True,
            "total": total,
            "approved": approved,
            "testimonial_count": testimonial_count,
            "case_study_count": case_study_count,
            "social_proof_count": social_proof_count,
        }
    except Exception as exc:
        log.error("获取信任资产统计失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


@store_app.post("/api/v5/trust-assets/{asset_id}/approve")
async def v5_approve_trust_asset(asset_id: str):
    """批准信任资产。"""
    from empire.moat import approve_asset
    try:
        ok = await approve_asset(asset_id)
        return {"success": ok, "message": "已批准" if ok else "操作失败"}
    except Exception as exc:
        log.error("批准信任资产失败: %s", exc, exc_info=True)
        return {"success": False, "error": str(exc)}


# --- Moat Dashboard Page ---

@store_app.get("/moat", response_class=HTMLResponse)
async def moat_dashboard_page():
    """V5.0 护城河监控仪表盘页面。"""
    from pathlib import Path
    html_path = Path("empire/frontend/moat.html")
    if not html_path.exists():
        raise HTTPException(status_code=404, detail="仪表盘页面不存在")
    return HTMLResponse(content=html_path.read_text(encoding="utf-8"))


# --- Customer Feedback Page (public) ---

@store_app.get("/feedback/{feedback_id}", response_class=HTMLResponse)
async def feedback_page(feedback_id: int):
    """客户反馈页面（公开访问，带 feedback_id 的链接）。"""
    from pathlib import Path
    html_path = Path("empire/frontend/feedback.html")
    if not html_path.exists():
        raise HTTPException(status_code=404, detail="页面不存在")
    return HTMLResponse(content=html_path.read_text(encoding="utf-8"))


# --- Content Factory Demo Page ---

@store_app.get("/content-demo", response_class=HTMLResponse)
async def content_demo_page():
    """内容工厂演示页面 — 人设化内容多平台展示。"""
    from pathlib import Path
    html_path = Path("empire/frontend/content-demo.html")
    if not html_path.exists():
        raise HTTPException(status_code=404, detail="页面不存在")
    return HTMLResponse(content=html_path.read_text(encoding="utf-8"))


# --- Physical Products Page (multi-language) ---

@store_app.get("/products", response_class=HTMLResponse)
async def physical_products_page():
    """实物商品展示页面 — 支持中文/英文/阿拉伯语切换。"""
    from pathlib import Path
    html_path = Path("empire/frontend/products.html")
    if not html_path.exists():
        raise HTTPException(status_code=404, detail="页面不存在")
    return HTMLResponse(content=html_path.read_text(encoding="utf-8"))


# ======================================================================
# Industry Report API (Phase 3: 行业研报产品)
# ======================================================================

_report_tasks: dict[str, dict] = {}  # 内存中的任务状态 {task_id: {...}}


@store_app.post("/api/reports/generate")
async def generate_report_api(request: Request):
    """生成行业研报（异步任务）。"""
    import uuid
    from empire.factory.report_generator import generate_industry_report

    try:
        body = await request.json()
    except Exception:
        body = {}

    topic = body.get("topic", "").strip()
    industry = body.get("industry", "").strip() or topic

    if not topic:
        return {"success": False, "error": "请输入研报主题"}

    task_id = str(uuid.uuid4())[:8]
    _report_tasks[task_id] = {
        "task_id": task_id,
        "topic": topic,
        "industry": industry,
        "status": "running",
        "progress": 0,
        "message": "正在启动...",
        "result": None,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    # 后台运行生成任务
    async def _run_report():
        try:
            _report_tasks[task_id]["message"] = "正在采集资料..."
            _report_tasks[task_id]["progress"] = 10
            result = await generate_industry_report(topic=topic, industry=industry)
            _report_tasks[task_id]["status"] = "completed" if result.get("success") else "failed"
            _report_tasks[task_id]["progress"] = 100
            _report_tasks[task_id]["result"] = result
            _report_tasks[task_id]["message"] = "生成完成" if result.get("success") else result.get("error", "生成失败")
        except Exception as e:
            _report_tasks[task_id]["status"] = "failed"
            _report_tasks[task_id]["message"] = str(e)
            log.error("Report task %s failed: %s", task_id, e, exc_info=True)

    import asyncio as _asyncio
    _asyncio.create_task(_run_report())

    return {"success": True, "task_id": task_id, "topic": topic}


@store_app.get("/api/reports/tasks/{task_id}")
async def get_report_task_api(task_id: str):
    """获取研报生成任务状态。"""
    task = _report_tasks.get(task_id)
    if not task:
        return {"success": False, "error": "任务不存在"}
    return {"success": True, "task": task}


@store_app.get("/api/reports/tasks")
async def list_report_tasks_api(limit: int = 20):
    """获取研报生成任务列表。"""
    tasks = sorted(
        _report_tasks.values(),
        key=lambda t: t.get("created_at", ""),
        reverse=True,
    )[:limit]
    return {"success": True, "tasks": tasks}


@store_app.get("/api/reports/products")
async def list_report_products_api():
    """获取所有研报类产品。"""
    async with SessionLocal() as session:
        from empire.common.db import ProductType
        stmt = (
            select(Product)
            .where(Product.product_type == ProductType.INDUSTRY_REPORT)
            .order_by(Product.created_at.desc())
            .limit(50)
        )
        result = await session.execute(stmt)
        products = result.scalars().all()

        data = []
        for p in products:
            data.append({
                "id": p.id,
                "name": p.name,
                "description": p.description or "",
                "price": p.price,
                "is_published": p.is_published,
                "enriched": p.enriched,
                "created_at": p.created_at.isoformat() if p.created_at else None,
            })
        return {"success": True, "products": data}


@store_app.post("/api/reports/products/{product_id}/publish")
async def publish_report_product_api(product_id: int):
    """上架研报产品。"""
    async with SessionLocal() as session:
        product = await session.get(Product, product_id)
        if not product:
            return {"success": False, "error": "产品不存在"}
        product.is_published = True
        await session.commit()
        return {"success": True}


@store_app.get("/reports", response_class=HTMLResponse)
async def reports_page():
    """研报管理页面。"""
    from pathlib import Path
    html_path = Path("empire/frontend/reports.html")
    if not html_path.exists():
        raise HTTPException(status_code=404, detail="页面不存在")
    return HTMLResponse(content=html_path.read_text(encoding="utf-8"))

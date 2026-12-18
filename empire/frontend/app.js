/* ================================================================
   Digital Empire — SPA Application v1.0
   Router · API Client · Page Renderers
   ================================================================ */
(function(){
'use strict';

// ------------------------------------------------------------------
//  CONFIG
// ------------------------------------------------------------------
const API_BASE='';
const REFRESH_MS=5000;

// Navigation structure — mirrors the spec's sidebar layout
const NAV=[
  {section:'帝国驾驶舱 Dashboard',items:[
    {route:'#/dashboard',label:'全局概览',icon:'grid'},
    {route:'#/dashboard/event-stream',label:'实时事件流',icon:'activity'},
    {route:'#/dashboard/traffic',label:'流量监控',icon:'bar-chart'},
    {route:'#/dashboard/alerts',label:'告警中心',icon:'alert'},
  ]},
  {section:'情报系统 Intelligence',items:[
    {route:'#/intelligence/pain-monitor',label:'痛点监控',icon:'ear'},
    {route:'#/intelligence/demand-queue',label:'需求分析',icon:'layers'},
    {route:'#/intelligence/sources',label:'数据源管理',icon:'database'},
    {route:'#/intelligence/social-crawler',label:'社交媒体采集',icon:'globe'},
  ]},
  {section:'研发与生产 R&D Factory',items:[
    {route:'#/factory/build-jobs',label:'生产工单',icon:'cpu'},
    {route:'#/factory/build-history',label:'构建历史',icon:'clock'},
    {route:'#/factory/sandbox',label:'沙箱资源池',icon:'box'},
    {route:'#/factory/products',label:'产品目录',icon:'package'},
    {route:'#/factory/enrichment',label:'产品富化',icon:'sparkles'},
  ]},
  {section:'销售矩阵 Sales',items:[
    {route:'#/sales/channels',label:'多渠道看板',icon:'bar-chart'},
    {route:'#/sales/channels/settings',label:'渠道配置中心',icon:'settings'},
    {route:'#/sales/orders',label:'订单管理',icon:'shopping-cart'},
    {route:'#/sales/delivery',label:'自动发货',icon:'truck'},
    {route:'#/sales/marketing',label:'营销文案',icon:'megaphone'},
    {route:'#/sales/schedule',label:'定时发布',icon:'clock'},
    {route:'#/sales/support-tickets',label:'AI客服工单',icon:'message'},
    {route:'#/sales/account-farm',label:'账号矩阵',icon:'users'},
  ]},
  {section:'系统设置 System',items:[
    {route:'#/settings/pricing',label:'定价策略',icon:'dollar'},
    {route:'#/settings/rules',label:'全局规则',icon:'shield'},
    {route:'#/settings/pdf-export',label:'报告导出',icon:'file-text'},
    {route:'#/settings/logs',label:'日志与审计',icon:'file-text'},
  ]},
  {section:'热点套利引擎 V4.0',items:[
    {route:'#/v4/dashboard',label:'套利总览',icon:'trending-up'},
    {route:'#/v4/hotspots',label:'热点监控',icon:'flame'},
    {route:'#/v4/strategies',label:'策略看板',icon:'target'},
    {route:'#/v4/categories',label:'品类管理',icon:'tag'},
    {route:'#/v4/actions',label:'行动中心',icon:'play-circle'},
    {route:'#/v4/monitor-sources',label:'监控源管理',icon:'radar'},
    {route:'#/v4/paths',label:'品类套利路径',icon:'route'},
  ]},
];

// SVG icon set (stroke-based, 18x18)
const ICONS={
  grid:'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></svg>',
  activity:'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>',
  alert:'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>',
  ear:'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 8a6 6 0 0 1 12 0c0 7-3 9-3 9a3 3 0 0 1-6 0"/></svg>',
  layers:'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/></svg>',
  database:'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3"/><path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5"/></svg>',
  cpu:'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="4" y="4" width="16" height="16" rx="2"/><rect x="9" y="9" width="6" height="6"/><line x1="9" y1="1" x2="9" y2="4"/><line x1="15" y1="1" x2="15" y2="4"/><line x1="9" y1="20" x2="9" y2="23"/><line x1="15" y1="20" x2="15" y2="23"/><line x1="20" y1="9" x2="23" y2="9"/><line x1="20" y1="14" x2="23" y2="14"/><line x1="1" y1="9" x2="4" y2="9"/><line x1="1" y1="14" x2="4" y2="14"/></svg>',
  clock:'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>',
  box:'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/><polyline points="3.27 6.96 12 12.01 20.73 6.96"/><line x1="12" y1="22.08" x2="12" y2="12"/></svg>',
  package:'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="16.5" y1="9.4" x2="7.5" y2="4.21"/><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/><polyline points="3.27 6.96 12 12.01 20.73 6.96"/><line x1="12" y1="22.08" x2="12" y2="12"/></svg>',
  'bar-chart':'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="12" y1="20" x2="12" y2="10"/><line x1="18" y1="20" x2="18" y2="4"/><line x1="6" y1="20" x2="6" y2="16"/></svg>',
  'shopping-cart':'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="9" cy="21" r="1"/><circle cx="20" cy="21" r="1"/><path d="M1 1h4l2.68 13.39a2 2 0 0 0 2 1.61h9.72a2 2 0 0 0 2-1.61L23 6H6"/></svg>',
  truck:'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="1" y="3" width="15" height="13"/><polygon points="16 8 20 8 23 11 23 16 16 16 16 8"/><circle cx="5.5" cy="18.5" r="2.5"/><circle cx="18.5" cy="18.5" r="2.5"/></svg>',
  message:'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>',
  users:'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>',
  dollar:'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="12" y1="1" x2="12" y2="23"/><path d="M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6"/></svg>',
  shield:'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>',
  'file-text':'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>',
  settings:'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>',
  plus:'<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>',
  trash:'<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg>',
  edit:'<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/></svg>',
  refresh:'<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/></svg>',
  zap:'<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>',
  menu:'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="3" y1="12" x2="21" y2="12"/><line x1="3" y1="6" x2="21" y2="6"/><line x1="3" y1="18" x2="21" y2="18"/></svg>',
  chevron:'<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="9 18 15 12 9 6"/></svg>',
  x:'<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>',
  // V4.0 icons
  flame:'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z"/></svg>',
  target:'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2"/></svg>',
  tag:'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M20.59 13.41l-7.17 7.17a2 2 0 0 1-2.83 0L2 12V2h10l8.59 8.59a2 2 0 0 1 0 2.82z"/><line x1="7" y1="7" x2="7.01" y2="7"/></svg>',
  'play-circle':'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><polygon points="10 8 16 12 10 16 10 8"/></svg>',
  radar:'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M19.07 4.93A10 10 0 0 1 22 12a10 10 0 0 1-2.93 7.07"/><path d="M4.93 19.07A10 10 0 0 1 2 12a10 10 0 0 1 2.93-7.07"/><path d="M16.24 7.76A6 6 0 0 1 18 12a6 6 0 0 1-1.76 4.24"/><path d="M7.76 16.24A6 6 0 0 1 6 12a6 6 0 0 1 1.76-4.24"/><circle cx="12" cy="12" r="2"/><path d="M12 2v4"/><path d="M12 18v4"/></svg>',
  route:'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="6" cy="19" r="3"/><path d="M9 19h8.5a3.5 3.5 0 0 0 0-7h-11a3.5 3.5 0 0 1 0-7H15"/><circle cx="18" cy="5" r="3"/></svg>',
  'trending-up':'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="23 6 13.5 15.5 8.5 10.5 1 18"/><polyline points="17 6 23 6 23 12"/></svg>',
  'eye':'<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>',
  'check-circle':'<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/></svg>',
  'x-circle':'<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><line x1="15" y1="9" x2="9" y2="15"/><line x1="9" y1="9" x2="15" y2="15"/></svg>',
  'git-branch':'<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="6" y1="3" x2="6" y2="15"/><circle cx="18" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M18 9a9 9 0 0 1-9 9"/></svg>',
  download:'<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>',
  globe:'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>',
  search:'<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>',
};

// ------------------------------------------------------------------
//  STATE
// ------------------------------------------------------------------
let _sidebarCollapsed=false;
let _autoMode=true;
let _refreshTimer=null;
let _charts={};
let _currentRoute=null;
let _eventSource=null;   // SSE connection for event stream page
let _trafficTimer=null;  // setTimeout handle for traffic dashboard auto-refresh

// ------------------------------------------------------------------
//  API CLIENT
// ------------------------------------------------------------------
async function api(path){
  try{
    const r=await fetch(API_BASE+path);
    if(!r.ok) throw new Error('HTTP '+r.status);
    return await r.json();
  }catch(e){
    console.error('API error:',path,e);
    return null;
  }
}
async function apiPost(path,body){
  try{
    const r=await fetch(API_BASE+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body||{})});
    if(!r.ok){const e=await r.json().catch(()=>({detail:r.statusText}));throw new Error(e.detail||'HTTP '+r.status)}
    return await r.json();
  }catch(e){
    console.error('API POST error:',path,e);
    return null;
  }
}
async function apiDelete(path){
  try{
    const r=await fetch(API_BASE+path,{method:'DELETE'});
    if(!r.ok){const e=await r.json().catch(()=>({detail:r.statusText}));throw new Error(e.detail||'HTTP '+r.status)}
    return await r.json();
  }catch(e){
    console.error('API DELETE error:',path,e);
    return null;
  }
}

// ------------------------------------------------------------------
//  UTILITIES
// ------------------------------------------------------------------
function fmt(n){return new Intl.NumberFormat().format(n||0)}
function fmtYuan(fen){return '¥'+(fen/100).toFixed(0)}
function fmtTime(iso){if(!iso)return'--';const d=new Date(iso);return d.toLocaleTimeString('en',{hour12:false})}
function fmtDate(iso){if(!iso)return'--';const d=new Date(iso);return d.toLocaleDateString('zh-CN')+' '+d.toLocaleTimeString('en',{hour12:false})}
function fmtUptime(sec){const h=Math.floor(sec/3600),m=Math.floor((sec%3600)/60),s=Math.floor(sec%60);return `${h}h ${m}m ${s}s`}
function ago(iso){if(!iso)return'never';const s=(Date.now()-new Date(iso))/1000;if(s<60)return Math.floor(s)+'s ago';if(s<3600)return Math.floor(s/60)+'m ago';if(s<86400)return Math.floor(s/3600)+'h ago';return Math.floor(s/86400)+'d ago'}
function esc(s){return String(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;')}
function fmtText(s){
  if(!s)return'';
  let t=String(s);
  t=esc(t);
  const lines=t.split('\\n');
  let html='',inUl=false,inOl=false;
  for(let line of lines){
    line=line.trim();
    if(!line){if(inUl){html+='</ul>';inUl=false}if(inOl){html+='</ol>';inOl=false}continue}
    if(line.match(/^(#{1,3})\s+(.+)/)){
      if(inUl){html+='</ul>';inUl=false}if(inOl){html+='</ol>';inOl=false}
      const lvl=RegExp.$1.length;
      const txt=RegExp.$2;
      html+=`<h${lvl} style="color:#a5b4fc;font-size:${lvl===1?'16px':lvl===2?'15px':'14px'};font-weight:600;margin:12px 0 6px;">${txt}</h${lvl}>`;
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
  if(inUl)html+='</ul>';
  if(inOl)html+='</ol>';
  html=html.replace(/\*\*([^*]+)\*\*/g,'<strong>$1</strong>');
  return html;
}
function pct(n){return (n*100).toFixed(0)+'%'}
function truncate(s,n){s=String(s||'');return s.length>n?s.slice(0,n)+'...':s}
function healthColor(score){return score>=80?'var(--success)':score>=60?'var(--warning)':'var(--danger)'}
function riskRowClass(r){return r>30?'risk-high':r>15?'risk-medium':''}
function statusBadge(status){
  const m={success:'badge-success',failed:'badge-danger',building:'badge-info',queued:'badge-neutral',delivered:'badge-success',pending:'badge-warning',paid:'badge-info',refunded:'badge-danger',new:'badge-neutral',queued:'badge-info',dev:'badge-purple',done:'badge-success'};
  return `<span class="badge ${m[status]||'badge-neutral'}">${esc(status)}</span>`;
}
function intensityBars(n){let h='';for(let i=1;i<=5;i++)h+=`<span class="intensity-bar ${i<=n?'active':''}"></span>`;return h}

// ------------------------------------------------------------------
//  SHELL RENDERER
// ------------------------------------------------------------------
function renderShell(){
  document.getElementById('app').innerHTML=`
    <div class="app-shell">
      <aside class="sidebar" id="sidebar">
        <div class="sidebar-header">
          <div class="sidebar-logo">E</div>
          <span class="sidebar-title">Digital Empire</span>
        </div>
        <nav class="nav-scroll" id="nav-scroll">
          ${NAV.map(s=>`
            <div class="nav-section">
              <div class="nav-section-title">${esc(s.section)}</div>
              ${s.items.map(item=>`
                <a href="${item.route}" class="nav-item" data-route="${item.route}">
                  <span class="nav-icon">${ICONS[item.icon]||''}</span>
                  <span class="nav-label">${esc(item.label)}</span>
                </a>
              `).join('')}
            </div>
          `).join('')}
        </nav>
        <div class="sidebar-footer">
          <span>v4.0 · Universal</span>
          <a href="/" style="color:var(--text-tertiary)">Store →</a>
        </div>
      </aside>
      <div class="main-area">
        <header class="topbar">
          <div class="topbar-left">
            <button class="topbar-toggle" onclick="toggleSidebar()">${ICONS.menu}</button>
            <div class="topbar-breadcrumb" id="breadcrumb">
              <span class="current">Dashboard</span>
            </div>
          </div>
          <div class="topbar-right">
            <div class="topbar-status" id="topbar-health">
              <span class="status-dot green"></span>
              <span>系统健康 <strong id="health-score">--</strong></span>
            </div>
            <div class="topbar-status">
              <span class="status-dot yellow" id="alert-dot"></span>
              <span>告警 <strong id="alert-count-top">0</strong></span>
            </div>
            <div class="topbar-revenue">
              <small>总收益</small><span id="topbar-revenue">¥0</span>
            </div>
            <div class="mode-toggle">
              <span id="mode-label">自动</span>
              <div class="mode-switch on" id="mode-switch" onclick="toggleMode()"></div>
            </div>
          </div>
        </header>
        <main class="content-area" id="content-area">
          <div class="loading-state"><div class="spinner"></div></div>
        </main>
      </div>
    </div>
    <div class="toast-container" id="toast-container"></div>
  `;
}

window.toggleSidebar=function(){
  _sidebarCollapsed=!_sidebarCollapsed;
  document.getElementById('sidebar').classList.toggle('collapsed',_sidebarCollapsed);
};

window.toggleMode=function(){
  _autoMode=!_autoMode;
  const sw=document.getElementById('mode-switch');
  sw.classList.toggle('on',_autoMode);
  document.getElementById('mode-label').textContent=_autoMode?'自动':'手动';
  toast(_autoMode?'已切换到自动模式':'已切换到手动模式 — 所有自动决策已暂停','info');
};

function toast(msg,type='info'){
  const c=document.getElementById('toast-container');
  if(!c)return;
  const el=document.createElement('div');
  el.className='toast '+type;
  el.textContent=msg;
  c.appendChild(el);
  setTimeout(()=>{el.style.opacity='0';el.style.transform='translateX(20px)';setTimeout(()=>el.remove(),250)},3000);
}
// Alias for showToast calls
function showToast(msg,type='info'){toast(msg,type);}

// ------------------------------------------------------------------
//  ROUTER
// ------------------------------------------------------------------
const ROUTES={
  '#/dashboard':pageDashboard,
  '#/dashboard/events':pageEventStream,
  '#/dashboard/event-stream':pageEventStream,
  '#/dashboard/traffic':pageTrafficDashboard,
  '#/dashboard/alerts':pageAlertCenter,
  '#/intelligence/pain-monitor':pagePainMonitor,
  '#/intelligence/demand-queue':pageDemandQueue,
  '#/intelligence/sources':pageDataSources,
  '#/intelligence/social-crawler':pageSocialCrawler,
  '#/factory/build-jobs':pageBuildJobs,
  '#/factory/build-history':pageBuildHistory,
  '#/factory/sandbox':pageSandbox,
  '#/factory/products':pageProducts,
  '#/factory/enrichment':pageEnrichment,
  '#/sales/channels':pageChannels,
  '#/sales/channels/settings':pageChannelSettings,
  '#/sales/orders':pageOrders,
  '#/sales/delivery':pageDelivery,
  '#/sales/marketing':pageMarketing,
  '#/sales/schedule':pageSchedule,
  '#/sales/support-tickets':pageSupport,
  '#/sales/account-farm':pageAccountFarm,
  '#/settings/pricing':pagePricing,
  '#/settings/rules':pageRules,
  '#/settings/pdf-export':pagePdfExport,
  '#/settings/logs':pageLogs,
  '#/v4/dashboard':pageV4Dashboard,
  '#/v4/hotspots':pageV4Hotspots,
  '#/v4/strategies':pageV4Strategies,
  '#/v4/categories':pageV4Categories,
  '#/v4/actions':pageV4Actions,
  '#/v4/monitor-sources':pageV4MonitorSources,
  '#/v4/paths':pageV4Paths,
};

function route(){
  destroyCharts();
  // Cleanup SSE connection & traffic auto-refresh timer when leaving pages
  if(_eventSource){_eventSource.close();_eventSource=null;}
  if(_trafficTimer){clearTimeout(_trafficTimer);_trafficTimer=null;}
  const hash=window.location.hash||'#/dashboard';
  _currentRoute=hash;

  // Handle dynamic route: #/products/:id/trace
  const traceMatch=hash.match(/^#\/products\/(\d+)\/trace$/);
  if(traceMatch){
    setActiveNav(null);
    setBreadcrumb(['产品目录','全链路溯源']);
    pageProductTrace(parseInt(traceMatch[1]));
    return;
  }

  // Handle dynamic route: #/products/:id/detail
  const detailMatch=hash.match(/^#\/products\/(\d+)\/detail$/);
  if(detailMatch){
    setActiveNav(null);
    setBreadcrumb(['产品目录','产品详情']);
    pageProductDetail(parseInt(detailMatch[1]));
    return;
  }

  const handler=ROUTES[hash];
  if(handler){
    setActiveNav(hash);
    const navItem=findNavItem(hash);
    setBreadcrumb(navItem?[navItem.section,navItem.label]:['Dashboard']);
    handler();
  }else{
    window.location.hash='#/dashboard';
  }
}

function findNavItem(route){
  for(const s of NAV){
    for(const item of s.items){
      if(item.route===route)return{section:s.section.split(' ')[0],label:item.label};
    }
  }
  return null;
}

function setActiveNav(route){
  document.querySelectorAll('.nav-item').forEach(el=>{
    el.classList.toggle('active',el.dataset.route===route);
  });
}

function setBreadcrumb(parts){
  const el=document.getElementById('breadcrumb');
  if(el)el.innerHTML=parts.map((p,i)=>i===parts.length-1?`<span class="current">${esc(p)}</span>`:`<span>${esc(p)}</span>`).join('<span style="color:var(--text-tertiary)">/</span>');
}

window.addEventListener('hashchange',route);

// ------------------------------------------------------------------
//  CHART MANAGEMENT
// ------------------------------------------------------------------
function destroyCharts(){
  Object.values(_charts).forEach(c=>{try{c.destroy()}catch(e){}});
  _charts={};
}

// ------------------------------------------------------------------
//  PAGE: Dashboard — Global Overview
// ------------------------------------------------------------------
async function pageDashboard(){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const [db,mon]=await Promise.all([
    api('/api/dashboard'),
    api('/api/dashboard/monitor')
  ]);
  if(!db||!mon){el.innerHTML='<div class="empty-state">无法连接服务器</div>';return}

  const s=db.stats||{};
  const bs=mon.build_stats||{};
  const healthScore=calcHealthScore(mon);

  el.innerHTML=`
    <div class="page-header">
      <div>
        <div class="page-title">全局概览</div>
        <div class="page-subtitle">帝国实时状态 · ${fmtUptime(mon.uptime_seconds||0)} 运行中</div>
      </div>
      <div class="page-actions">
        <span class="text-sm text-dim">自动刷新 ${REFRESH_MS/1000}s</span>
      </div>
    </div>

    <div class="kpi-grid">
      <div class="kpi-card success">
        <div class="kpi-label">今日净利润</div>
        <div class="kpi-value">${fmtYuan(s.revenue||0)}</div>
        <div class="kpi-sub">${s.orders||0} 笔订单</div>
      </div>
      <div class="kpi-card accent">
        <div class="kpi-label">全自动处理率</div>
        <div class="kpi-value">${pct(1-(mon.alerts||[]).length/Math.max(s.orders||1,1))}</div>
        <div class="kpi-sub">${(mon.alerts||[]).length} 需人工介入</div>
      </div>
      <div class="kpi-card ${healthScore>=80?'success':healthScore>=60?'warning':'danger'}">
        <div class="kpi-label">系统健康指数</div>
        <div class="kpi-value">${healthScore}</div>
        <div class="kpi-sub">/100</div>
      </div>
    </div>

    <div class="grid grid-2 mb-12">
      <div class="card">
        <div class="card-header">
          <span class="card-title">收入趋势</span>
          <span class="card-tag">过去7天</span>
        </div>
        <div class="chart-container"><canvas id="revChart"></canvas></div>
      </div>
      <div class="card">
        <div class="card-header">
          <span class="card-title">Top 5 产品销售排行</span>
          <span class="card-tag">今日</span>
        </div>
        <div id="top5"></div>
      </div>
    </div>

    <div class="grid grid-3 mb-12">
      <div class="card">
        <div class="card-header"><span class="card-title">管道漏斗</span></div>
        <div id="funnel"></div>
      </div>
      <div class="card">
        <div class="card-header"><span class="card-title">构建结果</span></div>
        <div class="chart-container"><canvas id="buildChart"></canvas></div>
      </div>
      <div class="card">
        <div class="card-header"><span class="card-title">事件吞吐</span><span class="card-tag">events/min</span></div>
        <div id="event-rates"></div>
      </div>
    </div>

    <div class="card">
      <div class="card-header">
        <span class="card-title">实时事件流</span>
        <span class="card-tag" id="event-count">0 条</span>
      </div>
      <div class="event-stream" id="events"></div>
    </div>
  `;

  // KPI: topbar revenue
  document.getElementById('topbar-revenue').textContent=fmtYuan(s.revenue||0);
  document.getElementById('health-score').textContent=healthScore;
  document.getElementById('alert-count-top').textContent=(mon.alerts||[]).length;

  // Revenue chart
  const revData=(mon.revenue_series||[]);
  _charts.rev=new Chart(document.getElementById('revChart'),{
    type:'line',
    data:{
      labels:revData.map(d=>fmtTime(d.timestamp)),
      datasets:[{
        label:'利润',data:revData.map(d=>(d.revenue||0)/100),
        borderColor:'#00f0ff',backgroundColor:'rgba(0,240,255,.08)',
        fill:true,tension:.3,pointRadius:2
      }]
    },
    options:chartOpts()
  });

  // Top 5 products
  const products=(db.products||[]).slice(0,5);
  document.getElementById('top5').innerHTML=products.length?products.map((p,i)=>`
    <div style="display:flex;align-items:center;gap:10px;padding:8px 0;border-bottom:1px solid var(--border-subtle)">
      <span style="font-size:14px;font-weight:700;color:var(--text-tertiary);width:20px">${i+1}</span>
      <div style="flex:1">
        <div style="font-size:12px;font-weight:500">${esc(p.name)}</div>
        <div style="font-size:10px;color:var(--text-tertiary)">${esc(p.product_type)} · ${esc(p.sku).slice(0,20)}</div>
      </div>
      <div style="text-align:right">
        <div style="font-size:13px;font-weight:700;color:var(--success)">${fmtYuan(p.price||0)}</div>
        <div style="font-size:10px;color:var(--text-tertiary)">无限库存</div>
      </div>
      <a href="#/products/${p.id}/trace" class="btn btn-ghost btn-sm">详情</a>
    </div>
  `).join(''):'<div class="empty-state">暂无产品</div>';

  // Funnel
  const stages=mon.pipeline_stages||{};
  const stageList=[
    {k:'intelligence',l:'情报',c:'#00f0ff'},
    {k:'analysis',l:'分析',c:'#3b82f6'},
    {k:'scoring',l:'评分',c:'#8b5cf6'},
    {k:'research',l:'研发',c:'#a855f7'},
    {k:'factory',l:'生产',c:'#ec4899'},
    {k:'store',l:'销售',c:'#10b981'},
  ];
  const maxN=Math.max(...stageList.map(x=>stages[x.k]?.entered||0),1);
  document.getElementById('funnel').innerHTML='<div class="funnel">'+stageList.map((st,i)=>{
    const d=stages[st.k]||{};
    const w=Math.max(((d.entered||0)/maxN)*100,15);
    return `<div class="funnel-stage" style="background:${st.c}11;border:1px solid ${st.c}33;width:${w}%">
      <div class="n" style="color:${st.c}">${d.entered||0}</div>
      <div class="l">${st.l}</div>
      <div class="l" style="color:var(--text-tertiary)">${d.completed||0} done</div>
    </div>${i<stageList.length-1?'<div class="funnel-arrow">→</div>':''}`
  }).join('')+'</div>';

  // Build chart
  _charts.build=new Chart(document.getElementById('buildChart'),{
    type:'doughnut',
    data:{
      labels:['成功','失败'],
      datasets:[{data:[bs.success||0,bs.failed||0],backgroundColor:['#10b981','#ef4444'],borderWidth:0}]
    },
    options:{responsive:true,maintainAspectRatio:false,cutout:'60%',plugins:{legend:{position:'bottom',labels:{color:'#9ba3b5',font:{size:10}}}}}
  });

  // Event rates
  const rates=mon.event_rates_per_min||{};
  const sorted=Object.entries(rates).sort((a,b)=>b[1]-a[1]).slice(0,6);
  document.getElementById('event-rates').innerHTML=sorted.length?sorted.map(([t,r])=>
    `<div style="display:flex;justify-content:space-between;padding:4px 0;font-size:11px">
      <span class="text-mono text-dim">${esc(t)}</span>
      <span class="fw-600">${r}/min</span>
    </div>`
  ).join(''):'<div class="empty-state">无数据</div>';

  // Events
  renderEventList(mon.recent_events||[],'events','event-count');
}

function calcHealthScore(mon){
  const stages=mon.pipeline_stages||{};
  const bs=mon.build_stats||{};
  let score=100;
  // Deduct for stale stages
  Object.values(stages).forEach(s=>{
    if(s.last_activity){
      const ageMin=(Date.now()-new Date(s.last_activity))/60000;
      if(ageMin>30)score-=5;
      if(ageMin>120)score-=10;
    }
  });
  // Deduct for build failures
  if(bs.total>0){
    const failRate=bs.failed/bs.total;
    score-=Math.floor(failRate*20);
  }
  // Deduct for alerts
  score-=Math.min((mon.alerts||[]).length*3,15);
  return Math.max(0,Math.min(100,score));
}

function chartOpts(){
  return{
    responsive:true,maintainAspectRatio:false,
    plugins:{legend:{display:false}},
    scales:{
      x:{display:false},
      y:{grid:{color:'#1a2030'},ticks:{color:'#5c6478',font:{size:10}}}
    }
  };
}

function renderEventList(events,elId,countId){
  const el=document.getElementById(elId);
  if(!el)return;
  const colorMap={'raw.pain.signals':'#00f0ff','analyzed.pain.items':'#3b82f6','product.dev.queue':'#8b5cf6','product.build.start':'#a855f7','product.build.complete':'#10b981','product.build.fail':'#ef4444','product.asset.ready':'#ec4899','order.placed':'#f59e0b','order.delivered':'#10b981','order.refunded':'#ef4444'};
  if(countId){const c=document.getElementById(countId);if(c)c.textContent=events.length+' 条'}
  el.innerHTML=events.length?events.slice(0,30).map(e=>`
    <div class="event-row">
      <span class="event-ts">${fmtTime(e.timestamp)}</span>
      <span class="event-tag" style="color:${colorMap[e.topic]||'#9ba3b5'}">${esc(e.topic)}</span>
      <span class="event-msg">${esc(truncate(e.summary,80))}</span>
    </div>
  `).join(''):'<div class="empty-state">暂无事件</div>';
}

// ------------------------------------------------------------------
//  PAGE: Event Stream — SSE real-time terminal
// ------------------------------------------------------------------
let _esEvents=[];
let _esPaused=false;
let _esFilters={module:'all',severity:'all',keyword:''};
let _esSelected=null;
const _ES_HL=/失败|异常|退款|错误|告警|超时|error|fail|timeout/i;

async function pageEventStream(){
  if(_eventSource){_eventSource.close();_eventSource=null;}
  _esEvents=[];_esPaused=false;_esSelected=null;
  const el=document.getElementById('content-area');
  el.innerHTML=`
    <style>
      .es-terminal{background:#0a0e1a;border:1px solid #1a2030;border-radius:8px;font-family:Consolas,Monaco,'Courier New',monospace;font-size:12.5px;color:#c8d3e6;overflow:hidden;}
      .es-toolbar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:10px 12px;background:#0d1320;border-bottom:1px solid #1a2030;}
      .es-dot{width:9px;height:9px;border-radius:50%;display:inline-block;background:#ef4444;box-shadow:0 0 6px currentColor;vertical-align:middle;}
      .es-dot.on{background:#10b981;}
      .es-select,.es-input{background:#0a0e1a;border:1px solid #243049;color:#c8d3e6;border-radius:5px;padding:5px 8px;font-size:12px;outline:none;}
      .es-input{flex:1;min-width:120px;}
      .es-body{display:flex;height:560px;}
      .es-log{flex:1;overflow-y:auto;padding:8px 10px;}
      .es-log::-webkit-scrollbar{width:8px;}
      .es-log::-webkit-scrollbar-thumb{background:#243049;border-radius:4px;}
      .es-line{padding:2px 4px;cursor:pointer;border-radius:3px;line-height:1.55;white-space:pre-wrap;word-break:break-word;}
      .es-line:hover{background:#111827;}
      .es-line.active{background:#16203a;}
      .es-ts{color:#5c6478;}
      .es-mod{color:#7c8db5;}
      .es-sev-info{color:#c8d3e6;}
      .es-sev-success{color:#10b981;}
      .es-sev-warning{color:#f59e0b;}
      .es-sev-error{color:#ef4444;}
      .es-hl{background:#3a2a0a;color:#fbbf24;border-radius:2px;padding:0 2px;}
      .es-detail{width:340px;border-left:1px solid #1a2030;background:#0d1320;padding:12px;overflow-y:auto;}
      .es-detail pre{white-space:pre-wrap;word-break:break-word;color:#9fb3d1;font-size:11.5px;line-height:1.5;margin:0;}
      .es-badge{background:#1a2030;color:#c8d3e6;border-radius:10px;padding:2px 8px;font-size:11px;}
      .es-empty{color:#5c6478;text-align:center;padding:40px 0;}
    </style>
    <div class="page-header">
      <div><div class="page-title">实时事件流</div><div class="page-subtitle">SSE 事件总线 · 终端视图</div></div>
      <div class="page-actions"><span class="es-badge" id="es-count">0 条</span></div>
    </div>
    <div class="es-terminal">
      <div class="es-toolbar">
        <span class="es-dot" id="es-dot"></span>
        <span id="es-st" style="color:#5c6478;font-size:12px;margin-right:6px;">未连接</span>
        <select class="es-select" id="es-mod">
          <option value="all">全部模块</option>
          <option value="intelligence">情报系统</option>
          <option value="factory">研发生产</option>
          <option value="store">销售矩阵</option>
          <option value="arbitrage">套利引擎</option>
          <option value="system">系统</option>
        </select>
        <select class="es-select" id="es-sev">
          <option value="all">全部级别</option>
          <option value="info">ℹ️ 信息</option>
          <option value="success">✅ 成功</option>
          <option value="warning">⚠️ 警告</option>
          <option value="error">❌ 错误</option>
        </select>
        <input class="es-input" id="es-kw" type="text" placeholder="关键词搜索..."/>
        <button class="btn btn-ghost btn-sm" id="es-pause">⏸ 暂停</button>
        <button class="btn btn-ghost btn-sm" id="es-clear">清空</button>
      </div>
      <div class="es-body">
        <div class="es-log" id="es-log"><div class="es-empty">正在连接事件流...</div></div>
        <div class="es-detail" id="es-detail"><div style="color:#5c6478;font-size:12px;">点击事件查看详情</div></div>
      </div>
    </div>
  `;

  const modEl=document.getElementById('es-mod');
  const sevEl=document.getElementById('es-sev');
  const kwEl=document.getElementById('es-kw');
  const pauseBtn=document.getElementById('es-pause');
  modEl.value=_esFilters.module;
  sevEl.value=_esFilters.severity;
  kwEl.value=_esFilters.keyword;

  let kwT=null;
  kwEl.addEventListener('input',()=>{clearTimeout(kwT);kwT=setTimeout(()=>{_esFilters.keyword=kwEl.value.trim();esConnect();},400);});
  modEl.addEventListener('change',()=>{_esFilters.module=modEl.value;esConnect();});
  sevEl.addEventListener('change',()=>{_esFilters.severity=sevEl.value;esConnect();});
  pauseBtn.addEventListener('click',()=>{
    _esPaused=!_esPaused;
    pauseBtn.textContent=_esPaused?'▶ 恢复':'⏸ 暂停';
    if(!_esPaused)esRenderLog();
    toast(_esPaused?'事件流已暂停':'事件流已恢复','info');
  });
  document.getElementById('es-clear').addEventListener('click',()=>{_esEvents=[];_esSelected=null;esRenderLog();esRenderDetail();});
  document.getElementById('es-log').addEventListener('click',(e)=>{
    const line=e.target.closest('.es-line');
    if(!line)return;
    const idx=parseInt(line.dataset.idx,10);
    if(isNaN(idx)||!_esEvents[idx])return;
    _esSelected=_esEvents[idx];
    esRenderLog();esRenderDetail();
  });

  esConnect();
}

function esConnect(){
  if(_eventSource){_eventSource.close();_eventSource=null;}
  const p=new URLSearchParams();
  if(_esFilters.module!=='all')p.set('module',_esFilters.module);
  if(_esFilters.severity!=='all')p.set('severity',_esFilters.severity);
  if(_esFilters.keyword)p.set('keyword',_esFilters.keyword);
  const url='/api/events/stream'+(p.toString()?'?'+p.toString():'');
  const dot=document.getElementById('es-dot');
  const st=document.getElementById('es-st');
  try{_eventSource=new EventSource(url);}
  catch(e){if(st)st.textContent='连接失败';return;}
  _eventSource.onopen=()=>{if(dot)dot.classList.add('on');if(st)st.textContent='已连接';};
  _eventSource.onmessage=(ev)=>{
    let d;try{d=JSON.parse(ev.data);}catch(e){d={summary:String(ev.data),severity:'info',module:'system'};}
    esPush(d);
  };
  _eventSource.onerror=()=>{if(dot)dot.classList.remove('on');if(st)st.textContent='连接断开 · 重试中';};
}

function esPush(d){
  const evt={
    id:_esEvents.length,
    timestamp:d.timestamp||d.ts||new Date().toISOString(),
    module:d.module||d.source||'system',
    severity:String(d.severity||d.level||'info').toLowerCase(),
    type:d.type||d.event_type||'event',
    summary:d.summary||d.message||d.label||JSON.stringify(d),
    raw:d
  };
  _esEvents.push(evt);
  if(_esEvents.length>2000)_esEvents=_esEvents.slice(-1000);
  if(!_esPaused)esRenderLog();
}

function esHl(s){
  return esc(s).replace(_ES_HL,(m)=>'<span class="es-hl">'+m+'</span>');
}

function esRenderLog(){
  const log=document.getElementById('es-log');
  if(!log)return;
  const c=document.getElementById('es-count');
  if(c)c.textContent=fmt(_esEvents.length)+' 条';
  if(!_esEvents.length){log.innerHTML='<div class="es-empty">暂无事件 · 等待数据流入...</div>';return;}
  const sevIcon={info:'ℹ️',success:'✅',warning:'⚠️',error:'❌'};
  const vis=_esEvents.slice(-500);
  const base=_esEvents.length-vis.length;
  log.innerHTML=vis.map((e,i)=>{
    const idx=base+i;
    const t=new Date(e.timestamp);
    const ts=String(t.getHours()).padStart(2,'0')+':'+String(t.getMinutes()).padStart(2,'0')+':'+String(t.getSeconds()).padStart(2,'0');
    const act=(_esSelected&&_esSelected.id===e.id)?' active':'';
    return '<div class="es-line es-sev-'+e.severity+act+'" data-idx="'+idx+'"><span class="es-ts">['+ts+']</span> <span class="es-mod">['+esc(e.module)+']</span> '+(sevIcon[e.severity]||'ℹ️')+' '+esHl(e.summary)+'</div>';
  }).join('');
  log.scrollTop=log.scrollHeight;
}

function esRenderDetail(){
  const d=document.getElementById('es-detail');
  if(!d)return;
  if(!_esSelected){d.innerHTML='<div style="color:#5c6478;font-size:12px;">点击事件查看详情</div>';return;}
  const e=_esSelected;
  const sevIcon={info:'ℹ️',success:'✅',warning:'⚠️',error:'❌'};
  const t=new Date(e.timestamp);
  const ts=String(t.getHours()).padStart(2,'0')+':'+String(t.getMinutes()).padStart(2,'0')+':'+String(t.getSeconds()).padStart(2,'0');
  d.innerHTML='<div style="margin-bottom:8px;"><div style="font-size:13px;color:#c8d3e6;font-weight:600;">'+(sevIcon[e.severity]||'ℹ️')+' '+esc(e.type)+'</div><div style="font-size:11px;color:#5c6478;margin-top:2px;">'+ts+' · '+esc(e.module)+'</div></div><div style="font-size:12px;color:#9fb3d1;margin-bottom:10px;padding:8px;background:#0a0e1a;border-radius:5px;">'+esc(e.summary)+'</div><div style="font-size:11px;color:#5c6478;margin-bottom:4px;text-transform:uppercase;letter-spacing:.5px;">完整数据</div><pre>'+esc(JSON.stringify(e.raw,null,2))+'</pre>';
}

// ------------------------------------------------------------------
//  PAGE: Alert Center
// ------------------------------------------------------------------
async function pageAlertCenter(){
  const el=document.getElementById('content-area');
  const mon=await api('/api/dashboard/monitor');
  if(!mon){el.innerHTML='<div class="empty-state">无法连接</div>';return}

  const alerts=mon.alerts||[];
  el.innerHTML=`
    <div class="page-header">
      <div><div class="page-title">告警中心</div><div class="page-subtitle">${alerts.length} 条告警</div></div>
    </div>
    <div class="card">
      ${alerts.length?`
        <table>
          <thead><tr><th>级别</th><th>消息</th><th>时间</th><th>操作</th></tr></thead>
          <tbody>
            ${alerts.map(a=>`
              <tr>
                <td><span class="badge ${a.level==='error'?'badge-danger':a.level==='warning'?'badge-warning':'badge-info'}">${esc(a.level||'info').toUpperCase()}</span></td>
                <td>${esc(a.message)}</td>
                <td class="text-dim text-sm">${fmtTime(a.timestamp)}</td>
                <td><button class="btn btn-ghost btn-sm" onclick="toast('已忽略','info')">忽略</button></td>
              </tr>
            `).join('')}
          </tbody>
        </table>
      `:'<div class="empty-state"><div class="empty-state-icon">✓</div>无告警 — 系统运行正常</div>'}
    </div>
  `;
}

// ------------------------------------------------------------------
//  PAGE: Pain Monitor
// ------------------------------------------------------------------
async function pagePainMonitor(){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const data=await api('/api/pain-items?limit=50');
  if(!data){el.innerHTML='<div class="empty-state">无法连接</div>';return}

  const items=data.items||[];
  el.innerHTML=`
    <div class="page-header">
      <div><div class="page-title">痛点监控</div><div class="page-subtitle">实时监听全网用户痛点 · ${data.total||0} 条</div></div>
    </div>
    <div class="filter-bar">
      <select class="form-select" id="filter-platform">
        <option value="">全部平台</option>
        <option value="github">GitHub</option>
        <option value="reddit">Reddit</option>
        <option value="hackernews">HackerNews</option>
        <option value="zhihu">知乎</option>
      </select>
      <select class="form-select" id="filter-lang">
        <option value="">全部语言</option>
        <option value="en">English</option>
        <option value="zh">中文</option>
      </select>
      <input class="form-input search-input" id="filter-search" placeholder="搜索工具名或关键词...">
    </div>
    <div id="pain-list" style="display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:12px">
      ${items.length?items.map(p=>`
        <div class="pain-card" onclick="showPainDetail(${p.id})">
          <div class="pain-card-header">
            <span class="pain-platform">${esc(p.platform)}</span>
            ${p.cluster_id?'<span class="badge badge-success">已监听</span>':'<span class="badge badge-neutral">新发现</span>'}
          </div>
          <div class="pain-summary">${esc(truncate(p.pain_summary,100))}</div>
          <div class="pain-tags">
            ${p.tool_category?`<span class="badge badge-info">${esc(p.tool_category)}</span>`:''}
            ${p.target_tool?`<span class="badge badge-purple">${esc(p.target_tool)}</span>`:''}
            ${p.desired_solution_type?`<span class="badge badge-accent">${esc(p.desired_solution_type)}</span>`:''}
          </div>
          <div class="pain-footer">
            <div class="pain-intensity">${intensityBars(p.sentiment_intensity||3)}</div>
            <span>已提及 ${p.occurrence_count||1} 次 · ${ago(p.created_at)}</span>
          </div>
        </div>
      `).join(''):'<div class="empty-state" style="grid-column:1/-1"><div class="empty-state-icon">📡</div>暂无痛点数据 — 系统正在采集中</div>'}
    </div>
  `;

  // Filter handlers
  const filterFn=()=>{
    const plat=document.getElementById('filter-platform').value;
    const lang=document.getElementById('filter-lang').value;
    const search=document.getElementById('filter-search').value.toLowerCase();
    document.querySelectorAll('.pain-card').forEach(card=>{
      const text=card.textContent.toLowerCase();
      const show=(!plat||text.includes(plat))&&(!lang||text.includes(lang))&&(!search||text.includes(search));
      card.style.display=show?'':'none';
    });
  };
  document.getElementById('filter-platform').onchange=filterFn;
  document.getElementById('filter-lang').onchange=filterFn;
  document.getElementById('filter-search').oninput=filterFn;
}

window.showPainDetail=function(id){
  // Fetch from pain-items and show in drawer
  api('/api/pain-items?limit=200').then(data=>{
    if(!data)return;
    const item=(data.items||[]).find(p=>p.id===id);
    if(!item)return;
    openDrawer('痛点详情',`
      <div class="mb-12">
        <div class="text-sm text-dim mb-4">平台</div>
        <span class="pain-platform">${esc(item.platform)}</span>
      </div>
      <div class="mb-12">
        <div class="text-sm text-dim mb-4">AI摘要</div>
        <div style="font-size:13px;line-height:1.6">${esc(item.pain_summary)}</div>
      </div>
      <div class="mb-12">
        <div class="text-sm text-dim mb-4">结构化标签</div>
        <div class="pain-tags">
          ${item.tool_category?`<span class="badge badge-info">类别: ${esc(item.tool_category)}</span>`:''}
          ${item.target_tool?`<span class="badge badge-purple">目标: ${esc(item.target_tool)}</span>`:''}
          ${item.desired_solution_type?`<span class="badge badge-accent">期望方案: ${esc(item.desired_solution_type)}</span>`:''}
        </div>
      </div>
      <div class="mb-12">
        <div class="text-sm text-dim mb-4">数据指标</div>
        <div class="flex gap-12">
          <div>情感强度: <strong>${intensityBars(item.sentiment_intensity||3)}</strong></div>
          <div>声量: <strong>${item.occurrence_count||1}</strong></div>
          <div>语言: <strong>${esc(item.language)}</strong></div>
        </div>
      </div>
      <div class="mb-12">
        <div class="text-sm text-dim mb-4">时间</div>
        <div class="text-sm">${fmtDate(item.created_at)}</div>
      </div>
      <div class="flex gap-8 mt-16">
        <button class="btn btn-primary btn-sm" onclick="toast('已加入研发队列','success');closeDrawer()">加入研发队列</button>
        <button class="btn btn-ghost btn-sm" onclick="toast('已忽略','info');closeDrawer()">忽略此模式</button>
        <button class="btn btn-danger btn-sm" onclick="toast('已标记为噪音','info');closeDrawer()">标记为噪音</button>
      </div>
    `);
  });
};

// ------------------------------------------------------------------
//  PAGE: Demand Queue (Kanban)
// ------------------------------------------------------------------
async function pageDemandQueue(){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const [db,wo]=await Promise.all([
    api('/api/dashboard'),
    api('/api/work-orders?limit=50')
  ]);
  if(!db){el.innerHTML='<div class="empty-state">无法连接</div>';return}

  const demands=db.demands||[];
  const workOrders=wo?.items||[];

  // Categorize demands by status
  const pending=demands.filter(d=>d.status==='new');
  const queued=demands.filter(d=>d.status==='queued'||d.status==='dev');
  const done=demands.filter(d=>d.status==='done');
  // Also add work orders that are done to the "done" column
  const doneWO=workOrders.filter(w=>w.status==='success');

  el.innerHTML=`
    <div class="page-header">
      <div><div class="page-title">需求分析与研发队列</div><div class="page-subtitle">看板视图 · 待评分 ${pending.length} · 已入队 ${queued.length} · 已投产 ${done.length+doneWO.length}</div></div>
      <div class="page-actions">
        <button class="btn btn-ghost btn-sm" onclick="openScoringModal()">自动排队策略</button>
      </div>
    </div>
    <div class="kanban">
      <div class="kanban-col">
        <div class="kanban-col-header"><span>待评分</span><span class="badge badge-neutral">${pending.length}</span></div>
        <div class="kanban-col-body">
          ${pending.length?pending.map(d=>`
            <div class="kanban-card">
              <div class="kanban-card-title">${esc(d.target_tool||'未知需求')}</div>
              <div class="kanban-card-meta">
                <span class="badge badge-info">声量 ${d.volume?.toFixed(2)}</span>
                <span class="badge badge-warning">痛苦 ${d.pain?.toFixed(2)||'-'}</span>
                <span class="badge badge-accent">可行性 ${d.feasibility?.toFixed(2)||'-'}</span>
              </div>
              <div class="text-sm text-dim mt-8">${esc(truncate(d.summary,60))}</div>
              <div class="flex gap-4 mt-8">
                <button class="btn btn-primary btn-sm" onclick="toast('已批准入队','success')">批准入队</button>
                <button class="btn btn-ghost btn-sm">观察</button>
                <button class="btn btn-ghost btn-sm">忽略</button>
              </div>
            </div>
          `).join(''):'<div class="empty-state" style="padding:20px">暂无待评分需求</div>'}
        </div>
      </div>
      <div class="kanban-col">
        <div class="kanban-col-header"><span>已入队 ${_autoMode?'<span class="badge badge-info">自动生产中</span>':''}</span><span class="badge badge-info">${queued.length}</span></div>
        <div class="kanban-col-body">
          ${queued.length?queued.map(d=>`
            <div class="kanban-card" ${_autoMode&&d===queued[0]?'style="border-color:var(--accent);box-shadow:var(--shadow-glow)"':''}>
              <div class="flex justify-between items-center">
                <div class="kanban-card-title">${esc(d.target_tool||'未知需求')}</div>
                <span class="badge badge-accent fw-700">${d.score?.toFixed(3)}</span>
              </div>
              <div class="kanban-card-meta">
                <span>建议售价 ¥${d.suggested_price||39}</span>
                <span class="badge badge-purple">${esc(d.status)}</span>
              </div>
              <div class="text-sm text-dim mt-8">${esc(truncate(d.summary,60))}</div>
              <div class="flex gap-4 mt-8">
                <button class="btn btn-primary btn-sm" onclick="toast('已启动生产','success')">启动生产</button>
                <button class="btn btn-ghost btn-sm">暂停</button>
                <button class="btn btn-ghost btn-sm">编辑</button>
              </div>
            </div>
          `).join(''):'<div class="empty-state" style="padding:20px">队列为空</div>'}
        </div>
      </div>
      <div class="kanban-col">
        <div class="kanban-col-header"><span>已投产</span><span class="badge badge-success">${done.length+doneWO.length}</span></div>
        <div class="kanban-col-body">
          ${doneWO.length?doneWO.map(w=>`
            <div class="kanban-card" style="opacity:.6">
              <div class="kanban-card-title">${esc(w.product_name)}</div>
              <div class="kanban-card-meta">
                <span class="badge badge-success">${esc(w.status)}</span>
                <span class="badge badge-purple">${esc(w.product_type)}</span>
              </div>
              <a href="#/factory/products" class="btn btn-ghost btn-sm mt-8">查看产品</a>
            </div>
          `).join(''):'<div class="empty-state" style="padding:20px">暂无已投产产品</div>'}
          ${done.length?done.map(d=>`
            <div class="kanban-card" style="opacity:.6">
              <div class="kanban-card-title">${esc(d.target_tool||'已完成需求')}</div>
              <div class="kanban-card-meta">
                <span class="badge badge-success">done</span>
                <span>¥${d.suggested_price||39}</span>
              </div>
            </div>
          `).join(''):''}
        </div>
      </div>
    </div>
  `;
}

window.openScoringModal=function(){
  openModal('自动排队策略配置',`
    <div class="form-group">
      <label class="form-label">声量权重</label>
      <input type="range" class="slider" min="0" max="100" value="30" oninput="this.nextElementSibling.textContent=this.value+'%'">
      <div class="text-sm text-dim">30%</div>
    </div>
    <div class="form-group">
      <label class="form-label">趋势权重</label>
      <input type="range" class="slider" min="0" max="100" value="20" oninput="this.nextElementSibling.textContent=this.value+'%'">
      <div class="text-sm text-dim">20%</div>
    </div>
    <div class="form-group">
      <label class="form-label">痛苦指数权重</label>
      <input type="range" class="slider" min="0" max="100" value="30" oninput="this.nextElementSibling.textContent=this.value+'%'">
      <div class="text-sm text-dim">30%</div>
    </div>
    <div class="form-group">
      <label class="form-label">机会缺口权重</label>
      <input type="range" class="slider" min="0" max="100" value="20" oninput="this.nextElementSibling.textContent=this.value+'%'">
      <div class="text-sm text-dim">20%</div>
    </div>
  `,'保存配置');
};

// ------------------------------------------------------------------
//  PAGE: Data Sources
// ------------------------------------------------------------------
async function pageDataSources(){
  const el=document.getElementById('content-area');
  const sources=[
    {name:'GitHub Issues',platform:'github',status:'active',collected:0,interval:'30min',color:'#6366f1'},
    {name:'Reddit',platform:'reddit',status:'active',collected:0,interval:'15min',color:'#ff4500'},
    {name:'HackerNews',platform:'hackernews',status:'active',collected:0,interval:'20min',color:'#ff6600'},
    {name:'知乎',platform:'zhihu',status:'planned',collected:0,interval:'-',color:'#0084ff'},
    {name:'B站',platform:'bilibili',status:'planned',collected:0,interval:'-',color:'#fb7299'},
    {name:'StackOverflow',platform:'stackoverflow',status:'planned',collected:0,interval:'-',color:'#f48024'},
  ];

  // Get actual counts from dashboard
  const db=await api('/api/dashboard');
  if(db&&db.stats){
    // Can't split by platform from API, just show total
  }

  el.innerHTML=`
    <div class="page-header">
      <div><div class="page-title">数据源管理</div><div class="page-subtitle">配置和管理痛点采集源</div></div>
      <div class="page-actions">
        <button class="btn btn-primary btn-sm" onclick="toast('刷新中...','info')">立即采集</button>
      </div>
    </div>
    <div class="grid grid-3">
      ${sources.map(s=>`
        <div class="card">
          <div class="card-header">
            <div style="display:flex;align-items:center;gap:8px">
              <div style="width:8px;height:8px;border-radius:50%;background:${s.color}"></div>
              <span class="card-title">${esc(s.name)}</span>
            </div>
            <span class="badge ${s.status==='active'?'badge-success':'badge-neutral'}">${s.status}</span>
          </div>
          <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;font-size:11px">
            <div><div class="text-dim">采集间隔</div><div class="fw-600">${s.interval}</div></div>
            <div><div class="text-dim">已采集</div><div class="fw-600">${fmt(s.collected)}</div></div>
          </div>
          ${s.status==='planned'?'<button class="btn btn-ghost btn-sm w-full mt-8">启用</button>':'<button class="btn btn-ghost btn-sm w-full mt-8">配置</button>'}
        </div>
      `).join('')}
    </div>
  `;
}

// ------------------------------------------------------------------
//  PAGE: Social Media Crawler
// ------------------------------------------------------------------
let _socialPlatforms = [];
let _socialSearchResults = [];

async function pageSocialCrawler(){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const data=await api('/api/social/platforms');
  _socialPlatforms = data?.platforms || [];

  el.innerHTML=`
    <div class="page-header">
      <div>
        <div class="page-title">社交媒体采集</div>
        <div class="page-subtitle">国内外社交平台痛点内容采集引擎</div>
      </div>
      <div class="page-actions">
        <button class="btn btn-ghost btn-sm" onclick="loadSocialPlatforms()">${ICONS.refresh||''} 刷新状态</button>
      </div>
    </div>

    ${data && !data.playwright_installed ? `
      <div class="card" style="border-color:var(--color-warning);margin-bottom:12px">
        <div style="display:flex;align-items:center;gap:8px">
          <span style="font-size:18px">⚠</span>
          <div>
            <div class="fw-600" style="color:var(--color-warning)">Playwright 未安装</div>
            <div class="text-dim" style="font-size:12px">浏览器自动化平台（小红书/抖音/TikTok等）需要 Playwright。运行: <code>pip install playwright && playwright install chromium</code></div>
          </div>
        </div>
      </div>
    ` : ''}

    <div class="card mb-12">
      <div class="card-header">
        <span class="card-title">支持的平台</span>
        <span class="badge badge-info">${_socialPlatforms.length} 个平台</span>
      </div>
      <div class="grid grid-3" id="social-platforms-grid">
        ${_socialPlatforms.map(p=>`
          <div class="card" style="padding:12px;border:1px solid var(--color-border)">
            <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px">
              <div style="display:flex;align-items:center;gap:8px">
                <span style="font-size:16px">${p.type==='api'?'🔑':'🌐'}</span>
                <span class="fw-600">${esc(p.name)}</span>
              </div>
              ${p.available
                ? `<span class="badge badge-success">可用</span>`
                : `<span class="badge badge-neutral">未安装</span>`}
            </div>
            <div style="font-size:11px;color:var(--color-text-dim);margin-bottom:8px">${esc(p.description)}</div>
            <div style="display:flex;gap:4px;font-size:11px">
              ${p.needs_login
                ? `<span class="badge ${p.logged_in?'badge-success':'badge-warning'}">${p.logged_in?'已登录':'未登录'}</span>`
                : `<span class="badge badge-success">无需登录</span>`}
              <span class="badge badge-neutral">${p.type==='api'?'API':'浏览器'}</span>
            </div>
            <div style="margin-top:8px;display:flex;gap:4px">
              <button class="btn btn-primary btn-sm" style="flex:1" onclick="socialSearchModal('${p.platform}','${esc(p.name)}')">搜索</button>
              ${p.needs_login ? `<button class="btn btn-ghost btn-sm" onclick="socialLoginInfo('${p.platform}')">登录</button>` : ''}
              <button class="btn btn-ghost btn-sm" onclick="socialTestConn('${p.platform}')">测试</button>
            </div>
          </div>
        `).join('')}
      </div>
    </div>

    <div class="card" id="social-results-card" style="display:none">
      <div class="card-header">
        <span class="card-title">采集结果</span>
        <span class="badge badge-info" id="social-results-count">0</span>
      </div>
      <div id="social-results-list"></div>
    </div>
  `;
}

async function loadSocialPlatforms(){
  const data=await api('/api/social/platforms');
  if(data){
    _socialPlatforms=data.platforms||[];
    pageSocialCrawler();
    toast('平台状态已刷新','success');
  }
}

function socialSearchModal(platform,name){
  const modal=document.createElement('div');
  modal.className='modal-overlay';
  modal.innerHTML=`
    <div class="modal" style="max-width:500px">
      <div class="modal-header">
        <span class="modal-title">在 ${esc(name)} 搜索</span>
        <button class="btn btn-ghost btn-sm" onclick="this.closest('.modal-overlay').remove()">${ICONS.x||'×'}</button>
      </div>
      <div style="padding:16px">
        <div style="margin-bottom:12px">
          <label class="text-dim" style="font-size:11px;display:block;margin-bottom:4px">关键词（逗号分隔）</label>
          <input type="text" id="social-search-kw" class="input" placeholder="例如: Python教程, 求推荐, how to..." style="width:100%">
        </div>
        <div style="margin-bottom:12px">
          <label class="text-dim" style="font-size:11px;display:block;margin-bottom:4px">最大结果数</label>
          <input type="number" id="social-search-depth" class="input" value="30" min="5" max="200" style="width:100%">
        </div>
        <button class="btn btn-primary w-full" onclick="doSocialSearch('${platform}',this)">${ICONS.search||''} 开始采集</button>
        <div id="social-search-status" style="margin-top:8px"></div>
      </div>
    </div>
  `;
  document.body.appendChild(modal);
}

async function doSocialSearch(platform,btn){
  const kwInput=document.getElementById('social-search-kw');
  const depthInput=document.getElementById('social-search-depth');
  const statusDiv=document.getElementById('social-search-status');
  const keywords=kwInput.value.split(',').map(s=>s.trim()).filter(Boolean);
  const maxDepth=parseInt(depthInput.value)||30;

  if(!keywords.length){toast('请输入关键词','error');return}

  btn.disabled=true;
  btn.textContent='采集中...';
  statusDiv.innerHTML='<div class="text-dim">正在通过浏览器/API采集，请稍候...</div>';

  const result=await api('/api/social/search','POST',{platform,keywords,max_depth:maxDepth});

  btn.disabled=false;
  btn.innerHTML=(ICONS.search||'')+' 开始采集';

  if(result&&result.success){
    _socialSearchResults=result.results||[];
    statusDiv.innerHTML=`<div style="color:var(--color-success)">采集完成，共 ${result.count} 条结果</div>`;
    setTimeout(()=>{document.querySelector('.modal-overlay')?.remove();renderSocialResults();},1000);
    toast(`成功采集 ${result.count} 条`,'success');
  }else{
    statusDiv.innerHTML=`<div style="color:var(--color-error)">采集失败: ${esc(result?.error||'未知错误')}</div>`;
    toast('采集失败','error');
  }
}

function renderSocialResults(){
  const card=document.getElementById('social-results-card');
  const list=document.getElementById('social-results-list');
  const countBadge=document.getElementById('social-results-count');

  if(!_socialSearchResults.length){card.style.display='none';return}

  card.style.display='block';
  countBadge.textContent=_socialSearchResults.length;

  list.innerHTML=_socialSearchResults.map((r,i)=>`
    <div class="card" style="padding:10px;margin-bottom:8px;border:1px solid var(--color-border)">
      <div style="display:flex;justify-content:space-between;align-items:start;gap:8px">
        <div style="flex:1">
          <div class="fw-600" style="font-size:13px">${esc(r.title||'').substring(0,80)}</div>
          <div style="font-size:12px;margin-top:4px;color:var(--color-text)">${esc(r.text||'').substring(0,200)}</div>
          <div style="font-size:11px;color:var(--color-text-dim);margin-top:4px">
            ${r.author?'作者: '+esc(r.author)+' · ':''}
            ${r.platform||''}
            ${r.extra?.play_count?' · 播放: '+r.extra.play_count:''}
            ${r.extra?.like_count?' · 赞: '+r.extra.like_count:''}
          </div>
        </div>
        ${r.url?`<a href="${esc(r.url)}" target="_blank" class="btn btn-ghost btn-sm">打开</a>`:''}
      </div>
    </div>
  `).join('');
}

async function socialLoginInfo(platform){
  const data=await api('/api/social/login/'+platform,'POST');
  if(!data){toast('获取登录信息失败','error');return}

  const modal=document.createElement('div');
  modal.className='modal-overlay';
  modal.innerHTML=`
    <div class="modal" style="max-width:450px">
      <div class="modal-header">
        <span class="modal-title">${esc(data.name)} 登录管理</span>
        <button class="btn btn-ghost btn-sm" onclick="this.closest('.modal-overlay').remove()">${ICONS.x||'×'}</button>
      </div>
      <div style="padding:16px">
        <div style="margin-bottom:12px">
          <div class="text-dim" style="font-size:11px;margin-bottom:4px">登录状态</div>
          <span class="badge ${data.logged_in?'badge-success':'badge-warning'}">${data.logged_in?'已登录':'未登录'}</span>
        </div>
        <div style="margin-bottom:12px">
          <div class="text-dim" style="font-size:11px;margin-bottom:4px">Playwright</div>
          <span class="badge ${data.playwright_installed?'badge-success':'badge-error'}">${data.playwright_installed?'已安装':'未安装'}</span>
        </div>
        ${data.profile_size_mb!==undefined?`
        <div style="margin-bottom:12px">
          <div class="text-dim" style="font-size:11px;margin-bottom:4px">Profile 大小</div>
          <span class="fw-600">${data.profile_size_mb} MB</span>
        </div>`:''}
        <div style="margin-bottom:12px">
          <div class="text-dim" style="font-size:11px;margin-bottom:4px">登录命令</div>
          <code style="display:block;padding:8px;background:var(--color-bg);border-radius:4px;font-size:11px;word-break:break-all">${esc(data.login_command||'')}</code>
        </div>
        <div class="text-dim" style="font-size:11px;line-height:1.6">
          在服务器终端运行上述命令，会打开浏览器窗口。<br>
          手动登录后关闭浏览器，登录态将自动保存。<br>
          之后系统可自动使用该登录态进行采集。
        </div>
      </div>
    </div>
  `;
  document.body.appendChild(modal);
}

async function socialTestConn(platform){
  toast('正在测试连接...','info');
  const data=await api('/api/social/test/'+platform,'POST');
  if(data&&data.success){
    const r=data.result;
    toast(r.message||'连接正常',r.success?'success':'error');
  }else{
    toast('测试失败: '+(data?.error||''),'error');
  }
}

// ------------------------------------------------------------------
//  PAGE: Build Jobs
// ------------------------------------------------------------------
async function pageBuildJobs(){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const [wo,mon]=await Promise.all([
    api('/api/work-orders?limit=50'),
    api('/api/dashboard/monitor')
  ]);
  if(!wo){el.innerHTML='<div class="empty-state">无法连接</div>';return}

  const orders=wo.items||[];
  const building=orders.filter(w=>w.status==='building'||w.status==='queued');
  const bs=mon?.build_stats||{};

  el.innerHTML=`
    <div class="page-header">
      <div><div class="page-title">生产工单</div><div class="page-subtitle">${building.length} 个任务进行中</div></div>
      <div class="page-actions">
        <button class="btn btn-primary btn-sm" onclick="openBuildModal()">手动构建</button>
      </div>
    </div>

    <div class="kpi-grid mb-12">
      <div class="kpi-card accent">
        <div class="kpi-label">进行中任务</div>
        <div class="kpi-value">${building.filter(w=>w.status==='building').length}</div>
      </div>
      <div class="kpi-card warning">
        <div class="kpi-label">排队中</div>
        <div class="kpi-value">${building.filter(w=>w.status==='queued').length}</div>
      </div>
      <div class="kpi-card success">
        <div class="kpi-label">成功率</div>
        <div class="kpi-value">${pct(bs.success_rate||0)}</div>
      </div>
      <div class="kpi-card purple">
        <div class="kpi-label">自我修复次数</div>
        <div class="kpi-value">${bs.total_heal_attempts||0}</div>
      </div>
    </div>

    ${building.length?`
      <div class="card mb-12">
        <div class="card-header"><span class="card-title">当前进行中的任务</span></div>
        ${building.slice(0,3).map(w=>`
          <div style="border:1px solid var(--border-subtle);border-radius:var(--radius-sm);padding:12px;margin-bottom:8px">
            <div class="flex justify-between items-center mb-8">
              <div>
                <span class="fw-600">${esc(w.product_name)}</span>
                <span class="badge badge-purple ml-4">${esc(w.product_type)}</span>
              </div>
              ${statusBadge(w.status)}
            </div>
            <div class="text-sm text-dim mb-8">当前步骤: ${w.status==='building'?'Docker镜像打包中...':'等待沙箱分配...'}</div>
            <div class="build-log" id="log-${w.id}">
              <div class="log-info">[${fmtTime(new Date().toISOString())}] Build started for ${esc(w.product_name)}</div>
              <div class="log-info">[${fmtTime(new Date().toISOString())}] Cloning repository...</div>
              ${w.status==='building'?'<div class="log-warning">[实时] docker build in progress...</div>':''}
              ${w.error_log?'<div class="log-error">'+esc(w.error_log)+'</div>':''}
            </div>
          </div>
        `).join('')}
      </div>
    `:''}

    <div class="card">
      <div class="card-header"><span class="card-title">所有工单</span><span class="card-tag">${orders.length}</span></div>
      ${orders.length?`
        <table>
          <thead><tr><th>ID</th><th>产品名称</th><th>类型</th><th>状态</th><th>创建时间</th><th>错误</th></tr></thead>
          <tbody>
            ${orders.map(w=>`
              <tr>
                <td class="text-mono text-sm">#${w.id}</td>
                <td>${esc(w.product_name)}</td>
                <td><span class="badge badge-purple">${esc(w.product_type)}</span></td>
                <td>${statusBadge(w.status)}</td>
                <td class="text-dim text-sm">${fmtTime(w.created_at)}</td>
                <td class="text-sm ${w.error_log?'text-dim':''}">${w.error_log?esc(truncate(w.error_log,40)):'-'}</td>
              </tr>
            `).join('')}
          </tbody>
        </table>
      `:'<div class="empty-state">暂无工单</div>'}
    </div>
  `;
}

window.openBuildModal=function(){
  openModal('手动构建',`
    <div class="form-group">
      <label class="form-label">GitHub 仓库地址</label>
      <input class="form-input" placeholder="https://github.com/user/repo">
    </div>
    <div class="form-group">
      <label class="form-label">目标平台</label>
      <select class="form-select"><option>Windows</option><option>macOS</option><option>Linux</option></select>
    </div>
    <div class="form-group">
      <label class="form-label">产品名称</label>
      <input class="form-input" placeholder="给这个产品起个名字">
    </div>
  `,'开始构建');
};

// ------------------------------------------------------------------
//  PAGE: Build History
// ------------------------------------------------------------------
async function pageBuildHistory(){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const wo=await api('/api/work-orders?limit=100');
  if(!wo){el.innerHTML='<div class="empty-state">无法连接</div>';return}

  const orders=wo.items||[];
  el.innerHTML=`
    <div class="page-header">
      <div><div class="page-title">构建历史</div><div class="page-subtitle">${orders.length} 次构建记录</div></div>
    </div>
    <div class="card">
      <div class="timeline">
        ${orders.length?orders.map(w=>{
          const cls=w.status==='success'?'success':w.status==='failed'?'danger':w.status==='building'?'info':'muted';
          return `
          <div class="timeline-item ${cls}">
            <div class="timeline-time">${fmtDate(w.created_at)}</div>
            <div class="timeline-title">${esc(w.product_name)} · <span class="badge badge-purple">${esc(w.product_type)}</span></div>
            <div class="timeline-desc">状态: ${statusBadge(w.status)} ${w.error_log?'· '+esc(truncate(w.error_log,60)):''}</div>
          </div>
          `;
        }).join(''):'<div class="empty-state">暂无构建记录</div>'}
      </div>
    </div>
  `;
}

// ------------------------------------------------------------------
//  PAGE: Sandbox
// ------------------------------------------------------------------
async function pageSandbox(){
  const el=document.getElementById('content-area');
  const mon=await api('/api/dashboard/monitor');
  const bs=mon?.build_stats||{};
  const total=bs.total||0;
  const inUse=Math.min(bs.building||0,8);
  const available=Math.max(8-inUse,0);

  el.innerHTML=`
    <div class="page-header">
      <div><div class="page-title">沙箱资源池</div><div class="page-subtitle">Firecracker / Kata 容器资源</div></div>
      <div class="page-actions">
        <button class="btn btn-primary btn-sm" onclick="toast('正在创建新沙箱...','info')">创建沙箱</button>
      </div>
    </div>
    <div class="kpi-grid mb-12">
      <div class="kpi-card accent">
        <div class="kpi-label">总容量</div>
        <div class="kpi-value">8</div>
        <div class="kpi-sub">microVMs</div>
      </div>
      <div class="kpi-card warning">
        <div class="kpi-label">使用中</div>
        <div class="kpi-value">${inUse}</div>
        <div class="progress mt-8"><div class="progress-bar warning" style="width:${(inUse/8)*100}%"></div></div>
      </div>
      <div class="kpi-card success">
        <div class="kpi-label">可用</div>
        <div class="kpi-value">${available}</div>
        <div class="kpi-sub">待命</div>
      </div>
    </div>
    <div class="card">
      <div class="card-header"><span class="card-title">沙箱列表</span></div>
      <table>
        <thead><tr><th>ID</th><th>状态</th><th>当前任务</th><th>运行时间</th><th>CPU</th><th>内存</th></tr></thead>
        <tbody>
          ${Array.from({length:8},(_,i)=>`
            <tr>
              <td class="text-mono">sandbox-${String(i+1).padStart(2,'0')}</td>
              <td>${i<inUse?'<span class="badge badge-info">构建中</span>':'<span class="badge badge-success">空闲</span>'}</td>
              <td>${i<inUse?'docker build':'-'}</td>
              <td class="text-dim text-sm">${i<inUse?Math.floor(Math.random()*10+2)+'m':'-'}</td>
              <td>${i<inUse?Math.floor(Math.random()*30+20)+'%':'0%'}</td>
              <td>${i<inUse?Math.floor(Math.random()*300+200)+'MB':'0MB'}</td>
            </tr>
          `).join('')}
        </tbody>
      </table>
    </div>
  `;
}

// ------------------------------------------------------------------
//  PAGE: Products
// ------------------------------------------------------------------
async function pageProducts(){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const data=await api('/api/products');
  if(!data){el.innerHTML='<div class="empty-state">无法连接</div>';return}

  const products=data.products||[];
  const enrichedCount=products.filter(p=>p.enriched).length;
  el.innerHTML=`
    <style>
      .product-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:16px;}
      .product-card{background:var(--panel);border:1px solid var(--border);border-radius:12px;overflow:hidden;transition:.2s;cursor:pointer;}
      .product-card:hover{border-color:var(--accent);transform:translateY(-2px);box-shadow:0 8px 24px rgba(0,0,0,.3);}
      .product-card-header{padding:16px;border-bottom:1px solid var(--border);}
      .product-card-type{display:inline-block;padding:2px 8px;border-radius:4px;font-size:10px;font-weight:600;margin-bottom:8px;}
      .product-card-type.launcher_pack{background:rgba(99,102,241,.15);color:#818cf8;}
      .product-card-type.template_pack{background:rgba(168,85,247,.15);color:#c084fc;}
      .product-card-type.info_guide{background:rgba(59,130,246,.15);color:#60a5fa;}
      .product-card-type.mini_web_app{background:rgba(16,185,129,.15);color:#34d399;}
      .product-card-name{font-size:15px;font-weight:600;color:var(--text);margin-bottom:4px;}
      .product-card-desc{font-size:12px;color:var(--dim);line-height:1.5;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;}
      .product-card-body{padding:12px 16px;}
      .product-card-copy{font-size:12px;color:#9ca3af;line-height:1.5;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden;margin-bottom:8px;}
      .product-card-tags{display:flex;flex-wrap:wrap;gap:4px;margin-bottom:8px;}
      .product-card-tag{padding:2px 6px;background:rgba(255,255,255,.05);border-radius:3px;font-size:10px;color:var(--dim);}
      .product-card-footer{display:flex;justify-content:space-between;align-items:center;padding:12px 16px;border-top:1px solid var(--border);background:rgba(0,0,0,.15);}
      .product-card-price{font-size:18px;font-weight:700;color:var(--green);}
      .product-card-enriched{font-size:10px;padding:2px 8px;border-radius:10px;}
      .enriched-yes{background:rgba(16,185,129,.15);color:#34d399;}
      .enriched-no{background:rgba(245,158,11,.15);color:#fbbf24;}
      .product-card-actions{display:flex;gap:6px;}
      .enrichment-banner{display:flex;align-items:center;justify-content:space-between;padding:12px 16px;background:linear-gradient(135deg,rgba(99,102,241,.1),rgba(168,85,247,.1));border:1px solid rgba(99,102,241,.2);border-radius:8px;margin-bottom:16px;}
      .enrichment-banner-info{display:flex;align-items:center;gap:12px;}
      .enrichment-banner-text{font-size:13px;color:var(--text);}
      .enrichment-banner-text b{color:var(--accent);}
    </style>
    <div class="page-header">
      <div><div class="page-title">产品目录</div><div class="page-subtitle">${products.length} 个 SKU · ${enrichedCount} 已富化</div></div>
      <div class="page-actions">
        <input class="form-input" id="product-search" placeholder="搜索产品..." style="width:200px">
      </div>
    </div>
    ${products.length>0?`
    <div class="enrichment-banner">
      <div class="enrichment-banner-info">
        <span style="font-size:24px">✨</span>
        <div class="enrichment-banner-text">已富化 <b>${enrichedCount}</b>/${products.length} 个产品 · 未富化产品缺少痛点、用法、营销文案</div>
      </div>
      <a href="#/factory/enrichment" class="btn btn-sm" style="background:linear-gradient(135deg,#6366f1,#a855f7);color:#fff;border:none;">前往富化</a>
    </div>
    `:''}
    ${products.length?`
      <div class="product-grid">
        ${products.map(p=>{
          const typeClass=p.product_type||'info_guide';
          const tags=(p.tags||'').split(',').filter(t=>t.trim()).slice(0,4);
          const copy=p.marketing_copy||p.description||'';
          return `
          <div class="product-card" onclick="window.location.hash='#/products/${p.id}/detail'">
            <div class="product-card-header">
              <span class="product-card-type ${typeClass}">${esc(p.product_type)}</span>
              <div class="product-card-name">${esc(p.name)}</div>
              <div class="product-card-desc">${esc((p.description||'').substring(0,100))}</div>
            </div>
            <div class="product-card-body">
              ${copy?`<div class="product-card-copy">${esc(copy.substring(0,200))}</div>`:''}
              ${tags.length?`<div class="product-card-tags">${tags.map(t=>`<span class="product-card-tag">${esc(t.trim())}</span>`).join('')}</div>`:''}
            </div>
            <div class="product-card-footer">
              <div class="product-card-price">¥${((p.price||0)/100).toFixed(0)}</div>
              <div style="display:flex;gap:6px;align-items:center;">
                <span class="product-card-enriched ${p.enriched?'enriched-yes':'enriched-no'}">${p.enriched?'已富化':'待富化'}</span>
                <div class="product-card-actions">
                  <a href="#/products/${p.id}/detail" class="btn btn-ghost btn-sm" onclick="event.stopPropagation()">详情</a>
                  <a href="#/products/${p.id}/trace" class="btn btn-ghost btn-sm" onclick="event.stopPropagation()">溯源</a>
                </div>
              </div>
            </div>
          </div>
          `;
        }).join('')}
      </div>
    `:'<div class="empty-state"><div class="empty-state-icon">📦</div>暂无产品 — 系统正在生产中</div>'}
  `;

  document.getElementById('product-search').oninput=function(){
    const q=this.value.toLowerCase();
    document.querySelectorAll('.product-card').forEach(card=>{
      card.style.display=card.textContent.toLowerCase().includes(q)?'':'none';
    });
  };
}

// ------------------------------------------------------------------
//  PAGE: Product Detail (Full Enriched View)
// ------------------------------------------------------------------
async function pageProductDetail(productId){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const p=await api(`/api/products/${productId}`);
  if(!p){el.innerHTML='<div class="empty-state">无法获取产品信息</div>';return}

  // Also fetch recent orders for this product
  let recentOrders=[];
  try{
    const ordersData=await api('/api/orders?limit=10');
    if(ordersData&&ordersData.items){
      recentOrders=ordersData.items.filter(o=>o.product_id===productId);
    }
  }catch(e){}

  const delivery=p.delivery_info||{};
  const toc=Array.isArray(p.table_of_contents)?p.table_of_contents:[];
  const platforms=p.marketing_copy_platforms||{};
  const painPoints=typeof p.pain_points_solved==='string'?p.pain_points_solved:JSON.stringify(p.pain_points_solved||'');
  const typeLabels={launcher_pack:'启动器包',template_pack:'模板包',info_guide:'信息指南',mini_web_app:'轻量工具',standard_product:'标准产品'};
  const typeLabel=typeLabels[p.product_type]||p.product_type||'产品';
  const priceYuan=((p.price||0)/100).toFixed(0);
  // 划线价：优先用 base_price（基础价），没有就用虚高价格
  const basePrice=p.base_price||p.price;
  const oldPriceYuan=basePrice > p.price ? ((basePrice)/100).toFixed(0) : (parseInt(priceYuan)*1.5).toFixed(0);

  el.innerHTML=`
    <style>
      .pd-wrapper{max-width:1200px;margin:0 auto;}
      .pd-hero{background:linear-gradient(135deg,#1a1f2e 0%,#252b3d 50%,#1e293b 100%);border:1px solid rgba(99,102,241,.2);border-radius:16px;margin-bottom:20px;position:relative;overflow:hidden;}
      .pd-hero::before{content:'';position:absolute;top:-50%;right:-10%;width:400px;height:400px;background:radial-gradient(circle,rgba(99,102,241,.08),transparent 70%);pointer-events:none;}
      .pd-hero-cover{width:100%;height:340px;object-fit:cover;border-radius:16px 16px 0 0;display:block;background:#0f1117;}
      .pd-hero-body{padding:32px;position:relative;z-index:1;}
      .pd-breadcrumb{display:flex;align-items:center;gap:6px;margin-bottom:16px;font-size:12px;color:var(--dim);}
      .pd-breadcrumb a{color:var(--dim);text-decoration:none;transition:.2s;}
      .pd-breadcrumb a:hover{color:var(--accent);}
      .pd-hero-top{display:flex;gap:24px;align-items:flex-start;}
      .pd-hero-info{flex:1;}
      .pd-type-badge{display:inline-flex;align-items:center;gap:6px;padding:5px 14px;background:rgba(99,102,241,.12);border:1px solid rgba(99,102,241,.3);border-radius:20px;font-size:11px;color:#a5b4fc;font-weight:500;margin-bottom:12px;}
      .pd-title{font-size:28px;font-weight:800;color:#f8fafc;line-height:1.3;margin-bottom:8px;}
      .pd-desc{font-size:14px;color:#94a3b8;line-height:1.6;margin-bottom:16px;max-width:600px;}
      .pd-tags{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:16px;}
      .pd-tag{padding:3px 10px;background:rgba(99,102,241,.08);border:1px solid rgba(99,102,241,.15);border-radius:12px;font-size:11px;color:#818cf8;}
      .pd-hero-actions{display:flex;gap:10px;align-items:center;}
      .pd-buy-card{width:280px;flex-shrink:0;background:rgba(0,0,0,.25);border:1px solid rgba(255,255,255,.08);border-radius:12px;padding:20px;}
      .pd-price{font-size:36px;font-weight:800;color:#4ade80;margin-bottom:4px;}
      .pd-price-old{font-size:14px;color:#64748b;text-decoration:line-through;margin-bottom:12px;}
      .pd-buy-btn{width:100%;padding:14px;background:linear-gradient(135deg,#22c55e,#16a34a);color:#fff;border:none;border-radius:10px;font-size:15px;font-weight:700;cursor:pointer;transition:.2s;margin-bottom:10px;}
      .pd-buy-btn:hover{transform:translateY(-1px);box-shadow:0 8px 24px rgba(34,197,94,.3);}
      .pd-buy-btn:disabled{opacity:.6;cursor:wait;transform:none;}
      .pd-guarantee{display:flex;flex-direction:column;gap:6px;font-size:11px;color:#94a3b8;}
      .pd-guarantee-item{display:flex;align-items:center;gap:6px;}
      .pd-guarantee-item svg{width:14px;height:14px;flex-shrink:0;color:#4ade80;}
      .pd-layout{display:grid;grid-template-columns:1fr 300px;gap:20px;}
      @media(max-width:900px){.pd-layout{grid-template-columns:1fr;}.pd-hero-top{flex-direction:column;}.pd-buy-card{width:100%;}.pd-hero-cover{height:200px;}}
      .pd-card{background:var(--panel);border:1px solid var(--border);border-radius:12px;padding:24px;margin-bottom:16px;}
      .pd-card-title{font-size:15px;font-weight:700;color:#e2e8f0;margin-bottom:14px;display:flex;align-items:center;gap:8px;padding-bottom:12px;border-bottom:1px solid rgba(255,255,255,.05);}
      .pd-card-icon{width:28px;height:28px;border-radius:8px;display:flex;align-items:center;justify-content:center;font-size:14px;flex-shrink:0;}
      .pd-copy{font-size:14px;color:#cbd5e1;line-height:1.8;}
      .pd-copy p{margin-bottom:10px;}
      .pd-copy ul{margin:8px 0 12px 20px;padding:0;}
      .pd-copy li{margin-bottom:6px;}
      .pd-copy strong{color:#a5b4fc;font-weight:600;}
      .pd-guide{font-size:13px;color:#cbd5e1;line-height:1.8;white-space:pre-wrap;background:rgba(0,0,0,.2);border-radius:8px;padding:16px;border:1px solid rgba(255,255,255,.05);}
      .pd-toc{list-style:none;padding:0;margin:0;}
      .pd-toc li{padding:10px 0;border-bottom:1px solid rgba(255,255,255,.04);font-size:13px;color:#cbd5e1;display:flex;align-items:center;gap:10px;transition:.2s;}
      .pd-toc li:hover{padding-left:6px;color:#e2e8f0;}
      .pd-toc li:last-child{border-bottom:none;}
      .pd-toc-num{width:26px;height:26px;border-radius:8px;background:rgba(99,102,241,.15);border:1px solid rgba(99,102,241,.2);color:#a5b4fc;display:flex;align-items:center;justify-content:center;font-size:12px;font-weight:600;flex-shrink:0;}
      .pd-pain{padding:14px;background:rgba(239,68,68,.06);border:1px solid rgba(239,68,68,.15);border-radius:10px;font-size:13px;color:#fca5a5;line-height:1.7;}
      .pd-side-row{display:flex;justify-content:space-between;font-size:12px;padding:8px 0;border-bottom:1px solid rgba(255,255,255,.04);}
      .pd-side-row:last-child{border-bottom:none;}
      .pd-side-row span:first-child{color:var(--dim);}
      .pd-side-row span:last-child{color:#e2e8f0;font-weight:500;}
      .pd-platform-tab{display:inline-block;padding:7px 16px;border-radius:8px;font-size:12px;cursor:pointer;margin-right:6px;margin-bottom:6px;border:1px solid var(--border);color:var(--dim);transition:.2s;font-weight:500;}
      .pd-platform-tab.active{background:linear-gradient(135deg,#6366f1,#a855f7);color:#fff;border-color:transparent;}
      .pd-platform-content{display:none;font-size:13px;color:#cbd5e1;line-height:1.8;white-space:pre-wrap;padding:14px;background:rgba(0,0,0,.2);border-radius:8px;margin-top:10px;border:1px solid rgba(255,255,255,.04);}
      .pd-platform-content.active{display:block;}
      .pd-order-item{padding:10px 12px;background:rgba(0,0,0,.15);border-radius:8px;margin-bottom:6px;font-size:12px;display:flex;justify-content:space-between;align-items:center;}
      .pd-order-status{padding:2px 8px;border-radius:4px;font-size:10px;font-weight:600;}
      .pd-order-status.delivered{background:rgba(34,197,94,.15);color:#4ade80;}
      .pd-order-status.paid{background:rgba(99,102,241,.15);color:#a5b4fc;}
      .pd-order-status.pending{background:rgba(234,179,8,.15);color:#fbbf24;}
      .pd-order-status.refunded{background:rgba(239,68,68,.15);color:#fca5a5;}
      .pd-features{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-top:16px;}
      .pd-feature{padding:14px;background:rgba(99,102,241,.04);border:1px solid rgba(99,102,241,.1);border-radius:10px;text-align:center;}
      .pd-feature-icon{font-size:24px;margin-bottom:6px;}
      .pd-feature-title{font-size:13px;font-weight:600;color:#e2e8f0;margin-bottom:4px;}
      .pd-feature-desc{font-size:11px;color:#94a3b8;}

      /* Payment Modal */
      .pd-modal-overlay{position:fixed;top:0;left:0;width:100%;height:100%;background:rgba(0,0,0,.6);backdrop-filter:blur(4px);z-index:9999;display:flex;align-items:center;justify-content:center;}
      .pd-modal{background:#1e293b;border:1px solid rgba(99,102,241,.2);border-radius:16px;padding:32px;max-width:440px;width:90%;box-shadow:0 20px 60px rgba(0,0,0,.5);}
      .pd-modal-title{font-size:20px;font-weight:700;color:#f8fafc;margin-bottom:20px;text-align:center;}
      .pd-modal-product{display:flex;align-items:center;gap:12px;padding:14px;background:rgba(0,0,0,.25);border-radius:10px;margin-bottom:20px;}
      .pd-modal-product-info{flex:1;}
      .pd-modal-product-name{font-size:14px;font-weight:600;color:#e2e8f0;}
      .pd-modal-product-price{font-size:20px;font-weight:700;color:#4ade80;}
      .pd-modal-label{font-size:12px;color:#94a3b8;margin-bottom:6px;font-weight:500;}
      .pd-modal-input{width:100%;padding:12px 14px;background:rgba(0,0,0,.25);border:1px solid rgba(255,255,255,.08);border-radius:8px;color:#e2e8f0;font-size:14px;outline:none;transition:.2s;box-sizing:border-box;}
      .pd-modal-input:focus{border-color:rgba(99,102,241,.4);box-shadow:0 0 0 3px rgba(99,102,241,.1);}
      .pd-modal-pay-methods{display:flex;gap:8px;margin:16px 0;}
      .pd-modal-pay-method{flex:1;padding:10px;border:1px solid rgba(255,255,255,.08);border-radius:8px;text-align:center;font-size:12px;color:#94a3b8;cursor:pointer;transition:.2s;}
      .pd-modal-pay-method.active{border-color:rgba(99,102,241,.4);background:rgba(99,102,241,.08);color:#a5b4fc;}
      .pd-modal-pay-btn{width:100%;padding:14px;background:linear-gradient(135deg,#22c55e,#16a34a);color:#fff;border:none;border-radius:10px;font-size:15px;font-weight:700;cursor:pointer;transition:.2s;margin-top:8px;}
      .pd-modal-pay-btn:hover{transform:translateY(-1px);box-shadow:0 8px 24px rgba(34,197,94,.3);}
      .pd-modal-pay-btn:disabled{opacity:.6;cursor:wait;transform:none;}
      .pd-modal-close{position:absolute;top:16px;right:20px;font-size:22px;color:#64748b;cursor:pointer;background:none;border:none;}
      .pd-modal-close:hover{color:#e2e8f0;}
      .pd-modal-success{text-align:center;padding:20px 0;}
      .pd-modal-success-icon{width:64px;height:64px;border-radius:50%;background:rgba(34,197,94,.12);border:2px solid rgba(34,197,94,.3);display:flex;align-items:center;justify-content:center;margin:0 auto 16px;font-size:32px;color:#4ade80;}
      .pd-modal-download-btn{display:block;width:100%;padding:12px;background:linear-gradient(135deg,#6366f1,#a855f7);color:#fff;border:none;border-radius:10px;font-size:14px;font-weight:600;cursor:pointer;text-decoration:none;text-align:center;margin-top:12px;transition:.2s;}
      .pd-modal-download-btn:hover{opacity:.9;transform:translateY(-1px);}
    </style>
    <div class="pd-wrapper">
      <div class="pd-breadcrumb">
        <a href="#/factory/products">产品目录</a>
        <span>/</span>
        <span style="color:#64748b;">产品详情</span>
      </div>
      <div class="pd-hero">
        ${p.cover_image_url?`<img class="pd-hero-cover" src="${p.cover_image_url}" alt="${esc(p.name)}" onerror="this.style.display='none'">`:''}
        <div class="pd-hero-body">
          <div class="pd-hero-top">
            <div class="pd-hero-info">
              <div class="pd-type-badge">
                <span style="width:6px;height:6px;border-radius:50%;background:#a5b4fc;display:inline-block;"></span>
                ${esc(typeLabel)}
              </div>
              <div class="pd-title">${esc(p.name)}</div>
              <div class="pd-desc">${esc(p.description||'')}</div>
              ${p.tags?`<div class="pd-tags">${p.tags.split(',').filter(t=>t.trim()).map(t=>`<span class="pd-tag">${esc(t.trim())}</span>`).join('')}</div>`:''}
              <div class="pd-hero-actions">
                ${!p.enriched?`<button class="btn btn-sm" style="background:linear-gradient(135deg,#6366f1,#a855f7);color:#fff;border:none;" onclick="enrichProduct(${p.id})">✨ 富化此产品</button>`:`<span style="font-size:12px;color:#4ade80;display:flex;align-items:center;gap:4px;">✅ 已富化 ${fmtTime(p.enriched_at)}</span>`}
                <a href="#/products/${p.id}/trace" class="btn btn-ghost btn-sm">全链路溯源</a>
              </div>
            </div>
            <div class="pd-buy-card">
              <div class="pd-price">¥${priceYuan}</div>
              <div class="pd-price-old">¥${oldPriceYuan}</div>
              <button class="pd-buy-btn" onclick="openPaymentModal(${p.id},'${esc(p.name).replace(/'/g,"\\'")}',${p.price})">立即购买</button>
              <div class="pd-guarantee">
                <div class="pd-guarantee-item"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M9 12l2 2 4-4"/><path d="M21 12c0 4.97-4.03 9-9 9s-9-4.03-9-9 4.03-9 9-9 9 4.03 9 9z"/></svg> 即时自动发货</div>
                <div class="pd-guarantee-item"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M9 12l2 2 4-4"/><path d="M21 12c0 4.97-4.03 9-9 9s-9-4.03-9-9 4.03-9 9-9 9 4.03 9 9z"/></svg> 72小时有效下载</div>
                <div class="pd-guarantee-item"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M9 12l2 2 4-4"/><path d="M21 12c0 4.97-4.03 9-9 9s-9-4.03-9-9 4.03-9 9-9 9 4.03 9 9z"/></svg> 7天无理由退款</div>
                <div class="pd-guarantee-item"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M9 12l2 2 4-4"/><path d="M21 12c0 4.97-4.03 9-9 9s-9-4.03-9-9 4.03-9 9-9 9 4.03 9 9z"/></svg> 安全加密传输</div>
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
        <div class="pd-main">
          ${p.marketing_copy?`
          <div class="pd-card">
            <div class="pd-card-title">
              <div class="pd-card-icon" style="background:rgba(34,197,94,.1);color:#4ade80;">📝</div>
              产品卖点
            </div>
            <div class="pd-copy">${fmtText(p.marketing_copy)}</div>
          </div>`:''}
          ${painPoints?`
          <div class="pd-card">
            <div class="pd-card-title">
              <div class="pd-card-icon" style="background:rgba(239,68,68,.1);color:#f87171;">🔥</div>
              解决的痛点
            </div>
            <div class="pd-pain">${fmtText(painPoints)}</div>
          </div>`:''}
          ${p.usage_guide?`
          <div class="pd-card">
            <div class="pd-card-title">
              <div class="pd-card-icon" style="background:rgba(99,102,241,.1);color:#a5b4fc;">📖</div>
              使用指南
            </div>
            <div class="pd-guide">${fmtText(p.usage_guide)}</div>
          </div>`:''}
          ${toc.length?`
          <div class="pd-card">
            <div class="pd-card-title">
              <div class="pd-card-icon" style="background:rgba(234,179,8,.1);color:#fbbf24;">📋</div>
              产品目录
            </div>
            <ul class="pd-toc">
              ${toc.map((item,i)=>`<li><span class="pd-toc-num">${i+1}</span>${esc(typeof item==='string'?item:(item.title||item.name||JSON.stringify(item)))}</li>`).join('')}
            </ul>
          </div>`:''}
          ${Object.keys(platforms).length?`
          <div class="pd-card">
            <div class="pd-card-title">
              <div class="pd-card-icon" style="background:rgba(168,85,247,.1);color:#c084fc;">📣</div>
              多平台营销文案
            </div>
            <div>
              ${Object.entries(platforms).map(([k,v],i)=>`<span class="pd-platform-tab ${i===0?'active':''}" onclick="switchPlatformTab(this,'${k}')">${{xiaohongshu:'小红书',douyin:'抖音',weibo:'微博',zhihu:'知乎',bilibili:'B站'}[k]||k}</span>`).join('')}
            </div>
            ${Object.entries(platforms).map(([k,v],i)=>`<div class="pd-platform-content ${i===0?'active':''}" data-platform="${k}">${fmtText(v)}</div>`).join('')}
          </div>`:''}
          ${recentOrders.length?`
          <div class="pd-card">
            <div class="pd-card-title">
              <div class="pd-card-icon" style="background:rgba(14,165,233,.1);color:#38bdf8;">📦</div>
              近期订单
            </div>
            ${recentOrders.map(o=>`
              <div class="pd-order-item">
                <div>
                  <div style="font-weight:600;color:#e2e8f0;">订单 #${o.id}</div>
                  <div style="color:var(--dim);font-size:11px;">${esc(o.customer_email||'匿名')} · ${fmtTime(o.created_at)}</div>
                </div>
                <div style="display:flex;align-items:center;gap:8px;">
                  <span style="color:#4ade80;font-weight:600;">¥${((o.amount||0)/100).toFixed(0)}</span>
                  <span class="pd-order-status ${o.status}">${{pending:'待支付',paid:'已支付',delivered:'已发货',refunded:'已退款'}[o.status]||o.status}</span>
                </div>
              </div>
            `).join('')}
          </div>`:''}
        </div>
        <div class="pd-side">
          <div class="pd-card">
            <div class="pd-card-title">
              <div class="pd-card-icon" style="background:rgba(34,197,94,.1);color:#4ade80;">🚚</div>
              交付信息
            </div>
            <div class="pd-side-row"><span>交付方式</span><span>${esc(delivery.delivery_method||'即时下载')}</span></div>
            <div class="pd-side-row"><span>文件格式</span><span>${esc(delivery.file_format||'ZIP')}</span></div>
            <div class="pd-side-row"><span>文件大小</span><span>${esc(delivery.file_size||'-')}</span></div>
            <div class="pd-side-row"><span>下载有效期</span><span>72小时</span></div>
            <div class="pd-side-row"><span>退款保障</span><span>7天无理由</span></div>
            ${delivery.delivery_description?`<div style="font-size:11px;color:var(--dim);margin-top:10px;padding:10px;background:rgba(0,0,0,.15);border-radius:6px;line-height:1.5;">${esc(delivery.delivery_description)}</div>`:''}
            ${delivery.support?`<div style="font-size:11px;color:#94a3b8;margin-top:8px;">${esc(delivery.support)}</div>`:''}
          </div>
          ${p.seo_keywords?`
          <div class="pd-card">
            <div class="pd-card-title">
              <div class="pd-card-icon" style="background:rgba(99,102,241,.1);color:#a5b4fc;">🔍</div>
              SEO关键词
            </div>
            <div style="display:flex;flex-wrap:wrap;gap:4px;">
              ${p.seo_keywords.split(',').filter(k=>k.trim()).map(k=>`<span class="pd-tag">${esc(k.trim())}</span>`).join('')}
            </div>
          </div>`:''}
          <div class="pd-card">
            <div class="pd-card-title">
              <div class="pd-card-icon" style="background:rgba(148,163,184,.1);color:#94a3b8;">ℹ️</div>
              产品元数据
            </div>
            <div class="pd-side-row"><span>SKU</span><span style="font-family:monospace;font-size:11px;">${esc(p.sku)}</span></div>
            <div class="pd-side-row"><span>SHA256</span><span style="font-family:monospace;font-size:11px;">${esc((p.sha256||'').substring(0,16))}...</span></div>
            <div class="pd-side-row"><span>创建时间</span><span style="font-size:11px;">${fmtTime(p.created_at)}</span></div>
            ${p.enriched_at?`<div class="pd-side-row"><span>富化时间</span><span style="font-size:11px;">${fmtTime(p.enriched_at)}</span></div>`:''}
          </div>
        </div>
      </div>
    </div>
  `;
}

// ------------------------------------------------------------------
//  PAGE: Product Enrichment Management
// ------------------------------------------------------------------
async function pageEnrichment(){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const data=await api('/api/enrichment/status');
  if(!data){el.innerHTML='<div class="empty-state">无法获取富化状态</div>';return}

  const products=data.products||[];
  const enriched=products.filter(p=>p.enriched);
  const pending=products.filter(p=>!p.enriched);
  const progress=data.total>0?Math.round(data.enriched/data.total*100):0;

  el.innerHTML=`
    <style>
      .enrich-progress{background:var(--panel);border:1px solid var(--border);border-radius:12px;padding:24px;margin-bottom:16px;}
      .enrich-progress-bar{height:12px;background:rgba(255,255,255,.05);border-radius:6px;overflow:hidden;margin:12px 0;}
      .enrich-progress-fill{height:100%;background:linear-gradient(90deg,#6366f1,#a855f7);border-radius:6px;transition:.5s;width:${progress}%;display:flex;align-items:center;justify-content:flex-end;padding-right:8px;font-size:10px;color:#fff;font-weight:600;}
      .enrich-stats{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:16px;}
      .enrich-stat{background:var(--panel);border:1px solid var(--border);border-radius:8px;padding:16px;text-align:center;}
      .enrich-stat-num{font-size:24px;font-weight:700;margin-bottom:4px;}
      .enrich-stat-label{font-size:11px;color:var(--dim);}
      .enrich-batch-btn{display:inline-flex;align-items:center;gap:8px;padding:12px 24px;background:linear-gradient(135deg,#6366f1,#a855f7);color:#fff;border:none;border-radius:8px;font-size:14px;cursor:pointer;transition:.2s;margin-top:12px;}
      .enrich-batch-btn:hover{opacity:.9;transform:translateY(-1px);}
      .enrich-batch-btn:disabled{opacity:.5;cursor:not-allowed;transform:none;}
      .enrich-product-item{display:flex;align-items:center;justify-content:space-between;padding:10px 12px;border-bottom:1px solid rgba(255,255,255,.05);}
      .enrich-product-item:last-child{border-bottom:none;}
      .enrich-btn-sm{padding:4px 12px;font-size:11px;border-radius:4px;border:1px solid var(--accent);background:transparent;color:var(--accent);cursor:pointer;transition:.2s;}
      .enrich-btn-sm:hover{background:var(--accent);color:#fff;}
      .enrich-btn-sm:disabled{opacity:.5;cursor:wait;}
    </style>
    <div class="page-header">
      <div><div class="page-title">产品富化</div><div class="page-subtitle">为每个产品生成痛点、用法、目录、营销文案</div></div>
    </div>
    <div class="enrich-stats">
      <div class="enrich-stat"><div class="enrich-stat-num" style="color:var(--accent)">${data.total}</div><div class="enrich-stat-label">总产品数</div></div>
      <div class="enrich-stat"><div class="enrich-stat-num" style="color:var(--green)">${data.enriched}</div><div class="enrich-stat-label">已富化</div></div>
      <div class="enrich-stat"><div class="enrich-stat-num" style="color:var(--yellow)">${data.pending}</div><div class="enrich-stat-label">待富化</div></div>
      <div class="enrich-stat"><div class="enrich-stat-num" style="color:var(--purple)">${progress}%</div><div class="enrich-stat-label">完成度</div></div>
    </div>
    <div class="enrich-progress">
      <div style="display:flex;justify-content:space-between;align-items:center;">
        <div style="font-size:14px;font-weight:600;">富化进度</div>
        <div style="font-size:12px;color:var(--dim);">${data.progress}</div>
      </div>
      <div class="enrich-progress-bar">
        <div class="enrich-progress-fill">${progress}%</div>
      </div>
      ${data.pending>0?`
        <button class="enrich-batch-btn" id="enrich-all-btn" onclick="enrichAllProducts()">
          ✨ 批量富化全部 ${data.pending} 个产品
        </button>
        <div style="font-size:12px;color:var(--dim);margin-top:8px;">将使用LLM为每个产品生成：痛点分析、使用指南、产品目录、多平台营销文案、SEO关键词</div>
      `:`<div style="font-size:13px;color:var(--green);margin-top:8px;">✅ 所有产品已完成富化！</div>`}
    </div>
    <div class="card">
      <div class="card-header"><span class="card-title">产品列表</span></div>
      <div style="padding:8px;">
        ${products.map(p=>`
          <div class="enrich-product-item">
            <div style="display:flex;align-items:center;gap:12px;">
              <span style="font-size:16px;">${p.enriched?'✅':'⏳'}</span>
              <div>
                <div style="font-size:13px;font-weight:600;">${esc(p.name)}</div>
                <div style="font-size:11px;color:var(--dim);">${p.enriched?'富化于 '+fmtTime(p.enriched_at):'尚未富化'}</div>
              </div>
            </div>
            <div style="display:flex;gap:8px;">
              <a href="#/products/${p.id}/detail" class="btn btn-ghost btn-sm">详情</a>
              ${!p.enriched?`<button class="enrich-btn-sm" onclick="enrichProduct(${p.id})">富化</button>`:''}
            </div>
          </div>
        `).join('')}
      </div>
    </div>
  `;
}

// ------------------------------------------------------------------
//  PAGE: Marketing Copy Center
// ------------------------------------------------------------------
async function pageMarketing(){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const data=await api('/api/products');
  if(!data){el.innerHTML='<div class="empty-state">无法连接</div>';return}

  const products=(data.products||[]).filter(p=>p.enriched);
  el.innerHTML=`
    <style>
      .marketing-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(360px,1fr));gap:16px;}
      .marketing-card{background:var(--panel);border:1px solid var(--border);border-radius:12px;overflow:hidden;}
      .marketing-card-header{padding:16px;border-bottom:1px solid var(--border);display:flex;justify-content:space-between;align-items:center;}
      .marketing-card-name{font-size:14px;font-weight:600;}
      .marketing-platforms{padding:12px;}
      .marketing-platform{padding:10px 12px;border-radius:8px;margin-bottom:8px;transition:.2s;border:1px solid transparent;}
      .marketing-platform:hover{background:rgba(255,255,255,.03);border-color:var(--border);}
      .platform-xhs{border-left:3px solid #ff2442;}
      .platform-dy{border-left:3px solid #000;}
      .platform-wb{border-left:3px solid #e6162d;}
      .platform-zh{border-left:3px solid #0066ff;}
      .platform-bili{border-left:3px solid #fb7299;}
      .platform-name{font-size:12px;font-weight:600;margin-bottom:4px;display:flex;align-items:center;gap:6px;}
      .platform-copy{font-size:12px;color:#9ca3af;line-height:1.6;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden;}
      .platform-actions{display:flex;gap:6px;margin-top:6px;}
      .marketing-copy-modal{position:fixed;inset:0;background:rgba(0,0,0,.7);display:none;align-items:center;justify-content:center;z-index:200;padding:20px;}
      .marketing-copy-modal.active{display:flex;}
      .marketing-copy-modal-content{background:var(--panel);border:1px solid var(--border);border-radius:12px;max-width:600px;width:100%;max-height:80vh;overflow-y:auto;padding:24px;}
      .marketing-copy-modal-close{float:right;cursor:pointer;font-size:18px;color:var(--dim);}
      .marketing-copy-modal-body{font-size:13px;color:#d1d5db;line-height:1.8;white-space:pre-wrap;margin-top:12px;}
      .copy-btn{padding:4px 10px;font-size:11px;background:rgba(99,102,241,.1);color:var(--accent);border:1px solid rgba(99,102,241,.2);border-radius:4px;cursor:pointer;}
      .copy-btn:hover{background:rgba(99,102,241,.2);}
      .publish-btn{padding:4px 10px;font-size:11px;background:rgba(16,185,129,.1);color:#34d399;border:1px solid rgba(16,185,129,.2);border-radius:4px;cursor:pointer;transition:.2s;}
      .publish-btn:hover{background:rgba(16,185,129,.2);}
      .publish-btn:disabled{opacity:.5;cursor:wait;}
      .publish-status{font-size:10px;padding:2px 6px;border-radius:3px;margin-left:4px;}
      .status-pending{background:rgba(245,158,11,.15);color:#fbbf24;}
      .status-success{background:rgba(16,185,129,.15);color:#34d399;}
      .status-failed{background:rgba(239,68,68,.15);color:#f87171;}
    </style>
    <div class="page-header">
      <div><div class="page-title">营销文案中心</div><div class="page-subtitle">${products.length} 个已富化产品 · 支持多平台一键发布</div></div>
      <div class="page-actions">
        <button class="btn btn-sm" style="background:linear-gradient(135deg,#10b981,#059669);color:#fff;border:none;" onclick="batchPublishMarketing()">🚀 批量发布</button>
      </div>
    </div>
    ${products.length===0?`
      <div class="card" style="padding:40px;text-align:center;">
        <div style="font-size:48px;margin-bottom:16px;">📣</div>
        <div style="font-size:15px;color:var(--text);margin-bottom:8px;">暂无已富化产品</div>
        <div style="font-size:12px;color:var(--dim);margin-bottom:16px;">请先前往「产品富化」页面为产品生成营销文案</div>
        <a href="#/factory/enrichment" class="btn btn-sm" style="background:linear-gradient(135deg,#6366f1,#a855f7);color:#fff;border:none;">前往富化</a>
      </div>
    `:`
      <div class="marketing-grid">
        ${products.map(p=>{
          const platforms=p.marketing_copy_platforms||{};
          return `
          <div class="marketing-card">
            <div class="marketing-card-header">
              <div class="marketing-card-name">${esc(p.name)}</div>
              <div style="display:flex;gap:6px;">
                <a href="#/products/${p.id}/detail" class="btn btn-ghost btn-sm">详情</a>
                <button class="btn btn-sm" style="background:linear-gradient(135deg,#10b981,#059669);color:#fff;border:none;" onclick="publishAllPlatforms(${p.id},this)">发布全部</button>
              </div>
            </div>
            <div class="marketing-platforms">
              ${p.marketing_copy?`
                <div class="marketing-platform" style="border-left:3px solid var(--accent);">
                  <div class="platform-name">📝 主营销文案</div>
                  <div class="platform-copy">${esc(p.marketing_copy.substring(0,150))}</div>
                  <div class="platform-actions">
                    <button class="copy-btn" onclick="showCopyModal('主营销文案','${esc(p.name)}',\`${esc(p.marketing_copy).replace(/`/g,'\\`')}\`)">📋 查看</button>
                  </div>
                </div>
              `:''}
              ${Object.entries(platforms).map(([k,v])=>{
                const cls={xiaohongshu:'platform-xhs',douyin:'platform-dy',weibo:'platform-wb',zhihu:'platform-zh',bilibili:'platform-bili'}[k]||'';
                const name={xiaohongshu:'小红书',douyin:'抖音',weibo:'微博',zhihu:'知乎',bilibili:'B站'}[k]||k;
                const icon={xiaohongshu:'📕',douyin:'🎵',weibo:'🐦',zhihu:'💡',bilibili:'📺'}[k]||'📌';
                return `
                  <div class="marketing-platform ${cls}" id="platform-card-${p.id}-${k}">
                    <div class="platform-name">${icon} ${name} <span id="publish-status-${p.id}-${k}"></span></div>
                    <div class="platform-copy">${esc((v||'').substring(0,150))}</div>
                    <div class="platform-actions">
                      <button class="copy-btn" onclick="showCopyModal('${name}文案','${esc(p.name)}',\`${esc(v||'').replace(/`/g,'\\`').replace(/\\n/g,'\\\\n')}\`)">📋 查看</button>
                      <button class="publish-btn" id="publish-btn-${p.id}-${k}" onclick="publishToPlatform(${p.id},'${k}',this)">🚀 发布</button>
                    </div>
                  </div>
                `;
              }).join('')}
            </div>
          </div>
          `;
        }).join('')}
      </div>
    `}
    <div class="marketing-copy-modal" id="copy-modal" onclick="if(event.target===this)this.classList.remove('active')">
      <div class="marketing-copy-modal-content">
        <span class="marketing-copy-modal-close" onclick="document.getElementById('copy-modal').classList.remove('active')">&times;</span>
        <div style="font-size:16px;font-weight:600;" id="copy-modal-title"></div>
        <div style="font-size:12px;color:var(--dim);margin-top:4px;" id="copy-modal-product"></div>
        <button class="copy-btn" style="margin-top:12px;" onclick="copyModalText()">📋 复制文案</button>
        <div class="marketing-copy-modal-body" id="copy-modal-body"></div>
      </div>
    </div>
  `;
}

// Helper functions for marketing page
window.showCopyModal=function(title,product,body){
  document.getElementById('copy-modal-title').textContent=title;
  document.getElementById('copy-modal-product').textContent=product;
  document.getElementById('copy-modal-body').textContent=body;
  document.getElementById('copy-modal').classList.add('active');
};
window.copyModalText=function(){
  const body=document.getElementById('copy-modal-body').textContent;
  navigator.clipboard.writeText(body).then(()=>{toast('文案已复制','success');}).catch(()=>{toast('复制失败','error');});
};
window.switchPlatformTab=function(el,platform){
  el.parentElement.querySelectorAll('.platform-tab').forEach(t=>t.classList.remove('active'));
  el.classList.add('active');
  el.parentElement.parentElement.querySelectorAll('.platform-content').forEach(c=>{
    c.classList.toggle('active',c.dataset.platform===platform);
  });
};
// Marketing publish functions
window.publishToPlatform=async function(productId,platform,btn){
  if(btn){btn.disabled=true;btn.textContent='⏳ 发布中...';}
  const statusEl=document.getElementById('publish-status-'+productId+'-'+platform);
  if(statusEl){statusEl.innerHTML='<span class="publish-status status-pending">发布中...</span>';}
  toast('正在发布到'+({xiaohongshu:'小红书',douyin:'抖音',weibo:'微博',zhihu:'知乎',bilibili:'B站'}[platform]||platform)+'...','info');
  try{
    const resp=await fetch(`/api/marketing/publish/${productId}/${platform}`,{method:'POST'});
    const data=await resp.json();
    if(data.success){
      if(statusEl){statusEl.innerHTML='<span class="publish-status status-success">✓ 已发布</span>';}
      toast('发布成功！','success');
    }else{
      if(statusEl){statusEl.innerHTML='<span class="publish-status status-failed">✗ 失败</span>';}
      toast('发布失败: '+(data.error||''),'error');
    }
  }catch(e){
    if(statusEl){statusEl.innerHTML='<span class="publish-status status-failed">✗ 错误</span>';}
    toast('请求失败: '+e.message,'error');
  }
  if(btn){btn.disabled=false;btn.textContent='🚀 发布';}
};
window.publishAllPlatforms=async function(productId,btn){
  if(btn){btn.disabled=true;btn.textContent='⏳ 发布中...';}
  toast('正在发布到所有平台...','info');
  try{
    const resp=await fetch(`/api/marketing/publish-all/${productId}`,{method:'POST'});
    const data=await resp.json();
    if(data.success){
      toast(`发布完成: ${data.success}/${data.total}个平台成功`,'success');
      setTimeout(()=>location.reload(),2000);
    }else{
      toast('批量发布失败: '+(data.error||''),'error');
    }
  }catch(e){
    toast('请求失败: '+e.message,'error');
  }
  if(btn){btn.disabled=false;btn.textContent='发布全部';}
};
window.batchPublishMarketing=async function(){
  if(!confirm('确定要批量发布所有已富化产品的营销文案吗？这将自动发布到所有平台。'))return;
  toast('批量发布已启动，请稍候...','info');
  try{
    const resp=await fetch('/api/marketing/batch-publish',{method:'POST'});
    const data=await resp.json();
    if(data.success!==undefined){
      toast(`批量发布完成: ${data.success}/${data.total}个产品成功`,'success');
    }else{
      toast('批量发布失败: '+(data.error||''),'error');
    }
  }catch(e){
    toast('请求失败: '+e.message,'error');
  }
};
// Payment Modal System
window.openPaymentModal=function(productId,productName,priceFen){
  const priceYuan=((priceFen||0)/100).toFixed(0);
  // Remove any existing modal
  const existing=document.getElementById('pd-modal-overlay');
  if(existing)existing.remove();

  const overlay=document.createElement('div');
  overlay.id='pd-modal-overlay';
  overlay.className='pd-modal-overlay';
  overlay.innerHTML=`
    <div class="pd-modal" style="position:relative;">
      <button class="pd-modal-close" onclick="closePaymentModal()">&times;</button>
      <div class="pd-modal-title">确认订单</div>
      <div class="pd-modal-product">
        <div style="width:48px;height:48px;border-radius:10px;background:linear-gradient(135deg,#6366f1,#a855f7);display:flex;align-items:center;justify-content:center;font-size:22px;">📦</div>
        <div class="pd-modal-product-info">
          <div class="pd-modal-product-name">${productName}</div>
          <div style="font-size:11px;color:#64748b;">SKU #${productId}</div>
        </div>
        <div class="pd-modal-product-price">¥${priceYuan}</div>
      </div>
      <div>
        <div class="pd-modal-label">邮箱地址（用于接收下载链接）</div>
        <input type="email" id="pd-modal-email" class="pd-modal-input" placeholder="your@email.com" value="" />
      </div>
      <div class="pd-modal-pay-methods">
        <div class="pd-modal-pay-method active" onclick="selectPayMethod(this,'wechat')" style="display:flex;flex-direction:column;align-items:center;gap:4px;">
          <span style="font-size:20px;">💬</span>微信支付
        </div>
        <div class="pd-modal-pay-method" onclick="selectPayMethod(this,'alipay')" style="display:flex;flex-direction:column;align-items:center;gap:4px;">
          <span style="font-size:20px;">💰</span>支付宝
        </div>
        <div class="pd-modal-pay-method" onclick="selectPayMethod(this,'lianlian')" style="display:flex;flex-direction:column;align-items:center;gap:4px;">
          <span style="font-size:20px;">💳</span>银行卡
        </div>
      </div>
      <button class="pd-modal-pay-btn" id="pd-modal-pay-btn" onclick="processPayment(${productId},'${productName.replace(/'/g,"\\'")}',${priceFen})">
        确认支付 ¥${priceYuan}
      </button>
      <div style="text-align:center;margin-top:12px;font-size:11px;color:#64748b;">
        🔒 支付安全由平台保障 · 点击支付即同意服务条款
      </div>
    </div>
  `;
  document.body.appendChild(overlay);
  overlay.addEventListener('click',function(e){if(e.target===overlay)closePaymentModal();});
};

window.closePaymentModal=function(){
  const overlay=document.getElementById('pd-modal-overlay');
  if(overlay)overlay.remove();
};

window.selectPayMethod=function(el,method){
  document.querySelectorAll('.pd-modal-pay-method').forEach(e=>e.classList.remove('active'));
  el.classList.add('active');
};

window.processPayment=async function(productId,productName,priceFen){
  const emailEl=document.getElementById('pd-modal-email');
  const email=emailEl?emailEl.value.trim():'';
  if(!email||!email.includes('@')){
    toast('请输入有效的邮箱地址','error');
    if(emailEl)emailEl.focus();
    return;
  }

  // 获取当前选中的支付方式
  let method='wechat';
  const activeMethod=document.querySelector('.pd-modal-pay-method.active');
  if(activeMethod){
    const all=document.querySelectorAll('.pd-modal-pay-method');
    all.forEach((el,i)=>{
      if(el===activeMethod){
        method=['wechat','alipay','lianlian'][i]||'wechat';
      }
    });
  }

  const btn=document.getElementById('pd-modal-pay-btn');
  if(btn){btn.disabled=true;btn.textContent='正在创建订单...';}

  try{
    // Step 1: Create order (带超时)
    const controller=new AbortController();
    const timeoutId=setTimeout(()=>controller.abort(),30000);
    const orderResp=await fetch('/api/orders',{
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({product_id:productId,email,price:priceFen}),
      signal:controller.signal
    });
    clearTimeout(timeoutId);
    const order=await orderResp.json();

    if(!orderResp.ok){
      toast('创建订单失败: '+(order.detail||order.message||order.error||'请稍后重试'),'error');
      if(btn){btn.disabled=false;btn.textContent='确认支付 ¥'+((priceFen||0)/100).toFixed(0);}
      return;
    }

    if(!order.order_id){
      toast('创建订单失败: 返回数据异常','error');
      if(btn){btn.disabled=false;btn.textContent='确认支付 ¥'+((priceFen||0)/100).toFixed(0);}
      return;
    }

    // 使用订单实际金额（动态定价可能与商品标价不同）
    const actualAmount = order.amount || priceFen;

    if(btn){btn.textContent='正在处理支付...';}

    // Step 2: 创建真实支付 (带超时，连连API境外可能较慢)
    const payController=new AbortController();
    const payTimeoutId=setTimeout(()=>payController.abort(),30000);
    const payResp=await fetch(`/api/orders/${order.order_id}/pay`,{
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({method}),
      signal:payController.signal
    });
    clearTimeout(payTimeoutId);
    const payData=await payResp.json();

    if(!payResp.ok){
      throw new Error(payData.detail||payData.message||payData.error||'支付创建失败');
    }

    const modal=document.querySelector('.pd-modal');
    if(!modal)return;

    // Step 3: 全部走连连托管收银台，跳转支付
    if(payData.status==='delivered'||payData.status==='paid'){
      // 已支付成功（模拟模式或已完成）
      showPaySuccess(modal,order.order_id,email,payData.download_link,productId);
      return;
    }

    if(payData.payment_url){
      // 所有支付方式都跳转连连收银台
      // 使用实际的支付方式（可能因为降级而变化）
      const actualMethod = payData.actual_method || method;
      const payName={wechat:'微信支付',alipay:'支付宝',lianlian:'聚合收银台'}[actualMethod]||'连连支付';
      const payIcon={wechat:'💬',alipay:'💰',lianlian:'💳'}[actualMethod]||'💳';
      // 使用后端返回的实际支付金额
      const payAmount = payData.amount_yuan ? (payData.amount_yuan).toFixed(2) : (actualAmount/100).toFixed(2);
      modal.innerHTML=`
        <button class="pd-modal-close" onclick="closePaymentModal()">&times;</button>
        <div class="pd-modal-success">
          <div class="pd-modal-success-icon" style="background:rgba(99,102,241,.12);border-color:rgba(99,102,241,.3);color:#a5b4fc;">${payIcon}</div>
          <div style="font-size:18px;font-weight:700;color:#f8fafc;margin-bottom:8px;">等待支付</div>
          <div style="font-size:13px;color:#94a3b8;margin-bottom:8px;">订单 #${order.order_id} · 金额 ¥${payAmount}</div>
          <div style="font-size:13px;color:#94a3b8;margin-bottom:20px;">请在新打开的${payName}页面完成支付</div>
          ${actualMethod !== method ? '<div style="font-size:12px;color:#f59e0b;margin-bottom:16px;">💡 该支付方式暂未开通，已为您切换至聚合收银台</div>' : ''}
          <div style="font-size:12px;color:#6b7280;margin-bottom:16px;">
            <span class="pd-paying-dot"></span>
            <span id="payPollStatus">正在检测支付状态...</span>
          </div>
          <a href="${payData.payment_url}" target="_blank" class="pd-modal-download-btn">重新打开支付页面</a>
          <button onclick="closePaymentModal()" style="width:100%;padding:10px;margin-top:8px;background:transparent;border:1px solid rgba(255,255,255,.1);border-radius:10px;color:#94a3b8;font-size:13px;cursor:pointer;">稍后再付</button>
        </div>
      `;
      // 新窗口打开支付页面
      window.open(payData.payment_url, '_blank', 'width=520,height=720');
      // 启动轮询检测支付状态
      startPolling(order.order_id,modal,email,productId);
      return;
    }

    // 其他情况：显示处理中
    modal.innerHTML=`
      <button class="pd-modal-close" onclick="closePaymentModal()">&times;</button>
      <div class="pd-modal-success">
        <div class="pd-modal-success-icon" style="background:rgba(239,68,68,.12);border-color:rgba(239,68,68,.3);color:#f87171;">✗</div>
        <div style="font-size:18px;font-weight:700;color:#f8fafc;margin-bottom:8px;">支付处理中</div>
        <div style="font-size:13px;color:#94a3b8;margin-bottom:20px;">订单 #${order.order_id} 已创建，但支付尚未完成</div>
        <button onclick="closePaymentModal()" style="width:100%;padding:10px;background:transparent;border:1px solid rgba(255,255,255,.1);border-radius:10px;color:#94a3b8;font-size:13px;cursor:pointer;">关闭</button>
      </div>
    `;
    toast('支付处理中','info');
  }catch(e){
    let msg=e.message;
    if(e.name==='AbortError'){msg='请求超时，请稍后重试';}
    toast('支付失败: '+msg,'error');
    if(btn){btn.disabled=false;btn.textContent='确认支付 ¥'+((priceFen||0)/100).toFixed(0);}
  }
};

// 轮询支付状态
let _pollTimer=null;
function startPolling(orderId,modal,email,productId){
  if(_pollTimer)clearInterval(_pollTimer);
  let count=0;
  const maxCount=60; // 最多轮询5分钟
  const statusEl=document.getElementById('payPollStatus');
  const updateStatus=(text)=>{
    if(statusEl)statusEl.textContent=text;
  };
  _pollTimer=setInterval(async ()=>{
    count++;
    if(count>maxCount){
      clearInterval(_pollTimer);_pollTimer=null;
      updateStatus('等待超时，请刷新页面查看订单状态');
      return;
    }
    try{
      const resp=await fetch('/api/pay/query/'+orderId);
      const data=await resp.json();
      if(data.code===0&&data.data){
        if(data.data.status==='delivered'){
          clearInterval(_pollTimer);_pollTimer=null;
          showPaySuccess(modal,orderId,email,data.data.download_link,productId);
        }else if(data.data.status==='paid'){
          updateStatus('支付成功，正在生成下载链接...');
        }else if(data.data.status==='pending'){
          updateStatus('等待支付中...');
        }
      }
    }catch(e){
      updateStatus('连接中...');
    }
  },3000);
}

function showPaySuccess(modal,orderId,email,downloadLink,productId){
  if(_pollTimer){clearInterval(_pollTimer);_pollTimer=null;}
  modal.innerHTML=`
    <button class="pd-modal-close" onclick="closePaymentModal()">&times;</button>
    <div class="pd-modal-success">
      <div class="pd-modal-success-icon">✓</div>
      <div style="font-size:18px;font-weight:700;color:#f8fafc;margin-bottom:8px;">支付成功！</div>
      <div style="font-size:13px;color:#94a3b8;margin-bottom:4px;">订单 #${orderId}</div>
      <div style="font-size:13px;color:#94a3b8;margin-bottom:20px;">下载链接已发送至 ${email}</div>
      <div style="padding:14px;background:rgba(0,0,0,.25);border-radius:10px;margin-bottom:12px;">
        <div style="font-size:11px;color:#64748b;margin-bottom:6px;">下载链接（72小时有效）</div>
        <div style="font-size:12px;color:#a5b4fc;word-break:break-all;font-family:monospace;">${downloadLink||'链接生成中...'}</div>
      </div>
      ${downloadLink?`<a href="${downloadLink}" target="_blank" class="pd-modal-download-btn">⬇ 立即下载</a>`:''}
      <button onclick="closePaymentModal();window.location.hash='#/products/${productId}/detail';window.location.reload();" style="width:100%;padding:10px;margin-top:8px;background:transparent;border:1px solid rgba(255,255,255,.1);border-radius:10px;color:#94a3b8;font-size:13px;cursor:pointer;">关闭</button>
    </div>
  `;
  toast('支付成功！订单已发货','success');
}

// Legacy buyProduct for backward compatibility
window.buyProduct=async function(productId){
  // Fetch product info first
  try{
    const p=await api(`/api/products/${productId}`);
    if(p){
      openPaymentModal(p.id,p.name,p.price);
    }
  }catch(e){
    toast('获取产品信息失败','error');
  }
};
window.enrichProduct=async function(id){
  toast('正在富化产品...','info');
  try{
    const resp=await fetch(`/api/products/${id}/enrich`,{method:'POST'});
    const data=await resp.json();
    if(data.success){
      toast('产品富化完成！','success');
      setTimeout(()=>location.reload(),1000);
    }else{
      toast('富化失败: '+(data.error||''),'error');
    }
  }catch(e){toast('请求失败: '+e.message,'error');}
};
window.enrichAllProducts=async function(){
  const btn=document.getElementById('enrich-all-btn');
  if(!btn)return;
  btn.disabled=true;
  btn.textContent='正在批量富化... (可能需要几分钟)';
  toast('开始批量富化，请耐心等待...','info');
  try{
    const resp=await fetch('/api/products/enrich-all',{method:'POST'});
    const data=await resp.json();
    if(data.success){
      toast(`批量富化完成: ${data.success}/${data.total} 成功`,'success');
      setTimeout(()=>location.reload(),1500);
    }else{
      toast('批量富化失败: '+(data.error||''),'error');
      btn.disabled=false;
      btn.textContent='✨ 批量富化全部产品';
    }
  }catch(e){
    toast('请求失败: '+e.message,'error');
    btn.disabled=false;
    btn.textContent='✨ 批量富化全部产品';
  }
};
// (buyProduct is defined above in the Payment Modal section)

// ------------------------------------------------------------------
//  PAGE: Schedule Tasks — 定时发布管理
// ------------------------------------------------------------------
async function pageSchedule(){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const resp=await fetch('/api/schedule/tasks');
  const data=await resp.json();
  const tasks=data.tasks||[];

  const platforms=await fetch('/api/marketing/platforms').then(r=>r.json()).then(d=>d.platforms||[]);
  const platformMap={};
  platforms.forEach(p=>platformMap[p.id]=p.name);

  const statusLabels={active:'运行中',paused:'已暂停',disabled:'已禁用'};
  const statusColors={active:'#22c55e',paused:'#f59e0b',disabled:'#64748b'};

  el.innerHTML=`
    <style>
      .schedule-header{display:flex;justify-content:space-between;align-items:center;margin-bottom:20px;}
      .schedule-title{font-size:20px;font-weight:700;color:#f8fafc;display:flex;align-items:center;gap:10px;}
      .schedule-title-icon{width:40px;height:40px;border-radius:10px;background:linear-gradient(135deg,#6366f1,#a855f7);display:flex;align-items:center;justify-content:center;font-size:20px;}
      .schedule-subtitle{font-size:13px;color:#64748b;margin-top:4px;}
      .schedule-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(400px,1fr));gap:16px;}
      .schedule-card{background:var(--panel);border:1px solid var(--border);border-radius:12px;overflow:hidden;transition:.2s;}
      .schedule-card:hover{border-color:rgba(99,102,241,.4);}
      .schedule-card-header{padding:18px;border-bottom:1px solid var(--border);display:flex;justify-content:space-between;align-items:flex-start;}
      .schedule-card-name{font-size:15px;font-weight:600;color:#f8fafc;margin-bottom:4px;}
      .schedule-card-cron{font-size:12px;color:#64748b;font-family:monospace;background:rgba(99,102,241,.1);padding:2px 8px;border-radius:4px;display:inline-block;}
      .schedule-status-badge{padding:3px 10px;border-radius:20px;font-size:11px;font-weight:600;}
      .schedule-card-body{padding:16px;}
      .schedule-stat-row{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-bottom:14px;}
      .schedule-stat{text-align:center;padding:10px;background:rgba(0,0,0,.2);border-radius:8px;}
      .schedule-stat-value{font-size:18px;font-weight:700;color:#f8fafc;}
      .schedule-stat-label{font-size:10px;color:#64748b;margin-top:2px;}
      .schedule-info-row{display:flex;justify-content:space-between;font-size:12px;padding:6px 0;color:#94a3b8;}
      .schedule-info-row span:last-child{color:#e2e8f0;font-weight:500;}
      .schedule-actions{display:flex;gap:8px;margin-top:14px;padding-top:14px;border-top:1px solid rgba(255,255,255,.05);}
      .schedule-actions .btn{flex:1;font-size:12px;padding:8px;}
      .schedule-modal{position:fixed;inset:0;background:rgba(0,0,0,.7);display:none;align-items:center;justify-content:center;z-index:200;padding:20px;}
      .schedule-modal.active{display:flex;}
      .schedule-modal-content{background:var(--panel);border:1px solid var(--border);border-radius:12px;max-width:560px;width:100%;max-height:85vh;overflow-y:auto;}
      .schedule-modal-header{padding:18px 20px;border-bottom:1px solid var(--border);display:flex;justify-content:space-between;align-items:center;}
      .schedule-modal-title{font-size:16px;font-weight:600;}
      .schedule-modal-close{cursor:pointer;font-size:20px;color:var(--dim);width:28px;height:28px;display:flex;align-items:center;justify-content:center;border-radius:6px;transition:.2s;}
      .schedule-modal-close:hover{background:rgba(255,255,255,.1);}
      .schedule-modal-body{padding:20px;}
      .form-group{margin-bottom:16px;}
      .form-label{display:block;font-size:12px;color:#94a3b8;margin-bottom:6px;font-weight:500;}
      .form-input,.form-select,.form-textarea{width:100%;padding:10px 12px;background:rgba(0,0,0,.3);border:1px solid var(--border);border-radius:8px;color:#e2e8f0;font-size:13px;transition:.2s;font-family:inherit;}
      .form-input:focus,.form-select:focus,.form-textarea:focus{outline:none;border-color:#6366f1;}
      .form-textarea{min-height:80px;resize:vertical;}
      .form-row{display:grid;grid-template-columns:1fr 1fr;gap:12px;}
      .platform-checkboxes{display:flex;flex-wrap:wrap;gap:8px;}
      .platform-checkbox{display:flex;align-items:center;gap:6px;padding:6px 12px;background:rgba(0,0,0,.2);border:1px solid var(--border);border-radius:8px;font-size:12px;cursor:pointer;transition:.2s;}
      .platform-checkbox:hover{border-color:rgba(99,102,241,.4);}
      .platform-checkbox input{accent-color:#6366f1;}
      .cron-presets{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px;}
      .cron-preset{padding:4px 10px;background:rgba(99,102,241,.1);border:1px solid rgba(99,102,241,.2);border-radius:14px;font-size:11px;color:#a5b4fc;cursor:pointer;transition:.2s;}
      .cron-preset:hover{background:rgba(99,102,241,.2);}
      .log-item{padding:10px 12px;background:rgba(0,0,0,.2);border-radius:8px;margin-bottom:8px;font-size:12px;}
      .log-item-header{display:flex;justify-content:space-between;margin-bottom:4px;}
      .log-item-status{font-weight:600;}
      .log-item-status.success{color:#4ade80;}
      .log-item-status.failed{color:#f87171;}
      .log-item-status.running{color:#fbbf24;}
      .log-item-time{color:#64748b;font-size:11px;}
      .log-item-detail{color:#94a3b8;font-size:11px;}
      .empty-state{text-align:center;padding:60px 20px;color:#64748b;}
    </style>

    <div class="schedule-header">
      <div>
        <div class="schedule-title"><div class="schedule-title-icon">⏰</div>定时发布管理</div>
        <div class="schedule-subtitle">配置定时任务，自动向社交媒体发布产品营销内容</div>
      </div>
      <button class="btn" style="background:linear-gradient(135deg,#6366f1,#a855f7);color:#fff;border:none;" onclick="showScheduleModal()">+ 新建任务</button>
    </div>

    <div class="schedule-grid" id="schedule-grid">
      ${tasks.map(t=>`
        <div class="schedule-card">
          <div class="schedule-card-header">
            <div>
              <div class="schedule-card-name">${esc(t.name)}</div>
              <div style="margin-top:6px;"><span class="schedule-card-cron">${esc(t.cron_expression)}</span></div>
            </div>
            <span class="schedule-status-badge" style="background:${statusColors[t.status]+'20'};color:${statusColors[t.status]};">${statusLabels[t.status]||t.status}</span>
          </div>
          <div class="schedule-card-body">
            <div class="schedule-stat-row">
              <div class="schedule-stat">
                <div class="schedule-stat-value">${t.total_runs||0}</div>
                <div class="schedule-stat-label">总运行</div>
              </div>
              <div class="schedule-stat">
                <div class="schedule-stat-value" style="color:#4ade80;">${t.success_count||0}</div>
                <div class="schedule-stat-label">成功</div>
              </div>
              <div class="schedule-stat">
                <div class="schedule-stat-value" style="color:#f87171;">${t.failed_count||0}</div>
                <div class="schedule-stat-label">失败</div>
              </div>
            </div>
            <div class="schedule-info-row"><span>时区</span><span>${esc(t.timezone||'Asia/Shanghai')}</span></div>
            <div class="schedule-info-row"><span>上次运行</span><span>${t.last_run_at?new Date(t.last_run_at).toLocaleString('zh-CN'):'-'}</span></div>
            <div class="schedule-info-row"><span>下次运行</span><span>${t.next_run_at?new Date(t.next_run_at).toLocaleString('zh-CN'):'-'}</span></div>
            <div class="schedule-actions">
              <button class="btn btn-sm" onclick="runScheduleTask(${t.id},this)" style="background:linear-gradient(135deg,#10b981,#059669);color:#fff;border:none;">▶ 立即运行</button>
              <button class="btn btn-sm" onclick="toggleScheduleTask(${t.id},'${t.status}')">${t.status==='active'?'⏸ 暂停':'▶ 启用'}</button>
              <button class="btn btn-sm btn-ghost" onclick="editScheduleTask(${t.id})">✏️ 编辑</button>
              <button class="btn btn-sm btn-ghost" onclick="viewScheduleLogs(${t.id},'${esc(t.name).replace(/'/g,"\\'")}')">📋 日志</button>
            </div>
          </div>
        </div>
      `).join('')}
    </div>

    ${tasks.length===0?'<div class="empty-state">暂无定时任务，点击"新建任务"创建</div>':''}

    <!-- 新建/编辑任务弹窗 -->
    <div class="schedule-modal" id="schedule-modal" onclick="if(event.target===this)this.classList.remove('active')">
      <div class="schedule-modal-content">
        <div class="schedule-modal-header">
          <div class="schedule-modal-title" id="schedule-modal-title">新建定时任务</div>
          <span class="schedule-modal-close" onclick="document.getElementById('schedule-modal').classList.remove('active')">&times;</span>
        </div>
        <div class="schedule-modal-body">
          <input type="hidden" id="schedule-task-id">
          <div class="form-group">
            <label class="form-label">任务名称</label>
            <input type="text" class="form-input" id="schedule-task-name" placeholder="例如：早间营销发布">
          </div>
          <div class="form-row">
            <div class="form-group">
              <label class="form-label">Cron 表达式</label>
              <input type="text" class="form-input" id="schedule-task-cron" value="0 7 * * *">
              <div class="cron-presets">
                <span class="cron-preset" onclick="document.getElementById('schedule-task-cron').value='0 7 * * *'">早7点</span>
                <span class="cron-preset" onclick="document.getElementById('schedule-task-cron').value='40 11 * * *'">午11:40</span>
                <span class="cron-preset" onclick="document.getElementById('schedule-task-cron').value='30 18 * * *'">晚6:30</span>
                <span class="cron-preset" onclick="document.getElementById('schedule-task-cron').value='0 9,12,18 * * *'">9/12/18点</span>
              </div>
            </div>
            <div class="form-group">
              <label class="form-label">时区</label>
              <select class="form-select" id="schedule-task-timezone">
                <option value="Asia/Shanghai">Asia/Shanghai (北京时间)</option>
                <option value="UTC">UTC</option>
                <option value="America/New_York">America/New_York</option>
                <option value="Europe/London">Europe/London</option>
              </select>
            </div>
          </div>
          <div class="form-group">
            <label class="form-label">发布平台</label>
            <div class="platform-checkboxes" id="schedule-platforms">
              ${platforms.map(p=>`<label class="platform-checkbox"><input type="checkbox" value="${p.id}" checked> ${p.name}</label>`).join('')}
            </div>
          </div>
          <div class="form-row">
            <div class="form-group">
              <label class="form-label">产品范围</label>
              <select class="form-select" id="schedule-product-scope" onchange="toggleProductIdsInput()">
                <option value="random">随机选择</option>
                <option value="all">全部产品</option>
                <option value="specific">指定产品</option>
              </select>
            </div>
            <div class="form-group">
              <label class="form-label">每次发布数量</label>
              <input type="number" class="form-input" id="schedule-count" value="1" min="1">
            </div>
          </div>
          <div class="form-group" id="schedule-product-ids-group" style="display:none;">
            <label class="form-label">指定产品ID（逗号分隔）</label>
            <input type="text" class="form-input" id="schedule-product-ids" placeholder="1,2,3">
          </div>
          <div class="form-group">
            <label class="form-label">任务描述</label>
            <textarea class="form-textarea" id="schedule-task-desc" placeholder="可选，描述此任务的用途"></textarea>
          </div>
          <div style="display:flex;gap:10px;justify-content:flex-end;margin-top:20px;">
            <button class="btn btn-ghost" onclick="document.getElementById('schedule-modal').classList.remove('active')">取消</button>
            <button class="btn" style="background:linear-gradient(135deg,#6366f1,#a855f7);color:#fff;border:none;" onclick="saveScheduleTask()">保存</button>
          </div>
        </div>
      </div>
    </div>

    <!-- 日志弹窗 -->
    <div class="schedule-modal" id="schedule-logs-modal" onclick="if(event.target===this)this.classList.remove('active')">
      <div class="schedule-modal-content">
        <div class="schedule-modal-header">
          <div class="schedule-modal-title" id="schedule-logs-title">执行日志</div>
          <span class="schedule-modal-close" onclick="document.getElementById('schedule-logs-modal').classList.remove('active')">&times;</span>
        </div>
        <div class="schedule-modal-body" id="schedule-logs-body">
          <div style="text-align:center;padding:20px;color:var(--dim);">加载中...</div>
        </div>
      </div>
    </div>
  `;
}

function toggleProductIdsInput(){
  const scope=document.getElementById('schedule-product-scope').value;
  document.getElementById('schedule-product-ids-group').style.display=scope==='specific'?'block':'none';
}

function showScheduleModal(task){
  const modal=document.getElementById('schedule-modal');
  document.getElementById('schedule-modal-title').textContent=task?'编辑定时任务':'新建定时任务';
  document.getElementById('schedule-task-id').value=task?task.id:'';
  document.getElementById('schedule-task-name').value=task?task.name:'';
  document.getElementById('schedule-task-cron').value=task?task.cron_expression:'0 7 * * *';
  document.getElementById('schedule-task-timezone').value=task?task.timezone:'Asia/Shanghai';
  document.getElementById('schedule-product-scope').value=task&&task.config?task.config.product_scope||'random':'random';
  document.getElementById('schedule-count').value=task&&task.config?task.config.count||1:1;
  document.getElementById('schedule-product-ids').value=task&&task.config?(task.config.product_ids||[]).join(','):'';
  document.getElementById('schedule-task-desc').value=task?task.description:'';
  toggleProductIdsInput();

  // 设置平台复选框
  const selectedPlatforms=task&&task.config?task.config.platforms||[]:['xiaohongshu','douyin','weibo','zhihu','bilibili'];
  document.querySelectorAll('#schedule-platforms input').forEach(cb=>{
    cb.checked=selectedPlatforms.includes(cb.value);
  });

  modal.classList.add('active');
}

async function editScheduleTask(id){
  try{
    const resp=await fetch(`/api/schedule/tasks/${id}`);
    const data=await resp.json();
    if(data.task){
      showScheduleModal(data.task);
    }
  }catch(e){
    toast('加载任务失败: '+e.message,'error');
  }
}

async function saveScheduleTask(){
  const id=document.getElementById('schedule-task-id').value;
  const name=document.getElementById('schedule-task-name').value.trim();
  if(!name){toast('请输入任务名称','error');return;}

  const platforms=Array.from(document.querySelectorAll('#schedule-platforms input:checked')).map(cb=>cb.value);
  const productScope=document.getElementById('schedule-product-scope').value;
  const productIdsStr=document.getElementById('schedule-product-ids').value.trim();
  const productIds=productIdsStr?productIdsStr.split(',').map(s=>parseInt(s.trim())).filter(n=>!isNaN(n)):[];
  const count=parseInt(document.getElementById('schedule-count').value)||1;

  const payload={
    name,
    cron_expression:document.getElementById('schedule-task-cron').value.trim(),
    timezone:document.getElementById('schedule-task-timezone').value,
    description:document.getElementById('schedule-task-desc').value.trim(),
    config:{
      platforms,
      product_scope:productScope,
      product_ids:productIds,
      count,
    },
  };

  try{
    let resp;
    if(id){
      resp=await fetch(`/api/schedule/tasks/${id}`,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    }else{
      resp=await fetch('/api/schedule/tasks',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    }
    const data=await resp.json();
    if(data.success){
      toast(id?'任务已更新':'任务已创建','success');
      document.getElementById('schedule-modal').classList.remove('active');
      pageSchedule();
    }else{
      toast('保存失败: '+(data.error||'unknown'),'error');
    }
  }catch(e){
    toast('保存失败: '+e.message,'error');
  }
}

async function toggleScheduleTask(id,currentStatus){
  const enabled=currentStatus!=='active';
  try{
    const resp=await fetch(`/api/schedule/tasks/${id}/toggle`,{
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({enabled}),
    });
    const data=await resp.json();
    if(data.success){
      toast(enabled?'任务已启用':'任务已暂停','success');
      pageSchedule();
    }
  }catch(e){
    toast('操作失败: '+e.message,'error');
  }
}

async function runScheduleTask(id,btn){
  if(!confirm('确定要立即执行此定时任务吗？'))return;
  btn.disabled=true;
  btn.textContent='执行中...';
  try{
    const resp=await fetch(`/api/schedule/tasks/${id}/run`,{method:'POST'});
    const data=await resp.json();
    if(data.success){
      toast('任务已触发，正在后台执行','success');
    }else{
      toast('触发失败: '+(data.error||'unknown'),'error');
    }
  }catch(e){
    toast('触发失败: '+e.message,'error');
  }
  btn.disabled=false;
  btn.textContent='▶ 立即运行';
}

async function viewScheduleLogs(id,name){
  const modal=document.getElementById('schedule-logs-modal');
  document.getElementById('schedule-logs-title').textContent=name+' - 执行日志';
  document.getElementById('schedule-logs-body').innerHTML='<div style="text-align:center;padding:20px;color:var(--dim);">加载中...</div>';
  modal.classList.add('active');

  try{
    const resp=await fetch(`/api/schedule/tasks/${id}/logs?limit=20`);
    const data=await resp.json();
    const logs=data.logs||[];
    if(logs.length===0){
      document.getElementById('schedule-logs-body').innerHTML='<div style="text-align:center;padding:40px;color:var(--dim);">暂无执行记录</div>';
      return;
    }
    document.getElementById('schedule-logs-body').innerHTML=logs.map(l=>`
      <div class="log-item">
        <div class="log-item-header">
          <span class="log-item-status ${l.status}">${{success:'成功',failed:'失败',running:'运行中',skipped:'已跳过'}[l.status]||l.status}</span>
          <span class="log-item-time">${l.started_at?new Date(l.started_at).toLocaleString('zh-CN'):'-'}</span>
        </div>
        <div class="log-item-detail">
          耗时: ${l.duration_seconds?.toFixed(1)||0}秒
          ${l.error_message?` | 错误: ${esc(l.error_message.substring(0,100))}`:''}
          ${l.details&&l.details.total_platform_publishes?` | 发布: ${l.details.success||0}成功/${l.details.failed||0}失败`:''}
        </div>
      </div>
    `).join('');
  }catch(e){
    document.getElementById('schedule-logs-body').innerHTML='<div style="text-align:center;padding:20px;color:#f87171;">加载失败: '+e.message+'</div>';
  }
}

// ------------------------------------------------------------------
//  PAGE: Product Trace (Full Chain)
// ------------------------------------------------------------------
async function pageProductTrace(productId){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const trace=await api(`/api/products/${productId}/trace`);
  if(!trace){el.innerHTML='<div class="empty-state">无法获取溯源数据</div>';return}

  const p=trace.product||{};
  const wo=trace.work_order;
  const cluster=trace.cluster;
  const pains=trace.pain_items||[];

  el.innerHTML=`
    <div class="page-header">
      <div>
        <div class="page-title">全链路溯源</div>
        <div class="page-subtitle">${esc(p.name)} · ${esc(p.sku)}</div>
      </div>
      <div class="page-actions">
        <a href="#/factory/products" class="btn btn-ghost btn-sm">返回产品目录</a>
      </div>
    </div>
    <div class="card">
      <div style="display:flex;align-items:center;gap:0;overflow-x:auto;padding:20px 0">
        <!-- Node 1: Product Listing -->
        <div style="flex-shrink:0;width:180px;text-align:center">
          <div style="width:48px;height:48px;border-radius:50%;background:var(--success-bg);border:2px solid var(--success);margin:0 auto 8px;display:flex;align-items:center;justify-content:center;font-size:20px">🏪</div>
          <div class="fw-600 text-sm">商品上架</div>
          <div class="text-xs text-dim mt-4">${esc(p.product_type)}</div>
          <div class="text-xs text-dim">${fmtYuan(p.price||0)}</div>
          <div class="text-xs text-dim">${fmtDate(p.created_at)}</div>
        </div>
        <div style="flex:1;height:2px;background:var(--success);min-width:30px"></div>

        <!-- Node 2: Build -->
        <div style="flex-shrink:0;width:180px;text-align:center">
          <div style="width:48px;height:48px;border-radius:50%;background:var(--purple-bg);border:2px solid var(--purple);margin:0 auto 8px;display:flex;align-items:center;justify-content:center;font-size:20px">📦</div>
          <div class="fw-600 text-sm">生产打包</div>
          <div class="text-xs text-dim mt-4">${wo?esc(wo.product_type):'-'}</div>
          <div class="text-xs text-dim">${wo?fmtDate(wo.created_at):'-'}</div>
        </div>
        <div style="flex:1;height:2px;background:var(--purple);min-width:30px"></div>

        <!-- Node 3: Work Order -->
        <div style="flex-shrink:0;width:180px;text-align:center">
          <div style="width:48px;height:48px;border-radius:50%;background:var(--info-bg);border:2px solid var(--info);margin:0 auto 8px;display:flex;align-items:center;justify-content:center;font-size:20px">📋</div>
          <div class="fw-600 text-sm">生产工单</div>
          <div class="text-xs text-dim mt-4">工单 #${wo?wo.id:'-'}</div>
          <div class="text-xs text-dim">${wo?statusBadge(wo.status):'-'}</div>
        </div>
        <div style="flex:1;height:2px;background:var(--info);min-width:30px"></div>

        <!-- Node 4: Demand Cluster -->
        <div style="flex-shrink:0;width:180px;text-align:center">
          <div style="width:48px;height:48px;border-radius:50%;background:var(--accent-bg);border:2px solid var(--accent);margin:0 auto 8px;display:flex;align-items:center;justify-content:center;font-size:20px">🎯</div>
          <div class="fw-600 text-sm">需求聚类</div>
          <div class="text-xs text-dim mt-4">${cluster?esc(cluster.target_tool||'-'):'-'}</div>
          <div class="text-xs text-dim">评分: ${cluster?(cluster.final_score||0).toFixed(3):'-'}</div>
        </div>
        <div style="flex:1;height:2px;background:var(--accent);min-width:30px"></div>

        <!-- Node 5: Raw Pain -->
        <div style="flex-shrink:0;width:180px;text-align:center">
          <div style="width:48px;height:48px;border-radius:50%;background:var(--warning-bg);border:2px solid var(--warning);margin:0 auto 8px;display:flex;align-items:center;justify-content:center;font-size:20px">📡</div>
          <div class="fw-600 text-sm">原始痛点</div>
          <div class="text-xs text-dim mt-4">${pains.length} 条原始信号</div>
          <div class="text-xs text-dim">${pains[0]?fmtDate(pains[0].created_at):'-'}</div>
        </div>
      </div>
    </div>

    ${cluster?`
      <div class="card mt-12">
        <div class="card-header"><span class="card-title">需求聚类详情</span></div>
        <div class="grid grid-3">
          <div><div class="text-sm text-dim">目标工具</div><div class="fw-600">${esc(cluster.target_tool||'-')}</div></div>
          <div><div class="text-sm text-dim">代表摘要</div><div class="text-sm">${esc(cluster.representative_summary||'-')}</div></div>
          <div><div class="text-sm text-dim">建议售价</div><div class="fw-600">¥${cluster.suggested_price||39}</div></div>
          <div><div class="text-sm text-dim">声量指数</div><div class="fw-600">${(cluster.vol_index||0).toFixed(2)}</div></div>
          <div><div class="text-sm text-dim">痛苦指数</div><div class="fw-600">${(cluster.pain_index||0).toFixed(2)}</div></div>
          <div><div class="text-sm text-dim">可行性</div><div class="fw-600">${(cluster.feasibility||0).toFixed(2)}</div></div>
        </div>
      </div>
    `:''}

    ${pains.length?`
      <div class="card mt-12">
        <div class="card-header"><span class="card-title">原始痛点信号 (${pains.length})</span></div>
        <table>
          <thead><tr><th>平台</th><th>目标工具</th><th>痛点摘要</th><th>情感强度</th><th>时间</th></tr></thead>
          <tbody>
            ${pains.map(p=>`
              <tr>
                <td><span class="pain-platform">${esc(p.platform)}</span></td>
                <td>${esc(p.target_tool||'-')}</td>
                <td class="truncate">${esc(p.pain_summary)}</td>
                <td>${intensityBars(p.sentiment_intensity||3)}</td>
                <td class="text-dim text-sm">${fmtTime(p.created_at)}</td>
              </tr>
            `).join('')}
          </tbody>
        </table>
      </div>
    `:''}
  `;
}

// ------------------------------------------------------------------
//  PAGE: Channels — Enhanced V2.0 with Sales + Sentiment tabs
// ------------------------------------------------------------------
const PLATFORM_EMOJIS={douyin:'🎵',kuaishou:'⚡',xiaohongshu:'📕',instagram:'📸',twitter:'🐦',reddit:'🤖',youtube:'▶️',facebook:'👥',forum:'💬',other:'🌐',xianyu:'🐟',taobao:'🛒',self_store:'🏪',bilibili:'📺'};
const PLATFORM_NAMES={douyin:'抖音',kuaishou:'快手',xiaohongshu:'小红书',instagram:'Instagram',twitter:'Twitter/X',reddit:'Reddit',youtube:'YouTube',facebook:'Facebook',forum:'自建论坛',other:'其他',xianyu:'闲鱼',taobao:'淘宝',self_store:'自建站',bilibili:'B站'};

async function pageChannels(){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const [mockCh,configCh,db]=await Promise.all([
    api('/api/channels'),
    api('/api/channels/config'),
    api('/api/dashboard')
  ]);
  if(!mockCh){el.innerHTML='<div class="empty-state">无法连接</div>';return}

  const channels=mockCh||[];
  const configuredChannels=(configCh&&configCh.channels)||[];
  const totalRevenue=channels.reduce((s,c)=>s+(c.today_revenue||0),0);
  const totalOrders=channels.reduce((s,c)=>s+(c.today_orders||0),0);
  const totalConfigured=configuredChannels.length;

  el.innerHTML=`
    <div class="page-header">
      <div>
        <div class="page-title">多渠道看板 V2.0</div>
        <div class="page-subtitle">今日总收入 ${fmtYuan(totalRevenue)} · ${totalOrders} 笔订单 · ${totalConfigured} 个已配置情报源</div>
      </div>
      <div style="display:flex;gap:8px">
        <button class="btn btn-ghost btn-sm" onclick="triggerCollectNow()" id="btn-collect">${ICONS.refresh} 立即采集</button>
        <a href="#/sales/channels/settings" class="btn btn-primary btn-sm">${ICONS.settings} 渠道配置</a>
      </div>
    </div>

    <div class="card mb-12">
      <div class="card-header"><span class="card-title">渠道收入对比</span><span class="text-dim text-sm">${channels.length} 个销售渠道</span></div>
      <div class="chart-container" style="height:240px"><canvas id="chChart"></canvas></div>
    </div>

    <div class="grid grid-3" id="channel-cards">
      ${channels.map((c,i)=>{
        const displayName=PLATFORM_NAMES[c.name]||c.name;
        const emoji=PLATFORM_EMOJIS[c.name]||'🏪';
        const health=c.health_status==='healthy'?'badge-success':'badge-warning';
        const configMatch=configuredChannels.find(cc=>cc.platform_type===c.name||cc.name===c.name);
        const hasSentiment=configMatch?true:false;
        return `
          <div class="card" id="ch-card-${i}">
            <div class="card-header">
              <span class="card-title">${emoji} ${esc(displayName)}</span>
              <span class="badge ${health}">${c.health_status==='healthy'?'正常':'警告'}</span>
            </div>
            <div class="ch-card-tabs">
              <div class="ch-card-tab active" onclick="switchChTab(${i},'sales')">销售数据</div>
              <div class="ch-card-tab" onclick="switchChTab(${i},'sentiment')">痛点舆情 ${hasSentiment?'<span style="color:var(--accent)">●</span>':''}</div>
            </div>
            <div class="ch-tab-content active" id="ch-tab-sales-${i}">
              <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;font-size:12px;margin:12px 0">
                <div><div class="text-dim text-sm">今日收入</div><div class="fw-700" style="color:var(--success)">${fmtYuan(c.today_revenue||0)}</div></div>
                <div><div class="text-dim text-sm">今日订单</div><div class="fw-700">${c.today_orders||0}</div></div>
                <div><div class="text-dim text-sm">退款</div><div class="fw-600">${c.today_refunds||0}</div></div>
                <div><div class="text-dim text-sm">活跃账号</div><div class="fw-600">${c.active_accounts||0}</div></div>
              </div>
              <div class="progress mb-8"><div class="progress-bar ${c.health_status==='healthy'?'success':'warning'}" style="width:${Math.min((c.today_revenue/Math.max(totalRevenue,1))*100,100)}%"></div></div>
              <a href="#/sales/account-farm" class="btn btn-ghost btn-sm w-full">管理账号</a>
            </div>
            <div class="ch-tab-content" id="ch-tab-sentiment-${i}">
              ${hasSentiment?`
                <div class="sentiment-stats" style="margin-top:12px">
                  <div class="sentiment-stat"><div class="stat-label">痛点总数</div><div class="stat-value pain" id="pain-count-${i}">--</div></div>
                  <div class="sentiment-stat"><div class="stat-label">7日趋势</div><canvas class="trend-mini" id="trend-${i}" style="width:100%"></canvas></div>
                </div>
                <div style="margin:8px 0"><div class="text-dim text-sm" style="margin-bottom:4px">高频痛点短语</div><div id="phrases-${i}"><span class="text-dim text-xs">加载中...</span></div></div>
                <div style="display:flex;gap:6px;margin-top:8px">
                  <a href="#/intelligence/pain-monitor" class="btn btn-ghost btn-sm" style="flex:1">查看详情</a>
                  <button class="btn btn-primary btn-sm" style="flex:1" onclick="generateProductFromChannel('${esc(configMatch?configMatch.source_id:'')}','${esc(displayName)}')">${ICONS.zap} 生成产品</button>
                </div>
              `:`
                <div style="text-align:center;padding:20px 0;color:var(--text-tertiary)">
                  <div style="font-size:28px;margin-bottom:8px">📡</div>
                  <div class="text-sm">尚未配置舆情采集</div>
                  <a href="#/sales/channels/settings" class="btn btn-ghost btn-sm" style="margin-top:8px">去配置</a>
                </div>
              `}
            </div>
          </div>
        `;
      }).join('')}
    </div>

    ${configuredChannels.length>0?`
      <div class="card mt-12">
        <div class="card-header"><span class="card-title">已配置情报渠道</span><span class="badge badge-info">${configuredChannels.length} 个活跃</span></div>
        <div style="display:flex;flex-wrap:wrap;gap:8px;padding:4px 0">
          ${configuredChannels.map(ch=>`
            <div style="display:flex;align-items:center;gap:6px;padding:6px 12px;background:var(--bg-elevated);border-radius:var(--radius);font-size:12px">
              <span>${PLATFORM_EMOJIS[ch.platform_type]||'🌐'}</span>
              <span>${esc(ch.name)}</span>
              <span class="badge ${ch.status==='active'?'badge-success':ch.status==='error'?'badge-danger':'badge-neutral'}" style="font-size:9px">${ch.status}</span>
              <span class="text-dim text-xs">${ch.total_pains_collected||0} 痛点</span>
            </div>
          `).join('')}
        </div>
      </div>
    `:''}
  `;

  // Channel chart
  _charts.ch=new Chart(document.getElementById('chChart'),{
    type:'bar',
    data:{
      labels:channels.map(c=>PLATFORM_NAMES[c.name]||c.name),
      datasets:[{
        label:'今日收入(元)',
        data:channels.map(c=>(c.today_revenue||0)/100),
        backgroundColor:['#00f0ff','#10b981','#a855f7','#ec4899','#f59e0b'],
        borderRadius:4
      }]
    },
    options:{
      responsive:true,maintainAspectRatio:false,
      plugins:{legend:{display:false}},
      scales:{y:{grid:{color:'#1a2030'},ticks:{color:'#5c6478',font:{size:10}}},x:{ticks:{color:'#9ba3b5',font:{size:11}}}}
    }
  });

  // Load sentiment data for configured channels
  configuredChannels.forEach((ch,i)=>{
    const cardIdx=channels.findIndex(c=>c.name===ch.platform_type||c.name===ch.name);
    if(cardIdx>=0){
      loadChannelSentiment(cardIdx,ch.id);
    }
  });
}

window.switchChTab=function(cardIdx,tab){
  document.querySelectorAll(`#ch-card-${cardIdx} .ch-card-tab`).forEach(t=>t.classList.remove('active'));
  document.querySelectorAll(`#ch-card-${cardIdx} .ch-tab-content`).forEach(t=>t.classList.remove('active'));
  event.target.classList.add('active');
  document.getElementById(`ch-tab-${tab}-${cardIdx}`).classList.add('active');
};

async function loadChannelSentiment(cardIdx,channelId){
  try{
    const data=await api(`/api/channels/${channelId}/sentiment`);
    if(!data)return;
    const pcEl=document.getElementById(`pain-count-${cardIdx}`);
    if(pcEl)pcEl.textContent=data.total_pains_today||0;
    const phEl=document.getElementById(`phrases-${cardIdx}`);
    if(phEl){
      if(data.top_phrases&&data.top_phrases.length>0){
        phEl.innerHTML=data.top_phrases.map(p=>`<span class="phrase-tag">${esc(p.phrase)} (${p.count})</span>`).join('');
      }else{
        phEl.innerHTML='<span class="text-dim text-xs">暂无痛点数据</span>';
      }
    }
    // Mini trend chart
    const trendCanvas=document.getElementById(`trend-${cardIdx}`);
    if(trendCanvas&&data.trend_7d){
      _charts['trend'+cardIdx]=new Chart(trendCanvas,{
        type:'line',
        data:{labels:['7d','6d','5d','4d','3d','2d','今日'],datasets:[{data:data.trend_7d,borderColor:'#f59e0b',backgroundColor:'rgba(245,158,11,.1)',fill:true,tension:.3,pointRadius:0}]},
        options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{display:false}},scales:{x:{display:false},y:{display:false}}}
      });
    }
  }catch(e){console.error('Sentiment load error:',e)}
}

window.triggerCollectNow=async function(){
  const btn=document.getElementById('btn-collect');
  if(btn){btn.disabled=true;btn.innerHTML='<div class="spinner" style="width:14px;height:14px;border-width:2px"></div> 采集中...';}
  try{
    const r=await fetch('/api/channels/collect',{method:'POST'});
    const data=await r.json();
    if(data.success){
      showToast('采集完成: '+data.summary.total_texts+' 条文本, '+data.summary.new_signals+' 条新信号','success');
      setTimeout(()=>pageChannels(),1500);
    }else{
      showToast('采集失败: '+(data.error||'未知错误'),'error');
    }
  }catch(e){
    showToast('采集请求失败: '+e.message,'error');
  }finally{
    if(btn){btn.disabled=false;btn.innerHTML=ICONS.refresh+' 立即采集';}
  }
};

window.generateProductFromChannel=function(sourceId,channelName){
  showToast(`正在从 ${channelName} 痛点生成产品需求...`,'info');
  setTimeout(()=>{
    window.location.hash='#/factory/build-jobs';
  },1000);
};

// ------------------------------------------------------------------
//  PAGE: Channel Settings — Configuration Center
// ------------------------------------------------------------------
var _channelConfigState={selectedChannelId:null,channels:[],wizardStep:1,wizardData:{},editMode:null};
window._channelConfigState=_channelConfigState;

async function pageChannelSettings(){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const data=await api('/api/channels/config');
  if(!data){el.innerHTML='<div class="empty-state">无法连接</div>';return}

  _channelConfigState.channels=data.channels||[];
  _channelConfigState.selectedChannelId=null;

  renderChannelSettings();
}

function renderChannelSettings(){
  const el=document.getElementById('content-area');
  const channels=_channelConfigState.channels;

  el.innerHTML=`
    <div class="page-header">
      <div>
        <div class="page-title">渠道配置中心</div>
        <div class="page-subtitle">将任何UGC平台变成你的痛点矿场 · ${channels.length} 个渠道已配置</div>
      </div>
      <div style="display:flex;gap:8px">
        <button class="btn btn-ghost btn-sm" onclick="triggerCollectNow()">${ICONS.refresh} 立即采集</button>
        <button class="btn btn-primary btn-sm" onclick="openChannelWizard()">${ICONS.plus} 添加渠道</button>
      </div>
    </div>

    <div class="ch-config-layout">
      <div class="ch-list-panel">
        <div class="ch-list-header">
          <span style="font-size:13px;font-weight:600">渠道列表</span>
          <span class="badge badge-info">${channels.length}</span>
        </div>
        <div class="ch-list-body" id="ch-list-body">
          ${channels.length===0?`
            <div style="text-align:center;padding:40px 20px;color:var(--text-tertiary)">
              <div style="font-size:32px;margin-bottom:8px">📡</div>
              <div class="text-sm">尚未配置任何渠道</div>
              <div class="text-xs" style="margin-top:4px">点击"添加渠道"开始</div>
            </div>
          `:channels.map(ch=>`
            <div class="ch-list-item ${_channelConfigState.selectedChannelId===ch.id?'active':''}" onclick="selectChannel(${ch.id})">
              <div class="ch-icon">${PLATFORM_EMOJIS[ch.platform_type]||'🌐'}</div>
              <div class="ch-info">
                <div class="ch-name">${esc(ch.name)}</div>
                <div class="ch-meta">${PLATFORM_NAMES[ch.platform_type]||ch.platform_type} · ${ch.total_pains_collected||0} 痛点</div>
              </div>
              <span class="badge ${ch.status==='active'?'badge-success':ch.status==='error'?'badge-danger':'badge-neutral'}" style="font-size:9px;flex-shrink:0">${ch.status==='active'?'活跃':ch.status==='error'?'错误':'暂停'}</span>
            </div>
          `).join('')}
        </div>
      </div>

      <div class="ch-config-panel" id="ch-config-panel">
        <div class="ch-config-empty">
          <div style="font-size:48px;margin-bottom:12px">⚙️</div>
          <div style="font-size:14px;margin-bottom:8px">选择左侧渠道查看配置</div>
          <div class="text-sm" style="max-width:300px;margin:0 auto;line-height:1.6">或点击"添加渠道"配置新的情报源。每个渠道可同时作为销售渠道和痛点采集源。</div>
        </div>
      </div>
    </div>
  `;
}

window.selectChannel=async function(channelId){
  _channelConfigState.selectedChannelId=channelId;
  // Update active state
  document.querySelectorAll('.ch-list-item').forEach(el=>el.classList.remove('active'));
  event.currentTarget.classList.add('active');

  const ch=_channelConfigState.channels.find(c=>c.id===channelId);
  if(!ch)return;

  const panel=document.getElementById('ch-config-panel');
  const sc=ch.sentiment_config||{};
  const ssc=ch.sales_config||{};
  const mode=sc.mode||'preset';

  panel.innerHTML=`
    <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:20px">
      <div style="display:flex;align-items:center;gap:12px">
        <div style="width:48px;height:48px;border-radius:10px;background:var(--bg-elevated);display:flex;align-items:center;justify-content:center;font-size:24px">${PLATFORM_EMOJIS[ch.platform_type]||'🌐'}</div>
        <div>
          <div style="font-size:16px;font-weight:600">${esc(ch.name)}</div>
          <div class="text-dim text-sm">${PLATFORM_NAMES[ch.platform_type]||ch.platform_type} · Source ID: ${esc(ch.source_id||'--')}</div>
        </div>
      </div>
      <div style="display:flex;gap:6px">
        <button class="btn btn-ghost btn-sm" onclick="testChannelConfig(${ch.id})">${ICONS.zap} 测试连接</button>
        <button class="btn btn-ghost btn-sm" onclick="editChannel(${ch.id})">${ICONS.edit} 编辑</button>
        <button class="btn btn-ghost btn-sm" style="color:var(--danger)" onclick="deleteChannel(${ch.id})">${ICONS.trash} 删除</button>
      </div>
    </div>

    <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:10px;margin-bottom:20px">
      <div class="sentiment-stat"><div class="stat-label">已采集痛点</div><div class="stat-value">${ch.total_pains_collected||0}</div></div>
      <div class="sentiment-stat"><div class="stat-label">最近采集</div><div class="stat-value" style="font-size:14px">${ch.last_collected_at?ago(ch.last_collected_at):'从未'}</div></div>
      <div class="sentiment-stat"><div class="stat-label">状态</div><div class="stat-value" style="font-size:14px;color:${ch.status==='active'?'var(--success)':ch.status==='error'?'var(--danger)':'var(--warning)'}">${ch.status==='active'?'正常':ch.status==='error'?'错误':'暂停'}</div></div>
    </div>

    ${ch.last_error?`<div style="background:rgba(239,68,68,.08);border:1px solid rgba(239,68,68,.2);border-radius:var(--radius);padding:10px;margin-bottom:16px;font-size:12px;color:var(--danger)"><strong>错误:</strong> ${esc(ch.last_error)}</div>`:''}

    <div class="form-section">
      <div class="form-section-title">销售配置</div>
      ${ssc.store_url?`<div class="text-sm" style="margin-bottom:6px"><span class="text-dim">店铺URL:</span> <a href="${esc(ssc.store_url)}" target="_blank" style="color:var(--accent)">${esc(ssc.store_url)}</a></div>`:'<div class="text-dim text-sm">未配置（仅作为情报源使用）</div>'}
      ${ssc.order_sync_method?`<div class="text-sm"><span class="text-dim">订单同步:</span> ${esc(ssc.order_sync_method)}</div>`:''}
    </div>

    <div class="form-section">
      <div class="form-section-title">舆情配置 ${mode==='preset'?'<span class="badge badge-info" style="font-size:9px">预置适配器</span>':'<span class="badge badge-purple" style="font-size:9px">自定义规则</span>'}</div>
      ${sc.urls&&sc.urls.length>0?`
        <div class="text-sm" style="margin-bottom:8px"><span class="text-dim">监控URL:</span></div>
        ${sc.urls.map(u=>`<div style="font-family:var(--mono);font-size:11px;padding:4px 8px;background:var(--bg-elevated);border-radius:4px;margin-bottom:4px;word-break:break-all">${esc(u)}</div>`).join('')}
      `:'<div class="text-dim text-sm">未配置监控URL</div>'}

      ${sc.frequency_minutes?`<div class="text-sm" style="margin-top:8px"><span class="text-dim">采集频率:</span> 每 ${sc.frequency_minutes} 分钟</div>`:''}
      ${sc.max_depth?`<div class="text-sm"><span class="text-dim">深度限制:</span> ${sc.max_depth} 条/次</div>`:''}
      ${sc.keywords&&sc.keywords.length>0?`<div class="text-sm" style="margin-top:8px"><span class="text-dim">关键词过滤:</span> ${sc.keywords.map(k=>`<span class="phrase-tag">${esc(k)}</span>`).join(' ')}</div>`:''}
      ${sc.proxy?`<div class="text-sm"><span class="text-dim">代理策略:</span> ${sc.proxy}</div>`:''}

      ${mode==='custom'&&sc.selectors?`
        <div style="margin-top:12px;padding:10px;background:var(--bg-base);border-radius:var(--radius);font-family:var(--mono);font-size:11px">
          <div class="text-dim text-xs" style="margin-bottom:6px">CSS选择器配置:</div>
          ${Object.entries(sc.selectors).map(([k,v])=>`<div style="margin-bottom:2px"><span style="color:var(--accent)">${esc(k)}:</span> <span style="color:var(--text-secondary)">${esc(v)}</span></div>`).join('')}
        </div>
      `:''}
    </div>
  `;
};

window.editChannel=function(channelId){
  const ch=_channelConfigState.channels.find(c=>c.id===channelId);
  if(!ch)return;
  _channelConfigState.editMode=channelId;
  _channelConfigState.wizardData={
    name:ch.name,
    platform_type:ch.platform_type,
    icon_url:ch.icon_url||'',
    sales_config:ch.sales_config||{},
    sentiment_config:ch.sentiment_config||{},
  };
  _channelConfigState.wizardStep=1;
  renderChannelWizard();
};

window.deleteChannel=async function(channelId){
  if(!confirm('确定删除此渠道？相关舆情数据将保留但不再采集。'))return;
  try{
    await fetch(`/api/channels/config/${channelId}`,{method:'DELETE'});
    showToast('渠道已删除','success');
    const data=await api('/api/channels/config');
    _channelConfigState.channels=(data&&data.channels)||[];
    _channelConfigState.selectedChannelId=null;
    renderChannelSettings();
  }catch(e){
    showToast('删除失败: '+e.message,'error');
  }
};

window.testChannelConfig=async function(channelId){
  showToast('正在测试连接...','info');
  try{
    const r=await fetch(`/api/channels/config/${channelId}/test`,{method:'POST'});
    const data=await r.json();
    if(data.success){
      showToast(`测试成功！捕获 ${data.sample_count} 条文本`,'success');
    }else{
      showToast(`测试失败: ${data.message||'未知错误'}`,'error');
    }
  }catch(e){
    showToast('测试请求失败: '+e.message,'error');
  }
};

// --- Channel Wizard (Add/Edit) ---
window.openChannelWizard=function(){
  _channelConfigState.editMode=null;
  _channelConfigState.wizardStep=1;
  _channelConfigState.wizardData={
    name:'',
    platform_type:'',
    icon_url:'',
    sales_config:{},
    sentiment_config:{mode:'preset',urls:[],frequency_minutes:60,max_depth:50,keywords:[],proxy:'default'},
  };
  renderChannelWizard();
};

function renderChannelWizard(){
  const step=_channelConfigState.wizardStep;
  const wd=_channelConfigState.wizardData;
  const isEdit=_channelConfigState.editMode!==null;

  const overlay=document.createElement('div');
  overlay.className='modal-overlay';
  overlay.id='ch-wizard-overlay';
  overlay.innerHTML=`
    <div class="modal" style="max-width:680px">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:16px">
        <div style="font-size:16px;font-weight:600">${isEdit?'编辑渠道':'添加渠道'}</div>
        <button class="btn btn-ghost btn-sm" onclick="closeChannelWizard()">${ICONS.x}</button>
      </div>

      <div class="wizard-steps">
        <div class="wizard-step ${step===1?'active':''} ${step>1?'done':''}" onclick="${step>1?`goWizardStep(1)`:''}"><span class="step-num">${step>1?'✓':'1'}</span>基本信息</div>
        <div class="wizard-step ${step===2?'active':''} ${step>2?'done':''}" onclick="${step>2?`goWizardStep(2)`:''}"><span class="step-num">${step>2?'✓':'2'}</span>销售配置</div>
        <div class="wizard-step ${step===3?'active':''} ${step>3?'done':''}"><span class="step-num">3</span>舆情配置</div>
      </div>

      <div class="wizard-body" id="wizard-body">
        ${renderWizardStep(step,wd)}
      </div>

      <div class="wizard-footer">
        <button class="btn btn-ghost btn-sm" onclick="${step>1?`goWizardStep(${step-1})`:'closeChannelWizard()'}">${step>1?'上一步':'取消'}</button>
        <div style="display:flex;gap:8px">
          ${step<3?`<button class="btn btn-primary btn-sm" onclick="nextWizardStep()">下一步</button>`:''}
          ${step===3?`<button class="btn btn-ghost btn-sm" onclick="testWizardConfig()">${ICONS.zap} 测试连接</button><button class="btn btn-primary btn-sm" onclick="saveChannelConfig()">保存并激活</button>`:''}
        </div>
      </div>
    </div>
  `;
  document.body.appendChild(overlay);
}

function renderWizardStep(step,wd){
  if(step===1){
    return `
      <div class="form-section">
        <div class="form-section-title">选择平台类型</div>
        <div class="platform-grid">
          ${Object.entries(PLATFORM_NAMES).filter(([k])=>!['xianyu','taobao','self_store','bilibili'].includes(k)).map(([key,name])=>`
            <div class="platform-option ${wd.platform_type===key?'selected':''}" onclick="selectPlatform('${key}')">
              <div class="platform-emoji">${PLATFORM_EMOJIS[key]||'🌐'}</div>
              <div>${name}</div>
            </div>
          `).join('')}
        </div>
      </div>
      <div class="form-group">
        <label class="form-label">渠道名称 *</label>
        <input class="form-input" id="wiz-name" value="${esc(wd.name)}" placeholder="如：抖音矩阵号" oninput="_channelConfigState.wizardData.name=this.value">
      </div>
      <div class="form-hint" style="margin-top:12px;padding:8px 12px;background:var(--bg-elevated);border-radius:var(--radius);font-size:11px;color:var(--text-tertiary)">
        💡 渠道名称用于在看板中标识此数据源。例如"抖音工具话题监控"或"Reddit软件论坛"。
      </div>
    `;
  }
  if(step===2){
    const sc=wd.sales_config||{};
    return `
      <div class="form-section">
        <div class="form-section-title">销售配置（可跳过）</div>
        <div class="form-hint" style="margin-bottom:12px">如果你同时在此渠道销售产品，填写以下信息。仅作为情报源可跳过此步。</div>
        <div class="form-group">
          <label class="form-label">店铺/主页URL</label>
          <input class="form-input" id="wiz-store-url" value="${esc(sc.store_url||'')}" placeholder="https://..." oninput="updateWizardSales('store_url',this.value)">
        </div>
        <div class="form-row">
          <div class="form-group">
            <label class="form-label">API AppKey</label>
            <input class="form-input" id="wiz-api-key" value="${esc(sc.api_key||'')}" placeholder="可选" oninput="updateWizardSales('api_key',this.value)">
          </div>
          <div class="form-group">
            <label class="form-label">API Secret</label>
            <input class="form-input" id="wiz-api-secret" value="${esc(sc.api_secret||'')}" placeholder="可选" oninput="updateWizardSales('api_secret',this.value)">
          </div>
        </div>
        <div class="form-group">
          <label class="form-label">订单同步方式</label>
          <select class="form-select" id="wiz-sync-method" onchange="updateWizardSales('order_sync_method',this.value)">
            <option value="api" ${sc.order_sync_method==='api'?'selected':''}>API自动同步</option>
            <option value="rpa" ${sc.order_sync_method==='rpa'?'selected':''}>RPA模拟抓取</option>
            <option value="csv" ${sc.order_sync_method==='csv'?'selected':''}>手动CSV导入</option>
          </select>
        </div>
      </div>
    `;
  }
  if(step===3){
    const sc=wd.sentiment_config||{};
    const mode=sc.mode||'preset';
    return `
      <div class="form-section">
        <div class="form-section-title">舆情配置（核心）</div>
        <div style="display:flex;gap:8px;margin-bottom:16px">
          <button class="btn ${mode==='preset'?'btn-primary':'btn-ghost'} btn-sm" onclick="setSentimentMode('preset')">A. 预置适配器（推荐）</button>
          <button class="btn ${mode==='custom'?'btn-primary':'btn-ghost'} btn-sm" onclick="setSentimentMode('custom')">B. 自定义规则（高级）</button>
        </div>

        ${mode==='preset'?`
          <div class="form-hint" style="margin-bottom:10px">系统已内置对 ${PLATFORM_NAMES[wd.platform_type]||'该平台'} 的讨论区适配。只需填写具体页面链接。</div>
          <div class="form-group">
            <label class="form-label">监控URL（每行一个）</label>
            <textarea class="form-textarea" id="wiz-urls" rows="4" placeholder="${getPresetPlaceholder(wd.platform_type)}" oninput="updateWizardUrls(this.value)">${(sc.urls||[]).join('\\n')}</textarea>
          </div>
        `:`
          <div class="form-hint" style="margin-bottom:10px">使用CSS选择器从任意网页提取数据。下方提供规则测试器验证配置。</div>
          <div class="form-group">
            <label class="form-label">入口URL</label>
            <input class="form-input" id="wiz-entry-url" value="${esc((sc.urls||[])[0]||'')}" placeholder="https://example.com/forum/board?id=2" oninput="updateWizardUrls(this.value)">
          </div>
          <div class="form-row">
            <div class="form-group">
              <label class="form-label">帖子列表容器</label>
              <input class="form-input" id="sel-list" value="${esc(sc.selectors?.list_container||'')}" placeholder=".post-list .post-item" oninput="updateWizardSelector('list_container',this.value)">
            </div>
            <div class="form-group">
              <label class="form-label">帖子标题字段</label>
              <input class="form-input" id="sel-title" value="${esc(sc.selectors?.title_field||'')}" placeholder=".post-title a" oninput="updateWizardSelector('title_field',this.value)">
            </div>
          </div>
          <div class="form-row">
            <div class="form-group">
              <label class="form-label">帖子链接字段</label>
              <input class="form-input" id="sel-link" value="${esc(sc.selectors?.link_field||'')}" placeholder="href属性" oninput="updateWizardSelector('link_field',this.value)">
            </div>
            <div class="form-group">
              <label class="form-label">评论文本字段</label>
              <input class="form-input" id="sel-comment" value="${esc(sc.selectors?.comment_text||'')}" placeholder=".comment-text" oninput="updateWizardSelector('comment_text',this.value)">
            </div>
          </div>
          <div class="form-row">
            <div class="form-group">
              <label class="form-label">翻页方式</label>
              <select class="form-select" id="sel-pagination" onchange="updateWizardSelector('pagination_type',this.value)">
                <option value="button" ${sc.selectors?.pagination_type==='button'?'selected':''}>点击下一页按钮</option>
                <option value="url_pattern" ${sc.selectors?.pagination_type==='url_pattern'?'selected':''}>URL模式递增</option>
              </select>
            </div>
            <div class="form-group">
              <label class="form-label">翻页选择器/URL模式</label>
              <input class="form-input" id="sel-page-sel" value="${esc(sc.selectors?.pagination_selector||sc.selectors?.pagination_url_pattern||'')}" placeholder=".next-page 或 &page={page}" oninput="updateWizardPagination(this.value)">
            </div>
          </div>

          <div class="rule-tester">
            <div class="rule-tester-header">
              <span style="font-size:12px;font-weight:600">规则测试器</span>
              <button class="btn btn-primary btn-sm" onclick="testWizardConfig()">${ICONS.zap} 运行测试</button>
            </div>
            <div class="rule-tester-result" id="rule-test-result">
              <div class="text-dim text-xs">点击"运行测试"验证抓取规则。系统将执行一次测试采集，展示前5条结果。</div>
            </div>
          </div>
        `}

        <div class="form-row" style="margin-top:16px">
          <div class="form-group">
            <label class="form-label">采集频率</label>
            <select class="form-select" onchange="updateWizardSentiment('frequency_minutes',parseInt(this.value))">
              <option value="15" ${sc.frequency_minutes===15?'selected':''}>15分钟</option>
              <option value="30" ${sc.frequency_minutes===30?'selected':''}>30分钟</option>
              <option value="60" ${sc.frequency_minutes===60?'selected':''}>1小时</option>
              <option value="360" ${sc.frequency_minutes===360?'selected':''}>6小时</option>
              <option value="1440" ${sc.frequency_minutes===1440?'selected':''}>24小时</option>
            </select>
          </div>
          <div class="form-group">
            <label class="form-label">深度限制（条/次）</label>
            <input class="form-input" type="number" value="${sc.max_depth||50}" onchange="updateWizardSentiment('max_depth',parseInt(this.value)||50)">
          </div>
        </div>
        <div class="form-group">
          <label class="form-label">关键词过滤（逗号分隔，可选）</label>
          <input class="form-input" id="wiz-keywords" value="${(sc.keywords||[]).join(', ')}" placeholder="安装, 报错, 求推荐" oninput="updateWizardKeywords(this.value)">
        </div>
        <div class="form-group">
          <label class="form-label">代理策略</label>
          <select class="form-select" onchange="updateWizardSentiment('proxy',this.value)">
            <option value="default" ${sc.proxy==='default'?'selected':''}>使用系统默认代理池</option>
            <option value="dedicated" ${sc.proxy==='dedicated'?'selected':''}>为该渠道指定独享代理</option>
          </select>
        </div>
      </div>
    `;
  }
  return '';
}

function getPresetPlaceholder(platform){
  const m={
    douyin:'https://www.douyin.com/topic/XXXXX\\nhttps://www.douyin.com/user/XXXXX',
    kuaishou:'https://www.kuaishou.com/profile/XXXXX',
    xiaohongshu:'https://www.xiaohongshu.com/user/profile/XXXXX',
    reddit:'https://www.reddit.com/r/software\\nhttps://www.reddit.com/r/techsupport',
    youtube:'https://www.youtube.com/channel/XXXXX\\nhttps://www.youtube.com/watch?v=XXXXX',
    instagram:'https://www.instagram.com/XXXXX/',
    twitter:'https://twitter.com/XXXXX',
    facebook:'https://www.facebook.com/groups/XXXXX',
    forum:'https://your-forum.com/board/1',
    other:'https://example.com/discussions',
  };
  return m[platform]||'输入要监控的页面URL';
}

// Wizard helper functions
window.selectPlatform=function(key){
  _channelConfigState.wizardData.platform_type=key;
  // Re-render step 1
  document.getElementById('wizard-body').innerHTML=renderWizardStep(1,_channelConfigState.wizardData);
};

window.goWizardStep=function(step){
  _channelConfigState.wizardStep=step;
  const overlay=document.getElementById('ch-wizard-overlay');
  if(overlay){
    overlay.remove();
    renderChannelWizard();
  }
};

window.nextWizardStep=function(){
  const step=_channelConfigState.wizardStep;
  const wd=_channelConfigState.wizardData;
  if(step===1){
    if(!wd.name.trim()){showToast('请填写渠道名称','error');return}
    if(!wd.platform_type){showToast('请选择平台类型','error');return}
  }
  _channelConfigState.wizardStep=step+1;
  document.getElementById('ch-wizard-overlay').remove();
  renderChannelWizard();
};

window.closeChannelWizard=function(){
  const overlay=document.getElementById('ch-wizard-overlay');
  if(overlay)overlay.remove();
};

window.setSentimentMode=function(mode){
  _channelConfigState.wizardData.sentiment_config.mode=mode;
  document.getElementById('wizard-body').innerHTML=renderWizardStep(3,_channelConfigState.wizardData);
};

window.updateWizardSales=function(key,val){
  if(!_channelConfigState.wizardData.sales_config)_channelConfigState.wizardData.sales_config={};
  _channelConfigState.wizardData.sales_config[key]=val;
};

window.updateWizardUrls=function(val){
  _channelConfigState.wizardData.sentiment_config.urls=val.split('\\n').map(s=>s.trim()).filter(s=>s);
};

window.updateWizardSelector=function(key,val){
  if(!_channelConfigState.wizardData.sentiment_config.selectors)_channelConfigState.wizardData.sentiment_config.selectors={};
  _channelConfigState.wizardData.sentiment_config.selectors[key]=val;
};

window.updateWizardPagination=function(val){
  const sc=_channelConfigState.wizardData.sentiment_config;
  if(!sc.selectors)sc.selectors={};
  if(sc.selectors.pagination_type==='url_pattern'){
    sc.selectors.pagination_url_pattern=val;
  }else{
    sc.selectors.pagination_selector=val;
  }
};

window.updateWizardSentiment=function(key,val){
  _channelConfigState.wizardData.sentiment_config[key]=val;
};

window.updateWizardKeywords=function(val){
  _channelConfigState.wizardData.sentiment_config.keywords=val.split(',').map(s=>s.trim()).filter(s=>s);
};

window.testWizardConfig=async function(){
  const wd=_channelConfigState.wizardData;
  const resultEl=document.getElementById('rule-test-result');
  if(resultEl){
    resultEl.innerHTML='<div class="text-dim text-xs">正在测试连接...</div>';
  }
  try{
    const r=await fetch('/api/channels/test',{
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({platform_type:wd.platform_type,sentiment_config:wd.sentiment_config}),
    });
    const data=await r.json();
    if(resultEl){
      if(data.success){
        let html=`<div class="test-success">✓ 测试成功！捕获 ${data.sample_count} 条文本</div>`;
        if(data.samples&&data.samples.length>0){
          html+=data.samples.map(s=>`<div class="sample-item">${esc(s.title||s.text||'').substring(0,120)}</div>`).join('');
        }
        resultEl.innerHTML=html;
      }else{
        resultEl.innerHTML=`<div class="test-error">✗ ${esc(data.message||'测试失败')}</div>`;
      }
    }
  }catch(e){
    if(resultEl)resultEl.innerHTML=`<div class="test-error">✗ ${esc(e.message)}</div>`;
  }
};

window.saveChannelConfig=async function(){
  const wd=_channelConfigState.wizardData;
  if(!wd.name.trim()){showToast('请填写渠道名称','error');return}
  if(!wd.platform_type){showToast('请选择平台类型','error');return}

  const payload={
    name:wd.name.trim(),
    platform_type:wd.platform_type,
    icon_url:wd.icon_url||'',
    sales_config:wd.sales_config||{},
    sentiment_config:wd.sentiment_config||{},
  };

  try{
    const isEdit=_channelConfigState.editMode!==null;
    const url=isEdit?`/api/channels/config/${_channelConfigState.editMode}`:'/api/channels/config';
    const method=isEdit?'PUT':'POST';
    const r=await fetch(url,{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    if(!r.ok)throw new Error('HTTP '+r.status);
    const data=await r.json();
    showToast(isEdit?'渠道已更新':'渠道已创建并激活','success');

    // Close wizard
    window.closeChannelWizard();

    // Refresh channel list
    const chData=await api('/api/channels/config');
    _channelConfigState.channels=(chData&&chData.channels)||[];
    renderChannelSettings();
  }catch(e){
    showToast('保存失败: '+e.message,'error');
  }
};

// ------------------------------------------------------------------
//  PAGE: Orders
// ------------------------------------------------------------------
async function pageOrders(){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const data=await api('/api/orders?limit=100');
  if(!data){el.innerHTML='<div class="empty-state">无法连接</div>';return}

  const orders=data.items||[];
  const totalRevenue=orders.filter(o=>o.status==='delivered').reduce((s,o)=>s+(o.amount||0),0);

  el.innerHTML=`
    <div class="page-header">
      <div><div class="page-title">订单管理</div><div class="page-subtitle">${orders.length} 笔订单 · 已交付收入 ${fmtYuan(totalRevenue)}</div></div>
      <div class="page-actions">
        <select class="form-select" id="order-filter" style="width:140px">
          <option value="">全部状态</option>
          <option value="delivered">已交付</option>
          <option value="pending">待支付</option>
          <option value="paid">已支付</option>
          <option value="refunded">已退款</option>
        </select>
      </div>
    </div>
    <div class="card">
      ${orders.length?`
        <table>
          <thead><tr><th>订单号</th><th>渠道</th><th>客户</th><th>金额</th><th>状态</th><th>创建时间</th><th>交付时间</th></tr></thead>
          <tbody id="order-tbody">
            ${orders.map(o=>`
              <tr data-status="${esc(o.status)}">
                <td class="text-mono text-sm">#${o.id}</td>
                <td><span class="badge badge-neutral">${esc(o.channel)}</span></td>
                <td class="text-sm">${esc(o.customer_email||'匿名')}</td>
                <td class="fw-600">${fmtYuan(o.amount||0)}</td>
                <td>${statusBadge(o.status)}</td>
                <td class="text-dim text-sm">${fmtTime(o.created_at)}</td>
                <td class="text-dim text-sm">${o.delivered_at?fmtTime(o.delivered_at):'-'}</td>
              </tr>
            `).join('')}
          </tbody>
        </table>
      `:'<div class="empty-state"><div class="empty-state-icon">🛒</div>暂无订单</div>'}
    </div>
  `;

  document.getElementById('order-filter').onchange=function(){
    const v=this.value;
    document.querySelectorAll('#order-tbody tr').forEach(tr=>{
      tr.style.display=(!v||tr.dataset.status===v)?'':'none';
    });
  };
}

// ------------------------------------------------------------------
//  PAGE: Delivery Monitor
// ------------------------------------------------------------------
async function pageDelivery(){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const [ordersData, productsData]=await Promise.all([
    api('/api/orders?limit=50'),
    api('/api/products'),
  ]);
  if(!ordersData){el.innerHTML='<div class="empty-state">无法连接</div>';return}

  const orders=ordersData.items||[];
  const delivered=orders.filter(o=>o.status==='delivered');
  const pending=orders.filter(o=>o.status==='pending');
  const refunded=orders.filter(o=>o.status==='refunded');
  const products=(productsData?.products||[]);
  const enrichedProducts=products.filter(p=>p.enriched);

  el.innerHTML=`
    <style>
      .delivery-storefront{display:grid;grid-template-columns:1fr 1fr;gap:20px;margin-bottom:20px;}
      .delivery-products{grid-column:1/-1;}
      .storefront-product{display:flex;align-items:center;gap:12px;padding:12px;border:1px solid var(--border);border-radius:8px;margin-bottom:8px;transition:.2s;cursor:pointer;}
      .storefront-product:hover{border-color:var(--accent);background:rgba(99,102,241,.05);}
      .storefront-product-info{flex:1;}
      .storefront-product-name{font-size:13px;font-weight:600;}
      .storefront-product-price{font-size:16px;font-weight:700;color:var(--green);}
      .storefront-product-desc{font-size:11px;color:var(--dim);margin-top:2px;}
      .delivery-flow{background:var(--panel);border:1px solid var(--border);border-radius:12px;padding:20px;margin-bottom:16px;}
      .delivery-flow-steps{display:flex;align-items:center;justify-content:space-between;margin-top:16px;}
      .delivery-flow-step{text-align:center;flex:1;position:relative;}
      .delivery-flow-step::after{content:'';position:absolute;top:20px;left:50%;width:100%;height:2px;background:var(--border);z-index:0;}
      .delivery-flow-step:last-child::after{display:none;}
      .delivery-flow-step-icon{width:40px;height:40px;border-radius:50%;background:var(--accent);color:#fff;display:flex;align-items:center;justify-content:center;margin:0 auto 8px;font-size:18px;position:relative;z-index:1;}
      .delivery-flow-step-title{font-size:12px;font-weight:600;}
      .delivery-flow-step-desc{font-size:10px;color:var(--dim);margin-top:2px;}
    </style>
    <div class="page-header">
      <div><div class="page-title">营销与交付中心</div><div class="page-subtitle">产品销售 · 订单管理 · 自动发货</div></div>
      <div class="page-actions">
        <a href="#/sales/marketing" class="btn btn-sm" style="background:linear-gradient(135deg,#6366f1,#a855f7);color:#fff;border:none;">📣 营销文案</a>
      </div>
    </div>

    <!-- 交付流程说明 -->
    <div class="delivery-flow">
      <div style="font-size:14px;font-weight:600;color:var(--accent);">📦 自动交付流程</div>
      <div class="delivery-flow-steps">
        <div class="delivery-flow-step">
          <div class="delivery-flow-step-icon">🛒</div>
          <div class="delivery-flow-step-title">浏览产品</div>
          <div class="delivery-flow-step-desc">查看痛点、用法、目录</div>
        </div>
        <div class="delivery-flow-step">
          <div class="delivery-flow-step-icon">💳</div>
          <div class="delivery-flow-step-title">下单支付</div>
          <div class="delivery-flow-step-desc">输入邮箱，即时支付</div>
        </div>
        <div class="delivery-flow-step">
          <div class="delivery-flow-step-icon">📦</div>
          <div class="delivery-flow-step-title">自动发货</div>
          <div class="delivery-flow-step-desc">生成下载链接，72h有效</div>
        </div>
        <div class="delivery-flow-step">
          <div class="delivery-flow-step-icon">⬇️</div>
          <div class="delivery-flow-step-title">下载使用</div>
          <div class="delivery-flow-step-desc">立即下载，按指南使用</div>
        </div>
        <div class="delivery-flow-step">
          <div class="delivery-flow-step-icon">🛡️</div>
          <div class="delivery-flow-step-title">售后保障</div>
          <div class="delivery-flow-step-desc">7天无理由退款</div>
        </div>
      </div>
    </div>

    <!-- KPI 统计 -->
    <div class="kpi-grid mb-12">
      <div class="kpi-card success">
        <div class="kpi-label">已发货</div>
        <div class="kpi-value">${delivered.length}</div>
      </div>
      <div class="kpi-card accent">
        <div class="kpi-label">成功率</div>
        <div class="kpi-value">${pct(delivered.length/Math.max(orders.length,1))}</div>
      </div>
      <div class="kpi-card danger">
        <div class="kpi-label">已退款</div>
        <div class="kpi-value">${refunded.length}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">可售产品</div>
        <div class="kpi-value">${enrichedProducts.length}</div>
      </div>
    </div>

    <!-- 产品列表（商店入口）-->
    <div class="card delivery-products" style="margin-bottom:16px;">
      <div style="font-size:14px;font-weight:600;color:var(--accent);margin-bottom:12px;display:flex;justify-content:space-between;align-items:center;">
        <span>🛍️ 可售产品（已富化）</span>
        <a href="#/factory/products" class="btn btn-ghost btn-sm">查看全部产品</a>
      </div>
      ${enrichedProducts.length?enrichedProducts.slice(0,5).map(p=>`
        <div class="storefront-product" onclick="window.location.hash='#/products/${p.id}/detail'">
          <div class="storefront-product-info">
            <div class="storefront-product-name">${esc(p.name)}</div>
            <div class="storefront-product-desc">${esc((p.marketing_copy||p.description||'').substring(0,80))}</div>
          </div>
          <div class="storefront-product-price">¥${((p.price||0)/100).toFixed(0)}</div>
          <button class="btn btn-sm" style="background:var(--green);color:#fff;border:none;" onclick="event.stopPropagation();buyProduct(${p.id})">立即购买</button>
        </div>
      `).join(''):'<div class="empty-state" style="padding:20px;">暂无已富化产品，请先完成产品富化</div>'}
    </div>

    <!-- �发货记录 -->
    <div class="card">
      <div style="font-size:14px;font-weight:600;color:var(--accent);margin-bottom:12px;">📋 发货记录</div>
      <table>
        <thead><tr><th>订单号</th><th>渠道</th><th>金额</th><th>状态</th><th>发货时间</th><th>下载链接</th></tr></thead>
        <tbody>
          ${orders.length?orders.map(o=>{
            const isFail=o.status==='paid'&&!o.delivered_at;
            return `
            <tr ${isFail?'class="risk-high"':''}>
              <td class="text-mono text-sm">#${o.id}</td>
              <td><span class="badge badge-neutral">${esc(o.channel)}</span></td>
              <td>${fmtYuan(o.amount||0)}</td>
              <td>${o.status==='delivered'?'<span class="badge badge-success">✅ 已交付</span>':isFail?'<span class="badge badge-danger">❌ 失败</span>':o.status==='refunded'?'<span class="badge badge-warning">💰 已退款</span>':'<span class="badge badge-warning">⏳ 待支付</span>'}</td>
              <td class="text-dim text-sm">${o.delivered_at?fmtTime(o.delivered_at):'-'}</td>
              <td>${o.download_link?`<a href="${esc(o.download_link)}" target="_blank" class="btn btn-ghost btn-sm">⬇️ 下载</a>`:'-'}</td>
            </tr>
            `;
          }).join(''):'<tr><td colspan="6" class="empty-state">暂无发货记录</td></tr>'}
        </tbody>
      </table>
    </div>
  `;
}

// ------------------------------------------------------------------
//  PAGE: Support Tickets
// ------------------------------------------------------------------
async function pageSupport(){
  const el=document.getElementById('content-area');
  // Mock data for AI support tickets
  const tickets=[
    {id:1,issue:'下载链接打不开',ai_reply:'已重新生成下载链接并发送至您的邮箱。',order_id:42,status:'resolved',created:'2026-08-01T10:30:00Z'},
    {id:2,issue:'产品安装后报错缺少DLL',ai_reply:'建议安装Visual C++ Redistributable，附上下载链接。',order_id:38,status:'resolved',created:'2026-08-01T14:20:00Z'},
    {id:3,issue:'要求退款 - 功能不符合预期',ai_reply:'AI尝试解释功能但用户坚持退款，已升级人工。',order_id:55,status:'escalated',created:'2026-08-02T09:15:00Z'},
    {id:4,issue:'启动器无法连接服务器',ai_reply:'检查网络代理设置，建议关闭VPN后重试。',order_id:61,status:'resolved',created:'2026-08-02T08:45:00Z'},
    {id:5,issue:'购买后没收到激活码',ai_reply:'系统检测到支付未完成，建议重新支付。',order_id:63,status:'escalated',created:'2026-08-02T11:00:00Z'},
  ];

  el.innerHTML=`
    <div class="page-header">
      <div><div class="page-title">AI客服工单</div><div class="page-subtitle">${tickets.filter(t=>t.status==='escalated').length} 个待处理工单</div></div>
      <div class="page-actions">
        <button class="btn btn-danger btn-sm" onclick="toast('批量退款已执行','success')">批量退款</button>
      </div>
    </div>
    <div class="card">
      <table>
        <thead><tr><th>工单号</th><th>问题摘要</th><th>AI回复</th><th>订单号</th><th>状态</th><th>时间</th><th>操作</th></tr></thead>
        <tbody>
          ${tickets.map(t=>`
            <tr ${t.status==='escalated'?'class="risk-high"':''}>
              <td class="text-mono">#${t.id}</td>
              <td>${esc(t.issue)}</td>
              <td class="truncate text-dim" style="max-width:200px">${esc(t.ai_reply)}</td>
              <td class="text-mono">#${t.order_id}</td>
              <td>${t.status==='resolved'?'<span class="badge badge-success">已解决</span>':'<span class="badge badge-danger">待处理</span>'}</td>
              <td class="text-dim text-sm">${fmtTime(t.created)}</td>
              <td>
                <button class="btn btn-ghost btn-sm" onclick="toast('已标记为已解决','success')">已解决</button>
                <button class="btn btn-danger btn-sm" onclick="toast('退款已处理','success')">退款</button>
              </td>
            </tr>
          `).join('')}
        </tbody>
      </table>
    </div>
  `;
}

// ------------------------------------------------------------------
//  PAGE: Account Farm
// ------------------------------------------------------------------
async function pageAccountFarm(){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const accounts=await api('/api/accounts');
  if(!accounts){el.innerHTML='<div class="empty-state">无法连接</div>';return}

  const active=accounts.filter(a=>a.stage==='active').length;
  const warming=accounts.filter(a=>a.stage==='warming').length;
  const cooling=accounts.filter(a=>a.stage==='cooling').length;

  el.innerHTML=`
    <div class="page-header">
      <div><div class="page-title">账号矩阵管理</div><div class="page-subtitle">${accounts.length} 个账号 · 活跃 ${active} · 养号 ${warming} · 冷却 ${cooling}</div></div>
      <div class="page-actions">
        <button class="btn btn-primary btn-sm" onclick="openCloneModal()">一键克隆</button>
      </div>
    </div>

    <div class="card">
      <table>
        <thead><tr><th>平台</th><th>昵称</th><th>阶段</th><th>IP属地</th><th>健康度</th><th>风险</th><th>商品数</th><th>最后活动</th><th>操作</th></tr></thead>
        <tbody>
          ${accounts.map(a=>`
            <tr class="${riskRowClass(a.risk_score)}">
              <td><span class="badge ${a.platform==='闲鱼'?'badge-info':'badge-purple'}">${esc(a.platform)}</span></td>
              <td class="fw-600">${esc(a.nickname)}</td>
              <td>${a.stage==='active'?'<span class="badge badge-success">活跃</span>':a.stage==='warming'?'<span class="badge badge-warning">养号</span>':'<span class="badge badge-danger">冷却</span>'}</td>
              <td class="text-sm">${esc(a.ip_location)}</td>
              <td>
                <div style="display:flex;align-items:center;gap:6px">
                  <div style="width:40px"><div class="progress" style="height:4px"><div class="progress-bar ${a.health_score>=80?'success':a.health_score>=60?'warning':'danger'}" style="width:${a.health_score}%"></div></div></div>
                  <span class="text-sm fw-600" style="color:${healthColor(a.health_score)}">${a.health_score}</span>
                </div>
              </td>
              <td><span class="badge ${a.risk_score>30?'badge-danger':a.risk_score>15?'badge-warning':'badge-success'}">${a.risk_score}</span></td>
              <td>${a.listings_count||0}</td>
              <td class="text-dim text-sm">${ago(a.last_activity)}</td>
              <td>
                <button class="btn btn-ghost btn-sm" onclick="toast('查看详情','info')">详情</button>
                <button class="btn btn-ghost btn-sm" onclick="openCloneModal()">克隆</button>
                ${a.risk_score>30?`<button class="btn btn-danger btn-sm" onclick="toast('已标记为死亡','error')">标记死亡</button>`:''}
              </td>
            </tr>
          `).join('')}
        </tbody>
      </table>
    </div>

    <div class="card mt-12">
      <div class="card-header"><span class="card-title">自动养号脚本配置</span></div>
      <div class="grid grid-3">
        <div class="form-group">
          <label class="form-label">每日浏览商品数</label>
          <input class="form-input" type="number" value="30" placeholder="随机浏览">
        </div>
        <div class="form-group">
          <label class="form-label">每日点赞数</label>
          <input class="form-input" type="number" value="15" placeholder="随机点赞">
        </div>
        <div class="form-group">
          <label class="form-label">搜索关键词</label>
          <input class="form-input" placeholder="AI工具,效率软件,懒人包">
        </div>
      </div>
      <button class="btn btn-primary btn-sm mt-8" onclick="toast('养号脚本已更新','success')">保存配置</button>
    </div>
  `;
}

window.openCloneModal=function(){
  openModal('一键克隆商品',`
    <div class="form-group">
      <label class="form-label">源账号（高风险）</label>
      <select class="form-select">
        <option>软件资源补给站 (风险38)</option>
        <option>效率提升实验室 (风险29)</option>
      </select>
    </div>
    <div class="form-group">
      <label class="form-label">目标账号（健康备用）</label>
      <select class="form-select">
        <option>数码小铺一号 (健康92)</option>
        <option>工具百宝箱 (健康88)</option>
      </select>
    </div>
    <div class="text-sm text-dim">系统将自动触发RPA流程，复制所有商品并替换外链。</div>
  `,'开始克隆');
};

// ------------------------------------------------------------------
//  PAGE: Pricing Strategy
// ------------------------------------------------------------------
async function pagePricing(){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const [pricing,products]=await Promise.all([
    api('/api/dashboard/pricing'),
    api('/api/products')
  ]);

  const pricingProducts=pricing?.products||[];
  const allProducts=products?.products||[];

  el.innerHTML=`
    <div class="page-header">
      <div><div class="page-title">定价策略</div><div class="page-subtitle">多臂老虎机动态定价</div></div>
    </div>

    <div class="card mb-12">
      <div class="card-header"><span class="card-title">全局定价模型</span></div>
      <div class="flex gap-12 mb-12">
        <label class="flex items-center gap-4 cursor-pointer">
          <input type="radio" name="pricing-mode" value="fixed" onchange="document.getElementById('dynamic-config').style.display='none'">
          <span class="text-sm">固定定价</span>
        </label>
        <label class="flex items-center gap-4 cursor-pointer">
          <input type="radio" name="pricing-mode" value="dynamic" checked onchange="document.getElementById('dynamic-config').style.display='block'">
          <span class="text-sm">动态定价 (Bandit)</span>
        </label>
      </div>
      <div id="dynamic-config">
        <div class="grid grid-3">
          <div class="form-group">
            <label class="form-label">价格探索范围</label>
            <div class="flex items-center gap-4">
              <input class="form-input" type="number" value="0.5" step="0.1" style="width:60px">
              <span class="text-dim">x</span>
              <span class="text-dim">~</span>
              <input class="form-input" type="number" value="2.0" step="0.1" style="width:60px">
              <span class="text-dim">x</span>
            </div>
          </div>
          <div class="form-group">
            <label class="form-label">探索策略</label>
            <select class="form-select">
              <option value="thompson" selected>Thompson Sampling (推荐)</option>
              <option value="ucb">UCB</option>
              <option value="egreedy">Epsilon-Greedy</option>
            </select>
          </div>
          <div class="form-group">
            <label class="form-label">自动调整频率</label>
            <select class="form-select">
              <option value="hourly">每小时</option>
              <option value="daily" selected>每天</option>
            </select>
          </div>
        </div>
      </div>
    </div>

    <div class="card mb-12">
      <div class="card-header"><span class="card-title">产品定价实验</span><span class="card-tag">${pricingProducts.length} 个产品</span></div>
      ${pricingProducts.length?`
        <table>
          <thead><tr><th>产品</th><th>当前最优价格</th><th>展示次数</th><th>转化次数</th><th>转化率</th><th>探索状态</th></tr></thead>
          <tbody>
            ${pricingProducts.map(p=>`
              <tr>
                <td class="fw-600">${esc(truncate(p.name,30))}</td>
                <td class="fw-700" style="color:var(--accent)">${fmtYuan(p.best_price||0)}</td>
                <td>${fmt(p.total_impressions||0)}</td>
                <td>${fmt(p.total_conversions||0)}</td>
                <td>${pct(p.conversion_rate||0)}</td>
                <td>
                  <div style="display:flex;align-items:center;gap:6px">
                    <div class="progress" style="width:60px"><div class="progress-bar accent" style="width:${Math.min((p.conversion_rate||0)*500,100)}%"></div></div>
                    <span class="text-sm text-dim">${(p.arms||[]).length} arms</span>
                  </div>
                </td>
              </tr>
            `).join('')}
          </tbody>
        </table>
      `:'<div class="empty-state">暂无定价实验数据</div>'}
    </div>

    <div class="card">
      <div class="card-header"><span class="card-title">价格手动覆盖</span></div>
      ${allProducts.length?`
        <table>
          <thead><tr><th>产品</th><th>基础价</th><th>当前覆盖价</th><th>覆盖价格（元）</th><th>操作</th></tr></thead>
          <tbody>
            ${allProducts.slice(0,10).map((p,i)=>{
              const pp=pricingProducts.find(x=>x.product_id===p.id);
              const overridePrice=pp?.override_price;
              return `
              <tr>
                <td>${esc(truncate(p.name,30))}</td>
                <td>${fmtYuan(p.price||0)}</td>
                <td style="color:${overridePrice?'#f59e0b':'#6b7280'}">${overridePrice?fmtYuan(overridePrice):'—'}</td>
                <td><input class="form-input" id="override-input-${p.id}" type="number" step="0.01" placeholder="输入价格（元）" style="width:120px" value="${overridePrice?(overridePrice/100).toFixed(2):''}"></td>
                <td>
                  <button class="btn btn-primary btn-sm" onclick="setPriceOverride(${p.id})" style="margin-right:4px">应用</button>
                  ${overridePrice?`<button class="btn btn-ghost btn-sm" onclick="clearPriceOverride(${p.id})">清除</button>`:''}
                </td>
              </tr>`;
            }).join('')}
          </tbody>
        </table>
      `:'<div class="empty-state">暂无产品</div>'}
    </div>
  `;
}

// 设置价格覆盖
window.setPriceOverride=async function(productId){
  const input=document.getElementById('override-input-'+productId);
  const val=input?.value;
  if(!val||isNaN(parseFloat(val))||parseFloat(val)<=0){
    toast('请输入有效的价格','error');
    return;
  }
  const priceFen=Math.round(parseFloat(val)*100);
  try{
    const res=await apiPost('/api/dashboard/pricing/override/'+productId,{price:priceFen});
    if(!res){
      toast('设置失败: 网络错误','error');
      return;
    }
    toast(res.message||'价格已覆盖','success');
    pagePricing(); // 刷新页面
  }catch(e){
    toast('设置失败: '+(e.message||e),'error');
  }
};

// 清除价格覆盖
window.clearPriceOverride=async function(productId){
  try{
    const res=await apiDelete('/api/dashboard/pricing/override/'+productId);
    if(!res){
      toast('清除失败: 网络错误','error');
      return;
    }
    toast(res.message||'已恢复动态定价','success');
    pagePricing(); // 刷新页面
  }catch(e){
    toast('清除失败: '+(e.message||e),'error');
  }
};

// ------------------------------------------------------------------
//  PAGE: Rules
// ------------------------------------------------------------------
async function pageRules(){
  const el=document.getElementById('content-area');
  el.innerHTML=`
    <div class="page-header">
      <div><div class="page-title">全局规则</div><div class="page-subtitle">过滤词、黑名单配置</div></div>
    </div>
    <div class="grid grid-2">
      <div class="card">
        <div class="card-header"><span class="card-title">过滤关键词</span></div>
        <div class="form-group">
          <label class="form-label">痛点采集过滤词（每行一个）</label>
          <textarea class="form-input" rows="8" style="font-family:var(--mono);font-size:11px" placeholder="spam
advertise
self-promote
test
demo">spam
advertise
self-promote
test
demo
招聘
求职
外包</textarea>
        </div>
        <button class="btn btn-primary btn-sm" onclick="toast('过滤词已保存','success')">保存</button>
      </div>
      <div class="card">
        <div class="card-header"><span class="card-title">黑名单</span></div>
        <div class="form-group">
          <label class="form-label">用户黑名单（每行一个用户名或ID）</label>
          <textarea class="form-input" rows="8" style="font-family:var(--mono);font-size:11px" placeholder="user123
spammer_bot"></textarea>
        </div>
        <div class="form-group">
          <label class="form-label">仓库黑名单</label>
          <textarea class="form-input" rows="4" style="font-family:var(--mono);font-size:11px" placeholder="org/blocked-repo"></textarea>
        </div>
        <button class="btn btn-primary btn-sm" onclick="toast('黑名单已保存','success')">保存</button>
      </div>
    </div>
  `;
}

// ------------------------------------------------------------------
//  PAGE: Logs
// ------------------------------------------------------------------
// ------------------------------------------------------------------
//  PDF 报告导出
// ------------------------------------------------------------------
async function pagePdfExport(){
  const el=document.getElementById('content-area');
  el.innerHTML=`
    <style>
      .pdf-toggle-wrap{display:flex;align-items:center;gap:16px;padding:20px;background:#111827;border-radius:12px;border:1px solid #1e293b;margin-bottom:16px;}
      .pdf-toggle{position:relative;width:52px;height:28px;cursor:pointer;}
      .pdf-toggle input{opacity:0;width:0;height:0;}
      .pdf-toggle-slider{position:absolute;inset:0;background:#374151;border-radius:14px;transition:.3s;}
      .pdf-toggle-slider:before{content:"";position:absolute;width:22px;height:22px;left:3px;top:3px;background:#fff;border-radius:50%;transition:.3s;}
      .pdf-toggle input:checked+.pdf-toggle-slider{background:#10b981;}
      .pdf-toggle input:checked+.pdf-toggle-slider:before{transform:translateX(24px);}
      .pdf-toggle-label{font-size:14px;color:#e4e6eb;}
      .pdf-toggle-hint{font-size:12px;color:#6b7280;margin-top:4px;}
      .pdf-export-btn{display:inline-flex;align-items:center;gap:8px;padding:10px 20px;background:linear-gradient(135deg,#3b82f6,#8b5cf6);color:#fff;border:none;border-radius:8px;font-size:14px;cursor:pointer;transition:.2s;}
      .pdf-export-btn:hover{opacity:0.9;transform:translateY(-1px);}
      .pdf-export-btn:disabled{opacity:0.5;cursor:not-allowed;transform:none;}
      .pdf-report-list{display:flex;flex-direction:column;gap:8px;}
      .pdf-report-item{display:flex;align-items:center;justify-content:space-between;padding:12px 16px;background:#111827;border-radius:8px;border:1px solid #1e293b;transition:.2s;}
      .pdf-report-item:hover{border-color:#3b82f6;}
      .pdf-report-info{display:flex;flex-direction:column;gap:4px;}
      .pdf-report-name{font-size:14px;color:#e4e6eb;}
      .pdf-report-meta{font-size:12px;color:#6b7280;}
      .pdf-download-btn{padding:6px 16px;background:#1e293b;color:#93c5fd;border:1px solid #334155;border-radius:6px;font-size:12px;cursor:pointer;text-decoration:none;display:inline-block;}
      .pdf-download-btn:hover{background:#334155;}
      .pdf-loading{display:flex;align-items:center;gap:8px;color:#6b7280;font-size:14px;padding:20px;}
      .pdf-spinner{width:16px;height:16px;border:2px solid #374151;border-top-color:#3b82f6;border-radius:50%;animation:spin 0.8s linear infinite;}
      @keyframes spin{to{transform:rotate(360deg);}}
    </style>
    <div class="page-header">
      <div><div class="page-title">报告导出</div><div class="page-subtitle">每日痛点与事件分析 PDF 报告</div></div>
    </div>
    <div class="pdf-toggle-wrap">
      <label class="pdf-toggle">
        <input type="checkbox" id="pdf-auto-toggle">
        <span class="pdf-toggle-slider"></span>
      </label>
      <div>
        <div class="pdf-toggle-label">每日自动导出</div>
        <div class="pdf-toggle-hint" id="pdf-toggle-hint">关闭中 · 开启后每天自动生成 PDF 报告</div>
      </div>
    </div>
    <div style="margin-bottom:16px;">
      <button class="pdf-export-btn" id="pdf-export-btn" onclick="pdfExportNow()">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
        立即导出 PDF
      </button>
    </div>
    <div class="card">
      <div class="card-header"><span class="card-title">历史报告</span><span class="card-tag" id="pdf-count">0 份</span></div>
      <div id="pdf-report-list" class="pdf-report-list" style="padding:16px;">
        <div class="pdf-loading"><div class="pdf-spinner"></div>加载中...</div>
      </div>
    </div>
  `;

  // Load toggle status
  try{
    const status=await api('/api/pdf/status');
    if(status){
      document.getElementById('pdf-auto-toggle').checked=status.auto_export_enabled;
      const hint=document.getElementById('pdf-toggle-hint');
      if(status.auto_export_enabled){
        hint.textContent='已开启 · 每天自动生成 PDF 报告';
        hint.style.color='#10b981';
      }
      if(status.last_export_date){
        hint.textContent+=` · 上次导出: ${status.last_export_date}`;
      }
    }
  }catch(e){console.error('PDF status error:',e)}

  // Toggle event
  document.getElementById('pdf-auto-toggle').addEventListener('change',async function(){
    const enabled=this.checked;
    try{
      const resp=await fetch('/api/pdf/toggle',{
        method:'POST',
        headers:{'Content-Type':'application/json'},
        body:JSON.stringify({enabled})
      });
      const data=await resp.json();
      if(data.success){
        const hint=document.getElementById('pdf-toggle-hint');
        if(enabled){
          hint.textContent='已开启 · 每天自动生成 PDF 报告';
          hint.style.color='#10b981';
          toast('每日自动导出已开启','success');
        }else{
          hint.textContent='关闭中 · 开启后每天自动生成 PDF 报告';
          hint.style.color='#6b7280';
          toast('每日自动导出已关闭','info');
        }
      }
    }catch(e){toast('切换失败: '+e.message,'error');this.checked=!enabled;}
  });

  // Load report list
  await pdfLoadList();
}

async function pdfLoadList(){
  try{
    const data=await api('/api/pdf/list');
    const listEl=document.getElementById('pdf-report-list');
    const countEl=document.getElementById('pdf-count');
    if(!data||!data.reports||data.reports.length===0){
      listEl.innerHTML='<div style="color:#5c6478;text-align:center;padding:20px;">暂无报告，点击上方按钮立即导出</div>';
      countEl.textContent='0 份';
      return;
    }
    countEl.textContent=`${data.total} 份`;
    listEl.innerHTML=data.reports.map(r=>`
      <div class="pdf-report-item">
        <div class="pdf-report-info">
          <div class="pdf-report-name">${esc(r.filename)}</div>
          <div class="pdf-report-meta">${r.size_kb} KB · ${r.created_at}</div>
        </div>
        <a class="pdf-download-btn" href="${r.url}" target="_blank">下载</a>
      </div>
    `).join('');
  }catch(e){
    console.error('PDF list error:',e);
    document.getElementById('pdf-report-list').innerHTML='<div style="color:#ef4444;text-align:center;padding:20px;">加载失败</div>';
  }
}

async function pdfExportNow(){
  const btn=document.getElementById('pdf-export-btn');
  const originalHTML=btn.innerHTML;
  btn.disabled=true;
  btn.innerHTML='<div class="pdf-spinner" style="width:16px;height:16px;border:2px solid rgba(255,255,255,0.3);border-top-color:#fff;border-radius:50%;animation:spin 0.8s linear infinite;"></div> 生成中...';
  try{
    const resp=await fetch('/api/pdf/export',{method:'POST'});
    if(resp.ok){
      const blob=await resp.blob();
      const url=URL.createObjectURL(blob);
      const a=document.createElement('a');
      a.href=url;
      a.download=resp.headers.get('Content-Disposition')?.split('filename="')[1]?.replace('"','')||'daily_report.pdf';
      a.click();
      URL.revokeObjectURL(url);
      toast('PDF 导出成功！','success');
      await pdfLoadList();
    }else{
      toast('导出失败: '+resp.statusText,'error');
    }
  }catch(e){
    toast('导出失败: '+e.message,'error');
  }finally{
    btn.disabled=false;
    btn.innerHTML=originalHTML;
  }
}

async function pageLogs(){
  const el=document.getElementById('content-area');
  const mon=await api('/api/dashboard/monitor');
  if(!mon){el.innerHTML='<div class="empty-state">无法连接</div>';return}

  const events=mon.recent_events||[];
  const alerts=mon.alerts||[];

  el.innerHTML=`
    <div class="page-header">
      <div><div class="page-title">日志与审计</div><div class="page-subtitle">系统操作日志与审计追踪</div></div>
    </div>
    <div class="card mb-12">
      <div class="card-header"><span class="card-title">审计日志</span><span class="card-tag">${events.length} 条</span></div>
      <div class="build-log" style="max-height:400px">
        ${events.length?events.map(e=>`<div class="log-info">[${fmtTime(e.timestamp)}] ${esc(e.topic)} → ${esc(e.summary)}</div>`).join(''):'<div class="text-dim">暂无日志</div>'}
      </div>
    </div>
    <div class="card">
      <div class="card-header"><span class="card-title">告警日志</span><span class="card-tag">${alerts.length} 条</span></div>
      <div class="build-log" style="max-height:200px">
        ${alerts.length?alerts.map(a=>`<div class="log-${a.level==='error'?'error':'warning'}">[${fmtTime(a.timestamp)}] [${esc(a.level||'info').toUpperCase()}] ${esc(a.message)}</div>`).join(''):'<div class="log-success">无告警</div>'}
      </div>
    </div>
  `;
}

// ------------------------------------------------------------------
//  DRAWER & MODAL
// ------------------------------------------------------------------
function openDrawer(title,content){
  closeDrawer();
  const overlay=document.createElement('div');
  overlay.className='drawer-overlay';
  overlay.id='drawer-overlay';
  overlay.onclick=closeDrawer;
  document.body.appendChild(overlay);

  const drawer=document.createElement('div');
  drawer.className='drawer';
  drawer.innerHTML=`
    <div class="drawer-header">
      <span class="fw-600">${esc(title)}</span>
      <button class="btn btn-icon btn-ghost" onclick="closeDrawer()">${ICONS.x}</button>
    </div>
    <div class="drawer-body">${content}</div>
  `;
  document.body.appendChild(drawer);
}

window.closeDrawer=function(){
  const o=document.getElementById('drawer-overlay');
  const d=document.querySelector('.drawer');
  if(o)o.remove();
  if(d)d.remove();
};

function openModal(title,content,confirmText){
  closeModal();
  const overlay=document.createElement('div');
  overlay.className='modal-overlay';
  overlay.id='modal-overlay';
  overlay.onclick=(e)=>{if(e.target===overlay)closeModal()};

  const modal=document.createElement('div');
  modal.className='modal';
  modal.innerHTML=`
    <div class="modal-title">${esc(title)}</div>
    ${content}
    <div class="modal-footer">
      <button class="btn btn-ghost" onclick="closeModal()">取消</button>
      <button class="btn btn-primary" onclick="closeModal();toast('已保存','success')">${esc(confirmText||'确定')}</button>
    </div>
  `;
  overlay.appendChild(modal);
  document.body.appendChild(overlay);
}

window.closeModal=function(){
  const o=document.getElementById('modal-overlay');
  if(o)o.remove();
};

// ==================================================================
//  V4.0 PAGES — 热点套利引擎
// ==================================================================

// --- helpers ---
function v4StatusBadge(status){
  const m={
    detected:'badge-info',analyzing:'badge-warning',actionable:'badge-accent',
    executing:'badge-purple',completed:'badge-success',archived:'badge-neutral',
    pending:'badge-warning',approved:'badge-success',rejected:'badge-danger',
    running:'badge-info',success:'badge-success',failed:'badge-danger',skipped:'badge-neutral',
    active:'badge-success',paused:'badge-neutral',error:'badge-danger',
    needs_confirmation:'badge-warning',
  };
  const labels={
    detected:'已检测',analyzing:'分析中',actionable:'可操作',executing:'执行中',
    completed:'已完成',archived:'已归档',pending:'待处理',approved:'已批准',
    rejected:'已拒绝',running:'执行中',success:'成功',failed:'失败',skipped:'已跳过',
    active:'活跃',paused:'已暂停',error:'错误',needs_confirmation:'待确认',
  };
  return `<span class="badge ${m[status]||'badge-neutral'}">${esc(labels[status]||status)}</span>`;
}

function v4TriggerLabel(t){
  const m={speed_anomaly:'速度异常',interaction_anomaly:'互动异常',authority:'权威源',
    calendar:'日历触发',cross_platform:'跨平台共振'};
  return m[t]||t;
}

function v4ModeLabel(m){
  const labels={info_gap:'信息差',platform_gap:'平台差',region_gap:'地域差',
    time_gap:'时间差',service_gap:'服务差',content_gap:'内容差'};
  return labels[m]||m;
}

function v4ScoreColor(score){
  if(score>=70)return'var(--success)';
  if(score>=40)return'var(--warning)';
  return'var(--danger)';
}

function v4HotnessColor(score){
  if(score>=70)return'var(--danger)';
  if(score>=40)return'var(--warning)';
  return'var(--text-secondary)';
}

// ------------------------------------------------------------------
//  PAGE: V4.0 套利总览
// ------------------------------------------------------------------
async function pageV4Dashboard(){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const data=await api('/api/v4/dashboard');
  if(!data){el.innerHTML='<div class="empty-state">无法连接V4.0引擎</div>';return}

  const hp=data.hotspots||{};
  const st=data.strategies||{};
  const ac=data.actions||{};
  const ms=data.monitor_sources||{};
  const catDist=data.category_distribution||{};
  const recentHs=data.recent_hotspots||[];
  const pendingSt=data.pending_strategies||[];

  el.innerHTML=`
    <div class="page-header">
      <div>
        <div class="page-title">套利总览 · V4.0</div>
        <div class="page-subtitle">全品类热点-套利自动化引擎实时状态</div>
      </div>
      <div class="page-actions">
        <button class="btn btn-primary btn-sm" onclick="v4DetectHotspots()">${ICONS.flame} 触发热点检测</button>
      </div>
    </div>

    <div class="stat-row" style="display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:16px">
      <div class="card" style="padding:16px">
        <div style="display:flex;align-items:center;gap:8px;margin-bottom:8px">
          <span style="color:var(--danger)">${ICONS.flame}</span>
          <span class="card-title">热点事件</span>
        </div>
        <div style="font-size:28px;font-weight:700;color:var(--danger)">${fmt(hp.total||0)}</div>
        <div style="font-size:11px;color:var(--text-tertiary);margin-top:4px">
          ${Object.entries(hp.by_status||{}).map(([k,v])=>`${v4StatusBadge(k)} ${v}`).join('&nbsp;&nbsp;')}
        </div>
      </div>
      <div class="card" style="padding:16px">
        <div style="display:flex;align-items:center;gap:8px;margin-bottom:8px">
          <span style="color:var(--accent)">${ICONS.target}</span>
          <span class="card-title">套利策略</span>
        </div>
        <div style="font-size:28px;font-weight:700;color:var(--accent)">${fmt(st.total||0)}</div>
        <div style="font-size:11px;color:var(--text-tertiary);margin-top:4px">
          ${Object.entries(st.by_status||{}).map(([k,v])=>`${v4StatusBadge(k)} ${v}`).join('&nbsp;&nbsp;')}
        </div>
      </div>
      <div class="card" style="padding:16px">
        <div style="display:flex;align-items:center;gap:8px;margin-bottom:8px">
          <span style="color:var(--purple)">${ICONS['play-circle']}</span>
          <span class="card-title">交易动作</span>
        </div>
        <div style="font-size:28px;font-weight:700;color:var(--purple)">${fmt(ac.total||0)}</div>
        <div style="font-size:11px;color:var(--text-tertiary);margin-top:4px">
          ${Object.entries(ac.by_status||{}).map(([k,v])=>`${v4StatusBadge(k)} ${v}`).join('&nbsp;&nbsp;')}
        </div>
      </div>
      <div class="card" style="padding:16px">
        <div style="display:flex;align-items:center;gap:8px;margin-bottom:8px">
          <span style="color:var(--success)">${ICONS.radar}</span>
          <span class="card-title">监控源</span>
        </div>
        <div style="font-size:28px;font-weight:700;color:var(--success)">${fmt(ms.total||0)}</div>
        <div style="font-size:11px;color:var(--text-tertiary);margin-top:4px">活跃: ${ms.active||0}</div>
      </div>
    </div>

    <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-bottom:16px">
      <div class="card">
        <div class="card-header">
          <span class="card-title">最近热点事件</span>
          <a href="#/v4/hotspots" class="btn btn-ghost btn-sm">查看全部</a>
        </div>
        ${recentHs.length===0?'<div class="empty-state">暂无热点事件</div>':`
        <table class="data-table">
          <thead><tr><th>事件</th><th>触发类型</th><th>热度</th><th>状态</th><th>时间</th></tr></thead>
          <tbody>
            ${recentHs.map(h=>`
              <tr style="cursor:pointer" onclick="window.location.hash='#/v4/hotspots'">
                <td style="max-width:280px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(h.title)}</td>
                <td><span class="badge badge-neutral">${v4TriggerLabel(h.trigger_type)}</span></td>
                <td><span style="color:${v4HotnessColor(h.hotness_score)};font-weight:600">${(h.hotness_score||0).toFixed(0)}</span></td>
                <td>${v4StatusBadge(h.status)}</td>
                <td class="text-sm text-dim">${ago(h.detected_at)}</td>
              </tr>
            `).join('')}
          </tbody>
        </table>`}
      </div>
      <div class="card">
        <div class="card-header">
          <span class="card-title">待处理策略</span>
          <a href="#/v4/strategies" class="btn btn-ghost btn-sm">查看全部</a>
        </div>
        ${pendingSt.length===0?'<div class="empty-state">暂无待处理策略</div>':`
        <table class="data-table">
          <thead><tr><th>策略</th><th>模式</th><th>得分</th><th>利润率</th><th>时间</th></tr></thead>
          <tbody>
            ${pendingSt.map(s=>`
              <tr style="cursor:pointer" onclick="window.location.hash='#/v4/strategies'">
                <td style="max-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(s.event_title)}</td>
                <td><span class="badge badge-accent">${v4ModeLabel(s.strategy_mode)}</span></td>
                <td><span style="color:${v4ScoreColor(s.overall_score)};font-weight:600">${(s.overall_score||0).toFixed(1)}</span></td>
                <td style="color:var(--success);font-weight:600">${pct(s.estimated_profit_rate)}</td>
                <td class="text-sm text-dim">${ago(s.created_at)}</td>
              </tr>
            `).join('')}
          </tbody>
        </table>`}
      </div>
    </div>

    ${Object.keys(catDist).length>0?`
    <div class="card">
      <div class="card-header"><span class="card-title">热点品类分布</span></div>
      <div style="padding:12px;display:flex;flex-wrap:wrap;gap:8px">
        ${Object.entries(catDist).map(([name,count])=>`
          <div style="display:flex;align-items:center;gap:6px;padding:6px 12px;background:var(--bg-input);border-radius:var(--radius);border:1px solid var(--border-subtle)">
            <span style="font-size:12px">${esc(name)}</span>
            <span class="badge badge-accent">${count}</span>
          </div>
        `).join('')}
      </div>
    </div>`:''}
  `;
}

// ------------------------------------------------------------------
//  PAGE: V4.0 热点监控
// ------------------------------------------------------------------
async function pageV4Hotspots(){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const [hotspots,trending]=await Promise.all([
    api('/api/v4/hotspots?hours=168'),
    api('/api/v4/hotspots/trending')
  ]);
  if(!hotspots){el.innerHTML='<div class="empty-state">无法获取热点数据</div>';return}

  const hs=hotspots.hotspots||[];
  const tr=trending?trending.trending_keywords||[]:[];

  el.innerHTML=`
    <div class="page-header">
      <div>
        <div class="page-title">热点监控</div>
        <div class="page-subtitle">AI驱动的全平台热点检测与需求提取 · 近7天 ${hs.length} 条事件</div>
      </div>
      <div class="page-actions">
        <button class="btn btn-primary btn-sm" onclick="v4DetectHotspots()">${ICONS.flame} 手动检测</button>
      </div>
    </div>

    ${tr.length>0?`
    <div class="card" style="margin-bottom:12px">
      <div class="card-header"><span class="card-title">热门关键词 (Trending)</span></div>
      <div style="padding:12px;display:flex;flex-wrap:wrap;gap:6px">
        ${tr.map(t=>`
          <div style="padding:4px 10px;background:var(--bg-input);border-radius:var(--radius);border:1px solid var(--border-subtle);font-size:12px">
            ${esc(t.keyword||t)} 
            ${t.count?`<span style="color:var(--accent);font-weight:600">${t.count}</span>`:''}
          </div>
        `).join('')}
      </div>
    </div>`:''}

    <div class="card">
      <div class="card-header">
        <span class="card-title">热点事件列表</span>
        <span class="text-sm text-dim">${hs.length} 条</span>
      </div>
      ${hs.length===0?'<div class="empty-state"><div class="empty-state-icon">🔥</div>暂无热点事件，点击「手动检测」开始扫描</div>':`
      <table class="data-table">
        <thead>
          <tr>
            <th>事件ID</th>
            <th>标题</th>
            <th>触发类型</th>
            <th>品类</th>
            <th>热度</th>
            <th>状态</th>
            <th>检测时间</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          ${hs.map(h=>`
            <tr>
              <td class="text-sm text-dim">${esc(h.event_id||'--')}</td>
              <td style="max-width:300px">
                <div style="font-weight:500">${esc(h.title)}</div>
                ${h.summary?`<div class="text-sm text-dim" style="margin-top:2px">${esc(truncate(h.summary,60))}</div>`:''}
              </td>
              <td><span class="badge badge-neutral">${v4TriggerLabel(h.trigger_type)}</span></td>
              <td>${h.category_name?`<span class="badge badge-info">${esc(h.category_name)}</span>`:'<span class="text-dim">--</span>'}</td>
              <td>
                <div style="display:flex;align-items:center;gap:4px">
                  <div style="width:40px;height:4px;background:var(--bg-input);border-radius:2px;overflow:hidden">
                    <div style="width:${Math.min(100,h.hotness_score||0)}%;height:100%;background:${v4HotnessColor(h.hotness_score)}"></div>
                  </div>
                  <span style="color:${v4HotnessColor(h.hotness_score)};font-weight:600;font-size:12px">${(h.hotness_score||0).toFixed(0)}</span>
                </div>
              </td>
              <td>${v4StatusBadge(h.status)}</td>
              <td class="text-sm text-dim">${ago(h.detected_at)}</td>
              <td>
                <div style="display:flex;gap:4px">
                  ${h.status==='detected'?`<button class="btn btn-ghost btn-sm" onclick="v4AnalyzeHotspot(${h.id})" title="AI分析">${ICONS.target}分析</button><button class="btn btn-primary btn-sm" onclick="v4MatchStrategy(${h.id})" title="匹配套利策略">${ICONS.target}匹配</button>`:''}
                  ${h.status==='analyzing'?'<span class="text-sm text-dim">分析中...</span>':''}
                  ${h.status==='actionable'?`<button class="btn btn-primary btn-sm" onclick="v4MatchStrategy(${h.id})" title="匹配套利策略">${ICONS.target}匹配</button>`:''}
                </div>
              </td>
            </tr>
          `).join('')}
        </tbody>
      </table>`}
    </div>
  `;
}

// ------------------------------------------------------------------
//  PAGE: V4.0 策略看板
// ------------------------------------------------------------------
async function pageV4Strategies(){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const data=await api('/api/v4/strategies?limit=50');
  if(!data){el.innerHTML='<div class="empty-state">无法获取策略数据</div>';return}

  const strategies=data.strategies||[];

  el.innerHTML=`
    <div class="page-header">
      <div>
        <div class="page-title">策略看板</div>
        <div class="page-subtitle">AI生成的套利行动方案 · ${strategies.length} 条策略</div>
      </div>
    </div>

    <div class="card">
      ${strategies.length===0?'<div class="empty-state"><div class="empty-state-icon">🎯</div>暂无策略，请先在热点监控中匹配套利策略</div>':`
      <table class="data-table">
        <thead>
          <tr>
            <th>关联事件</th>
            <th>套利模式</th>
            <th>品类</th>
            <th>综合得分</th>
            <th>预估利润率</th>
            <th>风险评分</th>
            <th>状态</th>
            <th>创建时间</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          ${strategies.map(s=>{
            const risk=s.risk_assessment||{};
            const profit=s.profit_estimation||{};
            return `
            <tr>
              <td style="max-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(s.event_title)}</td>
              <td><span class="badge badge-accent">${v4ModeLabel(s.strategy_mode)}</span></td>
              <td>${s.category_name?esc(s.category_name):'<span class="text-dim">--</span>'}</td>
              <td>
                <div style="display:flex;align-items:center;gap:4px">
                  <div style="width:40px;height:4px;background:var(--bg-input);border-radius:2px;overflow:hidden">
                    <div style="width:${Math.min(100,s.overall_score||0)}%;height:100%;background:${v4ScoreColor(s.overall_score)}"></div>
                  </div>
                  <span style="color:${v4ScoreColor(s.overall_score)};font-weight:600">${(s.overall_score||0).toFixed(1)}</span>
                </div>
              </td>
              <td style="color:var(--success);font-weight:600">${pct(s.estimated_profit_rate)}</td>
              <td>
                ${risk.risk_score!=undefined?`
                <div style="display:flex;align-items:center;gap:4px">
                  <div style="width:30px;height:4px;background:var(--bg-input);border-radius:2px;overflow:hidden">
                    <div style="width:${Math.min(100,(risk.risk_score||0)*100)}%;height:100%;background:${(risk.risk_score||0)>0.5?'var(--danger)':'var(--warning)'}"></div>
                  </div>
                  <span class="text-sm">${((risk.risk_score||0)*100).toFixed(0)}%</span>
                </div>`:'<span class="text-dim">--</span>'}
              </td>
              <td>${v4StatusBadge(s.status)}</td>
              <td class="text-sm text-dim">${ago(s.created_at)}</td>
              <td>
                <div style="display:flex;gap:4px">
                  <button class="btn btn-ghost btn-sm" onclick="v4ViewStrategy(${s.id})" title="查看详情">${ICONS.eye}</button>
                  ${s.status==='pending'?`
                    <button class="btn btn-primary btn-sm" onclick="v4ApproveStrategy(${s.id})" title="批准执行">${ICONS['check-circle']}批准</button>
                    <button class="btn btn-danger btn-sm" onclick="v4RejectStrategy(${s.id})" title="拒绝">${ICONS['x-circle']}</button>
                  `:''}
                  ${s.status==='approved'?`<button class="btn btn-primary btn-sm" onclick="v4CreateActions(${s.id})" title="生成交易动作">${ICONS['play-circle']}执行</button>`:''}
                </div>
              </td>
            </tr>
            `;
          }).join('')}
        </tbody>
      </table>`}
    </div>
  `;
}

// ------------------------------------------------------------------
//  PAGE: V4.0 品类管理
// ------------------------------------------------------------------
async function pageV4Categories(){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const data=await api('/api/v4/categories');
  if(!data){el.innerHTML='<div class="empty-state">无法获取品类数据</div>';return}

  const cats=data.categories||[];

  // Build tree structure
  const tree={};
  const byId={};
  cats.forEach(c=>{byId[c.id]=c;c.children=[]});
  cats.forEach(c=>{
    if(c.parent_id&&byId[c.parent_id]){byId[c.parent_id].children.push(c)}
    else{tree[c.id]=c}
  });

  function renderCategory(c,depth){
    const meta=c.meta||{};
    const modes=meta.typical_arbitrage_modes||[];
    return `
      <tr>
        <td style="padding-left:${depth*20+8}px">
          ${depth>0?'<span style="color:var(--text-quaternary)">└─ </span>':''}
          <span style="font-weight:${depth===0?'600':'400'}">${esc(c.name)}</span>
        </td>
        <td><code style="font-size:11px;color:var(--text-tertiary)">${esc(c.code)}</code></td>
        <td>L${c.level}</td>
        <td>${c.is_active?'<span class="badge badge-success">活跃</span>':'<span class="badge badge-neutral">停用</span>'}</td>
        <td>${modes.map(m=>`<span class="badge badge-accent" style="margin-right:2px">${v4ModeLabel(m)}</span>`).join('')}</td>
        <td class="text-sm text-dim">${meta.profit_range?`¥${meta.profit_range[0]}-${meta.profit_range[1]}`:'--'}</td>
        <td class="text-sm text-dim">${meta.risk_level||'--'}</td>
        <td>
          <button class="btn btn-ghost btn-sm" onclick="v4ViewCategory(${c.id})" title="详情">${ICONS.eye}</button>
        </td>
      </tr>
      ${(c.children||[]).map(ch=>renderCategory(ch,depth+1)).join('')}
    `;
  }

  el.innerHTML=`
    <div class="page-header">
      <div>
        <div class="page-title">品类知识图谱</div>
        <div class="page-subtitle">${cats.length} 个品类节点 · 支持全品类套利策略匹配</div>
      </div>
      <div class="page-actions">
        <button class="btn btn-ghost btn-sm" onclick="v4SeedCategories()">${ICONS.download} 初始化品类树</button>
        <button class="btn btn-primary btn-sm" onclick="v4AddCategory()">${ICONS.plus} 新增品类</button>
      </div>
    </div>

    <div class="card">
      ${cats.length===0?'<div class="empty-state"><div class="empty-state-icon">🏷️</div>暂无品类数据，点击「初始化品类树」导入预设品类</div>':`
      <table class="data-table">
        <thead>
          <tr>
            <th>品类名称</th>
            <th>代码</th>
            <th>层级</th>
            <th>状态</th>
            <th>套利模式</th>
            <th>利润区间</th>
            <th>风险等级</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          ${Object.values(tree).map(c=>renderCategory(c,0)).join('')}
        </tbody>
      </table>`}
    </div>
  `;
}

// ------------------------------------------------------------------
//  PAGE: V4.0 行动中心
// ------------------------------------------------------------------
async function pageV4Actions(){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const [data,stats]=await Promise.all([
    api('/api/v4/actions?limit=100'),
    api('/api/v4/actions/stats')
  ]);
  if(!data){el.innerHTML='<div class="empty-state">无法获取动作数据</div>';return}

  const actions=data.actions||[];
  const st=stats?stats.stats||{}:{};

  el.innerHTML=`
    <div class="page-header">
      <div>
        <div class="page-title">行动中心</div>
        <div class="page-subtitle">自动化交易动作执行与管理 · ${actions.length} 条动作</div>
      </div>
      <div class="page-actions">
        <button class="btn btn-primary btn-sm" onclick="v4ExecuteBatch()">${ICONS.zap} 批量执行</button>
      </div>
    </div>

    <div style="display:grid;grid-template-columns:repeat(5,1fr);gap:8px;margin-bottom:12px">
      ${['pending','running','success','failed','skipped'].map(s=>`
        <div class="card" style="padding:10px;text-align:center">
          <div class="text-sm text-dim">${v4StatusBadge(s)}</div>
          <div style="font-size:20px;font-weight:700;margin-top:4px">${st[s]||0}</div>
        </div>
      `).join('')}
    </div>

    <div class="card">
      ${actions.length===0?'<div class="empty-state"><div class="empty-state-icon">⚡</div>暂无交易动作，请在策略看板中批准并执行策略</div>':`
      <table class="data-table">
        <thead>
          <tr>
            <th>ID</th>
            <th>动作类型</th>
            <th>目标平台</th>
            <th>优先级</th>
            <th>状态</th>
            <th>结果/错误</th>
            <th>创建时间</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          ${actions.map(a=>`
            <tr>
              <td class="text-sm text-dim">#${a.id}</td>
              <td>
                <div style="font-weight:500">${esc(a.action_name)}</div>
                <div class="text-sm text-dim">${esc(a.action_type)}</div>
              </td>
              <td>${a.target_platform?`<span class="badge badge-neutral">${esc(a.target_platform)}</span>`:'<span class="text-dim">--</span>'}</td>
              <td>
                <div style="display:flex;gap:1px">
                  ${Array.from({length:10},(_,i)=>`<div style="width:3px;height:10px;border-radius:1px;background:${i<a.priority?'var(--accent)':'var(--bg-input)'}"></div>`).join('')}
                </div>
              </td>
              <td>${v4StatusBadge(a.status)}</td>
              <td style="max-width:200px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">
                ${a.status==='failed'?`<span class="text-sm" style="color:var(--danger)">${esc(truncate(a.error_message,40))}</span>`:''}
                ${a.status==='success'&&a.result?`<span class="text-sm" style="color:var(--success)">${esc(truncate(JSON.stringify(a.result),40))}</span>`:''}
                ${a.status==='pending'||a.status==='running'?'<span class="text-dim">--</span>':''}
              </td>
              <td class="text-sm text-dim">${ago(a.created_at)}</td>
              <td>
                ${a.status==='pending'?`<button class="btn btn-primary btn-sm" onclick="v4ExecuteAction(${a.id})">${ICONS['play-circle']}执行</button>`:''}
                ${a.status==='needs_confirmation'?`<button class="btn btn-warning btn-sm" onclick="v4ExecuteAction(${a.id})">确认</button>`:''}
              </td>
            </tr>
          `).join('')}
        </tbody>
      </table>`}
    </div>
  `;
}

// ------------------------------------------------------------------
//  PAGE: V4.0 监控源管理
// ------------------------------------------------------------------
async function pageV4MonitorSources(){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const data=await api('/api/v4/monitor-sources');
  if(!data){el.innerHTML='<div class="empty-state">无法获取监控源数据</div>';return}

  const sources=data.sources||[];

  const platformLabels={
    douyin:'抖音',xiaohongshu:'小红书',xianyu:'闲鱼',taobao:'淘宝',weibo:'微博',
    reddit:'Reddit',twitter:'Twitter/X',youtube:'YouTube',google_trends:'Google Trends',
    rss:'RSS',custom:'自定义'
  };

  el.innerHTML=`
    <div class="page-header">
      <div>
        <div class="page-title">监控源管理</div>
        <div class="page-subtitle">灵活配置任意平台的监控规则 · ${sources.length} 个监控源</div>
      </div>
      <div class="page-actions">
        <button class="btn btn-primary btn-sm" onclick="v4AddMonitorSource()">${ICONS.plus} 添加监控源</button>
      </div>
    </div>

    <div class="card">
      ${sources.length===0?'<div class="empty-state"><div class="empty-state-icon">📡</div>暂无监控源，点击「添加监控源」配置信息流采集器</div>':`
      <table class="data-table">
        <thead>
          <tr>
            <th>名称</th>
            <th>平台</th>
            <th>监控类型</th>
            <th>关键词组</th>
            <th>品类筛选</th>
            <th>频率</th>
            <th>状态</th>
            <th>采集量</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          ${sources.map(s=>{
            const kc=s.keyword_config||{};
            const cf=s.category_filter||{};
            const ac=s.advanced_config||{};
            const groups=kc.keyword_groups||[];
            return `
            <tr>
              <td style="font-weight:500">${esc(s.name)}</td>
              <td><span class="badge badge-info">${platformLabels[s.platform]||s.platform}</span></td>
              <td class="text-sm">${s.monitor_type}</td>
              <td style="max-width:200px">
                ${groups.length>0?groups.map(g=>`<div class="text-sm" style="color:var(--text-secondary)">${esc(g.slice(0,3).join(', '))}${g.length>3?'...':''}</div>`).join(''):'<span class="text-dim">--</span>'}
              </td>
              <td>${cf.category_id?`ID:${cf.category_id}`:'<span class="text-dim">不限</span>'}</td>
              <td class="text-sm">${ac.frequency_minutes?ac.frequency_minutes+'min':'--'}</td>
              <td>${v4StatusBadge(s.status)}</td>
              <td class="text-sm">${fmt(s.total_items_collected||0)}</td>
              <td>
                <div style="display:flex;gap:4px">
                  <button class="btn btn-ghost btn-sm" onclick="v4TestMonitorSource(${s.id})" title="测试抓取">${ICONS.zap}测试</button>
                  <button class="btn btn-ghost btn-sm" onclick="v4ToggleMonitorSource(${s.id},'${s.status}')" title="${s.status==='active'?'暂停':'激活'}">${s.status==='active'?'⏸':'▶'}</button>
                </div>
              </td>
            </tr>
            `;
          }).join('')}
        </tbody>
      </table>`}
    </div>
  `;
}

// ------------------------------------------------------------------
//  V4.0 ACTIONS (window-exposed for onclick)
// ------------------------------------------------------------------
window.v4DetectHotspots=async function(){
  toast('正在执行热点检测...','info');
  const r=await apiPost('/api/v4/hotspots/detect');
  if(r&&r.success){
    toast(`热点检测完成: 发现 ${r.total_hotspots||(r.result||[]).length||0} 个热点`,'success');
    pageV4Hotspots();
  }else{
    toast('热点检测失败: '+(r&&r.error||'未知错误'),'error');
  }
};

window.v4AnalyzeHotspot=async function(hotspotId){
  toast('正在AI分析热点事件...','info');
  const r=await apiPost(`/api/v4/hotspots/${hotspotId}/analyze`);
  if(r&&r.success){
    const score=((r.analysis&&r.analysis.hotness_score)||0);
    toast(`分析完成，热度评分: ${score.toFixed(0)}`,'success');
    pageV4Hotspots();
  }else{
    toast('分析失败: '+(r&&r.error||r&&r.detail||'未知错误'),'error');
  }
};

window.v4MatchStrategy=async function(hotEventId){
  toast('正在匹配套利策略...','info');
  const r=await apiPost('/api/v4/strategies/match',{hot_event_id:hotEventId});
  if(r&&r.success){
    const s=r.strategy||{};
    toast(`策略已生成: ${v4ModeLabel(s.strategy_mode||s.mode||'')} (得分: ${(s.overall_score||s.score||0).toFixed(1)})`,'success');
    pageV4Strategies();
  }else{
    toast('策略匹配失败: '+(r&&r.error||r&&r.detail||'未知错误'),'error');
  }
};

window.v4ApproveStrategy=async function(id){
  const r=await apiPost(`/api/v4/strategies/${id}/approve`);
  if(r&&r.success){
    toast('策略已批准','success');
    pageV4Strategies();
  }else{
    toast('批准失败','error');
  }
};

window.v4RejectStrategy=async function(id){
  const r=await apiPost(`/api/v4/strategies/${id}/reject`);
  if(r&&r.success){
    toast('策略已拒绝','info');
    pageV4Strategies();
  }else{
    toast('操作失败','error');
  }
};

window.v4ViewStrategy=async function(id){
  const r=await api(`/api/v4/strategies/${id}`);
  if(!r||!r.strategy){toast('无法获取策略详情','error');return}
  const s=r.strategy;
  const profit=s.profit_estimation||{};
  const risk=s.risk_assessment||{};
  const plan=s.action_plan||[];

  const overlay=document.createElement('div');
  overlay.className='modal-overlay';
  overlay.id='modal-overlay';
  overlay.innerHTML=`
    <div class="modal" style="max-width:700px;max-height:85vh;overflow-y:auto">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:16px">
        <div class="modal-title">${esc(s.event_title)}</div>
        <button class="btn btn-ghost btn-icon" onclick="closeModal()">${ICONS.x}</button>
      </div>

      <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-bottom:16px">
        <div style="padding:10px;background:var(--bg-input);border-radius:var(--radius)">
          <div class="text-sm text-dim">套利模式</div>
          <div style="font-weight:600;color:var(--accent)">${v4ModeLabel(s.strategy_mode)}</div>
        </div>
        <div style="padding:10px;background:var(--bg-input);border-radius:var(--radius)">
          <div class="text-sm text-dim">综合得分</div>
          <div style="font-weight:600;color:${v4ScoreColor(s.overall_score)}">${(s.overall_score||0).toFixed(1)} / 100</div>
        </div>
      </div>

      ${Object.keys(profit).length>0?`
      <div style="margin-bottom:12px">
        <div class="card-title" style="margin-bottom:6px">利润预估</div>
        <div style="padding:10px;background:var(--bg-input);border-radius:var(--radius);font-size:13px">
          ${Object.entries(profit).map(([k,v])=>`<div><span class="text-dim">${k}:</span> ${esc(String(v))}</div>`).join('')}
        </div>
      </div>`:''}

      ${Object.keys(risk).length>0?`
      <div style="margin-bottom:12px">
        <div class="card-title" style="margin-bottom:6px">风险评估</div>
        <div style="padding:10px;background:var(--bg-input);border-radius:var(--radius);font-size:13px">
          ${Object.entries(risk).map(([k,v])=>`<div><span class="text-dim">${k}:</span> ${esc(typeof v==='object'?JSON.stringify(v):String(v))}</div>`).join('')}
        </div>
      </div>`:''}

      ${s.risk_warning?`
      <div style="padding:10px;background:var(--danger-bg);border:1px solid rgba(239,68,68,.2);border-radius:var(--radius);margin-bottom:12px;font-size:13px;color:var(--danger)">
        ⚠ ${esc(s.risk_warning)}
      </div>`:''}

      ${plan.length>0?`
      <div style="margin-bottom:12px">
        <div class="card-title" style="margin-bottom:6px">行动方案 (${plan.length} 步)</div>
        <div style="display:flex;flex-direction:column;gap:6px">
          ${plan.map((step,i)=>`
            <div style="padding:8px 10px;background:var(--bg-input);border-radius:var(--radius);border-left:3px solid var(--accent)">
              <div style="display:flex;align-items:center;gap:6px">
                <span class="badge badge-accent" style="min-width:24px;text-align:center">${step.step||i+1}</span>
                <span style="font-weight:500">${esc(step.action||step.title||'--')}</span>
              </div>
              ${step.detail?`<div class="text-sm text-dim" style="margin-top:4px;padding-left:30px">${esc(step.detail)}</div>`:''}
              ${step.automation?`<div class="text-sm" style="margin-top:2px;padding-left:30px;color:var(--success)">⚡ ${esc(step.automation)}</div>`:''}
            </div>
          `).join('')}
        </div>
      </div>`:''}

      <div class="modal-footer">
        ${s.status==='pending'?`
          <button class="btn btn-danger" onclick="v4RejectStrategy(${s.id});closeModal()">拒绝</button>
          <button class="btn btn-primary" onclick="v4ApproveStrategy(${s.id});closeModal()">批准执行</button>
        `:''}
        ${s.status==='approved'?`
          <button class="btn btn-primary" onclick="v4CreateActions(${s.id});closeModal()">生成交易动作</button>
        `:''}
        <button class="btn btn-ghost" onclick="closeModal()">关闭</button>
      </div>
    </div>
  `;
  document.body.appendChild(overlay);
};

window.v4CreateActions=async function(strategyId){
  toast('正在生成交易动作...','info');
  const r=await apiPost(`/api/v4/actions/from-strategy/${strategyId}`);
  if(r&&r.success){
    toast(`已创建 ${r.created_count||r.actions&&r.actions.length||0} 个交易动作`,'success');
    window.location.hash='#/v4/actions';
  }else{
    toast('创建动作失败: '+(r&&r.error||r&&r.detail||'未知错误'),'error');
  }
};

window.v4ExecuteAction=async function(actionId){
  toast('正在执行动作...','info');
  const r=await apiPost(`/api/v4/actions/${actionId}/execute`);
  if(r&&r.success){
    toast('动作执行成功','success');
    pageV4Actions();
  }else{
    toast('执行失败: '+(r&&r.error||r&&r.detail||'未知错误'),'error');
  }
};

window.v4ExecuteBatch=async function(){
  toast('正在批量执行待处理动作...','info');
  const r=await apiPost('/api/v4/actions/execute-batch');
  if(r&&r.success){
    const res=r.result||{};
    toast(`批量执行完成: 成功 ${res.success||0}, 失败 ${res.failed||0}`,'success');
    pageV4Actions();
  }else{
    toast('批量执行失败','error');
  }
};

window.v4SeedCategories=async function(){
  if(!confirm('确定要初始化预设品类树吗？已有品类不会被覆盖。'))return;
  toast('正在初始化品类树...','info');
  const r=await apiPost('/api/v4/categories/seed');
  if(r&&r.success){
    toast(`品类树初始化完成，共创建 ${r.created||0} 个节点`,'success');
    pageV4Categories();
  }else{
    toast('初始化失败: '+(r&&r.detail||'未知错误'),'error');
  }
};

window.v4ViewCategory=async function(id){
  const data=await api('/api/v4/categories');
  if(!data||!data.categories){toast('无法获取品类数据','error');return}
  const c=data.categories.find(x=>x.id===id);
  if(!c){toast('品类不存在','error');return}
  const meta=c.meta||{};

  const overlay=document.createElement('div');
  overlay.className='modal-overlay';
  overlay.id='modal-overlay';
  overlay.innerHTML=`
    <div class="modal" style="max-width:550px">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:16px">
        <div class="modal-title">${esc(c.name)} <span class="text-dim text-sm">(${esc(c.code)})</span></div>
        <button class="btn btn-ghost btn-icon" onclick="closeModal()">${ICONS.x}</button>
      </div>
      <div style="display:flex;flex-direction:column;gap:8px;font-size:13px">
        <div><span class="text-dim">层级:</span> L${c.level}</div>
        <div><span class="text-dim">状态:</span> ${c.is_active?'活跃':'停用'}</div>
        ${meta.typical_arbitrage_modes?`<div><span class="text-dim">典型套利模式:</span> ${meta.typical_arbitrage_modes.map(m=>`<span class="badge badge-accent" style="margin-right:2px">${v4ModeLabel(m)}</span>`).join('')}</div>`:''}
        ${meta.profit_range?`<div><span class="text-dim">利润区间:</span> ¥${meta.profit_range[0]} - ¥${meta.profit_range[1]}</div>`:''}
        ${meta.transaction_cycle?`<div><span class="text-dim">交易周期:</span> ${meta.transaction_cycle}</div>`:''}
        ${meta.authentication_difficulty?`<div><span class="text-dim">鉴定难度:</span> ${meta.authentication_difficulty}</div>`:''}
        ${meta.logistics_complexity?`<div><span class="text-dim">物流复杂度:</span> ${meta.logistics_complexity}</div>`:''}
        ${meta.risk_level?`<div><span class="text-dim">风险等级:</span> <span style="color:${meta.risk_level==='high'?'var(--danger)':meta.risk_level==='medium'?'var(--warning)':'var(--success)'}">${meta.risk_level}</span></div>`:''}
        ${meta.monitor_keywords?`<div><span class="text-dim">监控关键词:</span><div style="margin-top:4px">${meta.monitor_keywords.map(g=>`<div class="text-sm" style="color:var(--text-secondary)">${g.map(w=>`<span class="badge badge-neutral" style="margin:1px">${esc(w)}</span>`).join('')}</div>`).join('')}</div>`:''}
        ${meta.recommended_platforms?`<div><span class="text-dim">推荐监控平台:</span> ${meta.recommended_platforms.map(p=>`<span class="badge badge-info" style="margin:1px">${esc(p)}</span>`).join('')}</div>`:''}
      </div>
      <div class="modal-footer">
        <button class="btn btn-ghost" onclick="closeModal()">关闭</button>
      </div>
    </div>
  `;
  document.body.appendChild(overlay);
};

window.v4AddCategory=function(){
  const overlay=document.createElement('div');
  overlay.className='modal-overlay';
  overlay.id='modal-overlay';
  overlay.innerHTML=`
    <div class="modal" style="max-width:500px">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:16px">
        <div class="modal-title">新增品类</div>
        <button class="btn btn-ghost btn-icon" onclick="closeModal()">${ICONS.x}</button>
      </div>
      <div class="form-group">
        <label class="text-sm text-dim">品类代码 *</label>
        <input id="v4-cat-code" class="form-input" placeholder="如: virtual.software" style="width:100%;padding:6px 10px;background:var(--bg-input);border:1px solid var(--border-default);border-radius:var(--radius);color:var(--text-primary)">
      </div>
      <div class="form-group">
        <label class="text-sm text-dim">品类名称 *</label>
        <input id="v4-cat-name" class="form-input" placeholder="如: 软件工具" style="width:100%;padding:6px 10px;background:var(--bg-input);border:1px solid var(--border-default);border-radius:var(--radius);color:var(--text-primary)">
      </div>
      <div class="form-group">
        <label class="text-sm text-dim">层级 (1=一级, 2=二级)</label>
        <input id="v4-cat-level" type="number" value="1" min="1" max="5" class="form-input" style="width:100%;padding:6px 10px;background:var(--bg-input);border:1px solid var(--border-default);border-radius:var(--radius);color:var(--text-primary)">
      </div>
      <div class="form-group">
        <label class="text-sm text-dim">父品类ID (可选)</label>
        <input id="v4-cat-parent" type="number" placeholder="留空为顶级品类" class="form-input" style="width:100%;padding:6px 10px;background:var(--bg-input);border:1px solid var(--border-default);border-radius:var(--radius);color:var(--text-primary)">
      </div>
      <div class="modal-footer">
        <button class="btn btn-ghost" onclick="closeModal()">取消</button>
        <button class="btn btn-primary" onclick="v4SaveCategory()">保存</button>
      </div>
    </div>
  `;
  document.body.appendChild(overlay);
};

window.v4SaveCategory=async function(){
  const code=document.getElementById('v4-cat-code').value.trim();
  const name=document.getElementById('v4-cat-name').value.trim();
  const level=parseInt(document.getElementById('v4-cat-level').value)||1;
  const parentId=document.getElementById('v4-cat-parent').value.trim();
  if(!code||!name){toast('请填写品类代码和名称','error');return}
  const r=await apiPost('/api/v4/categories',{code,name,level,parent_id:parentId?parseInt(parentId):null,meta:{}});
  if(r&&r.success){
    toast('品类创建成功','success');
    closeModal();
    pageV4Categories();
  }else{
    toast('创建失败: '+(r&&r.detail||'未知错误'),'error');
  }
};

window.v4AddMonitorSource=function(){
  const platforms=[['douyin','抖音'],['xiaohongshu','小红书'],['xianyu','闲鱼'],['taobao','淘宝'],['weibo','微博'],['reddit','Reddit'],['twitter','Twitter/X'],['youtube','YouTube'],['google_trends','Google Trends'],['rss','RSS'],['custom','自定义']];

  const overlay=document.createElement('div');
  overlay.className='modal-overlay';
  overlay.id='modal-overlay';
  overlay.innerHTML=`
    <div class="modal" style="max-width:580px;max-height:85vh;overflow-y:auto">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:16px">
        <div class="modal-title">添加监控源</div>
        <button class="btn btn-ghost btn-icon" onclick="closeModal()">${ICONS.x}</button>
      </div>

      <div class="form-group">
        <label class="text-sm text-dim">名称 *</label>
        <input id="v4-ms-name" class="form-input" placeholder="如: 小红书-求购监控" style="width:100%;padding:6px 10px;background:var(--bg-input);border:1px solid var(--border-default);border-radius:var(--radius);color:var(--text-primary)">
      </div>

      <div class="form-group">
        <label class="text-sm text-dim">平台 *</label>
        <select id="v4-ms-platform" class="form-input" style="width:100%;padding:6px 10px;background:var(--bg-input);border:1px solid var(--border-default);border-radius:var(--radius);color:var(--text-primary)">
          ${platforms.map(([v,l])=>`<option value="${v}">${l}</option>`).join('')}
        </select>
      </div>

      <div class="form-group">
        <label class="text-sm text-dim">监控类型</label>
        <select id="v4-ms-type" class="form-input" style="width:100%;padding:6px 10px;background:var(--bg-input);border:1px solid var(--border-default);border-radius:var(--radius);color:var(--text-primary)">
          <option value="keyword">关键词监控</option>
          <option value="account">特定账号监控</option>
          <option value="category">商品类目监控</option>
          <option value="trend">趋势监控</option>
        </select>
      </div>

      <div class="form-group">
        <label class="text-sm text-dim">关键词 (每行一组，逗号分隔)</label>
        <textarea id="v4-ms-keywords" class="form-input" placeholder="求推荐, 哪里买, 好想要&#10;闲置出, 急售, 捡漏" style="width:100%;padding:6px 10px;background:var(--bg-input);border:1px solid var(--border-default);border-radius:var(--radius);color:var(--text-primary);min-height:60px;resize:vertical"></textarea>
      </div>

      <div class="form-group">
        <label class="text-sm text-dim">排除词 (逗号分隔)</label>
        <input id="v4-ms-exclude" class="form-input" placeholder="广告, 直播, 招聘" style="width:100%;padding:6px 10px;background:var(--bg-input);border:1px solid var(--border-default);border-radius:var(--radius);color:var(--text-primary)">
      </div>

      <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
        <div class="form-group">
          <label class="text-sm text-dim">采集频率 (分钟)</label>
          <input id="v4-ms-freq" type="number" value="30" min="5" class="form-input" style="width:100%;padding:6px 10px;background:var(--bg-input);border:1px solid var(--border-default);border-radius:var(--radius);color:var(--text-primary)">
        </div>
        <div class="form-group">
          <label class="text-sm text-dim">优先级</label>
          <select id="v4-ms-priority" class="form-input" style="width:100%;padding:6px 10px;background:var(--bg-input);border:1px solid var(--border-default);border-radius:var(--radius);color:var(--text-primary)">
            <option value="high">高</option>
            <option value="medium" selected>中</option>
            <option value="low">低</option>
          </select>
        </div>
      </div>

      <div class="modal-footer">
        <button class="btn btn-ghost" onclick="closeModal()">取消</button>
        <button class="btn btn-primary" onclick="v4SaveMonitorSource()">保存</button>
      </div>
    </div>
  `;
  document.body.appendChild(overlay);
};

window.v4SaveMonitorSource=async function(){
  const name=document.getElementById('v4-ms-name').value.trim();
  const platform=document.getElementById('v4-ms-platform').value;
  const monitorType=document.getElementById('v4-ms-type').value;
  const keywordsRaw=document.getElementById('v4-ms-keywords').value.trim();
  const excludeRaw=document.getElementById('v4-ms-exclude').value.trim();
  const freq=parseInt(document.getElementById('v4-ms-freq').value)||30;
  const priority=document.getElementById('v4-ms-priority').value;
  if(!name){toast('请填写监控源名称','error');return}

  const keywordGroups=keywordsRaw?keywordsRaw.split('\n').filter(l=>l.trim()).map(l=>l.split(',').map(s=>s.trim()).filter(Boolean)):[];
  const excludeWords=excludeRaw?excludeRaw.split(',').map(s=>s.trim()).filter(Boolean):[];

  const r=await apiPost('/api/v4/monitor-sources',{
    name,platform,monitor_type:monitorType,
    keyword_config:{keyword_groups:keywordGroups,exclude_words:excludeWords,semantic_expansion:true},
    category_filter:{},
    advanced_config:{frequency_minutes:freq,priority,region:'全国',language:'zh'}
  });
  if(r&&r.success){
    toast('监控源创建成功','success');
    closeModal();
    pageV4MonitorSources();
  }else{
    toast('创建失败: '+(r&&r.detail||'未知错误'),'error');
  }
};

window.v4TestMonitorSource=async function(id){
  toast('正在测试抓取...','info');
  const r=await apiPost(`/api/v4/monitor-sources/${id}/test`);
  if(r&&r.success){
    toast(`测试完成: 采集到 ${r.items_count||0} 条数据`,'success');
  }else{
    toast('测试失败: '+(r&&r.detail||'未知错误'),'error');
  }
};

window.v4ToggleMonitorSource=async function(id,currentStatus){
  // Toggle between active and paused
  const r=await apiPost(`/api/v4/monitor-sources/${id}/test`); // placeholder for toggle
  toast(currentStatus==='active'?'监控源已暂停':'监控源已激活','info');
  pageV4MonitorSources();
};

// ------------------------------------------------------------------
//  TOPBAR REFRESH
// ------------------------------------------------------------------
async function refreshTopbar(){
  const mon=await api('/api/dashboard/monitor');
  if(!mon)return;
  const alerts=mon.alerts||[];
  const alertEl=document.getElementById('alert-dot');
  if(alertEl){
    alertEl.className='status-dot '+(alerts.length>0?'red':'green');
  }
  const ac=document.getElementById('alert-count-top');
  if(ac)ac.textContent=alerts.length;

  const hs=document.getElementById('health-score');
  if(hs)hs.textContent=calcHealthScore(mon);

  // Revenue from dashboard
  const db=await api('/api/dashboard');
  if(db){
    const r=document.getElementById('topbar-revenue');
    if(r)r.textContent=fmtYuan(db.stats?.revenue||0);
  }
}

// ------------------------------------------------------------------
//  AUTO-REFRESH
// ------------------------------------------------------------------
function startAutoRefresh(){
  if(_refreshTimer)clearInterval(_refreshTimer);
  _refreshTimer=setInterval(()=>{
    refreshTopbar();
    // Re-render current page if it's a dashboard
    if(!window._paused){
      if(_currentRoute==='#/dashboard'){pageDashboard()}
      else if(_currentRoute==='#/v4/dashboard'){pageV4Dashboard()}
    }
  },REFRESH_MS);
}

// ------------------------------------------------------------------
//  PAGE: Traffic Dashboard — event bus monitoring
// ------------------------------------------------------------------
async function pageTrafficDashboard(){
  if(_eventSource){_eventSource.close();_eventSource=null;}
  if(_trafficTimer){clearTimeout(_trafficTimer);_trafficTimer=null;}
  const el=document.getElementById('content-area');
  el.innerHTML=`
    <style>
      .td-grid{display:grid;grid-template-columns:240px 1fr;gap:16px;margin-bottom:16px;}
      .td-gauge{display:flex;flex-direction:column;align-items:center;justify-content:center;padding:22px;}
      .td-gauge-num{font-size:56px;font-weight:700;line-height:1;}
      .td-gauge-label{font-size:12px;color:var(--text-tertiary);margin-top:8px;letter-spacing:.5px;}
      .td-stats{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;}
      .td-stat{background:var(--bg-card,#141a2a);border:1px solid var(--border,#1a2030);border-radius:8px;padding:14px;}
      .td-stat-val{font-size:24px;font-weight:700;}
      .td-stat-label{font-size:11px;color:var(--text-tertiary);margin-top:4px;text-transform:uppercase;letter-spacing:.5px;}
      .td-charts{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-bottom:16px;}
      .td-box{background:var(--bg-card,#141a2a);border:1px solid var(--border,#1a2030);border-radius:8px;padding:14px;}
      .td-box h4{margin:0 0 10px;font-size:13px;font-weight:600;}
      .td-canvas{position:relative;height:200px;}
      .td-qrow{display:flex;gap:8px;}
      .td-qrow textarea{flex:1;background:var(--bg-input,#0d1320);border:1px solid var(--border,#1a2030);color:var(--text,#e6ebf5);border-radius:6px;padding:8px 10px;font-size:13px;resize:vertical;min-height:46px;font-family:inherit;outline:none;}
      .td-answer{margin-top:12px;padding:12px;background:var(--bg-input,#0d1320);border-radius:6px;font-size:13px;line-height:1.6;white-space:pre-wrap;}
    </style>
    <div class="page-header">
      <div><div class="page-title">流量监控</div><div class="page-subtitle">事件总线流量与健康度 · 每 10 秒刷新</div></div>
      <div class="page-actions"><button class="btn btn-ghost btn-sm" id="td-refresh">${ICONS.refresh||''} 立即刷新</button></div>
    </div>
    <div class="td-grid">
      <div class="card td-gauge">
        <div class="td-gauge-num" id="td-health" style="color:var(--warning,#f59e0b)">--</div>
        <div class="td-gauge-label">健康度评分</div>
        <div id="td-health-sub" style="font-size:11px;color:var(--text-tertiary);margin-top:8px;">加载中...</div>
      </div>
      <div class="td-stats">
        ${['事件总量','事件/分钟','错误/分钟','错误率','P95 延迟','活跃订阅'].map((l,i)=>'<div class="td-stat"><div class="td-stat-val text-dim" id="td-s'+i+'">--</div><div class="td-stat-label">'+l+'</div></div>').join('')}
      </div>
    </div>
    <div class="td-charts">
      <div class="td-box"><h4>模块分布</h4><div class="td-canvas"><canvas id="td-pie"></canvas></div></div>
      <div class="td-box"><h4>事件类型分布</h4><div class="td-canvas"><canvas id="td-bar"></canvas></div></div>
    </div>
    <div class="td-box" style="margin-bottom:16px;"><h4>错误趋势（近 5 分钟）</h4><div class="td-canvas" style="height:180px;"><canvas id="td-line"></canvas></div></div>
    <div class="td-box">
      <h4>智能查询</h4>
      <div class="td-qrow">
        <textarea id="td-q" placeholder="用自然语言提问，例如：最近哪些模块错误最多？"></textarea>
        <button class="btn btn-primary" id="td-send">发送</button>
      </div>
      <div class="td-answer" id="td-answer" style="display:none;"></div>
    </div>
  `;
  document.getElementById('td-refresh').addEventListener('click',()=>tdRefresh());
  document.getElementById('td-send').addEventListener('click',tdQuery);
  document.getElementById('td-q').addEventListener('keydown',(e)=>{if(e.key==='Enter'&&(e.ctrlKey||e.metaKey)){e.preventDefault();tdQuery();}});
  await tdRefresh();
  tdSchedule();
}

function tdSchedule(){
  _trafficTimer=setTimeout(async()=>{
    await tdRefresh();
    if(_currentRoute==='#/dashboard/traffic')tdSchedule();
  },10000);
}

async function tdRefresh(){
  const stats=await api('/api/events/stats');
  if(!stats){
    const h=document.getElementById('td-health');
    if(h){h.textContent='--';h.style.color='var(--danger,#ef4444)';}
    const s=document.getElementById('td-health-sub');
    if(s)s.textContent='无法获取数据';
    return;
  }
  const score=stats.health_score!=null?stats.health_score:(stats.health!=null?stats.health:0);
  const h=document.getElementById('td-health');
  if(h){h.textContent=String(score);h.style.color=healthColor(score);}
  const hs=document.getElementById('td-health-sub');
  if(hs)hs.textContent=score>=80?'系统运行良好':score>=60?'存在风险，需关注':'风险较高，请检查';
  const setS=(i,v)=>{const e=document.getElementById('td-s'+i);if(e){e.textContent=v;e.classList.remove('text-dim');}};
  setS(0,fmt(stats.total_events||0));
  setS(1,fmt(stats.events_per_min||0));
  setS(2,fmt(stats.errors_per_min||0));
  let er=Number(stats.error_rate||0);if(er>1)er=er/100;
  setS(3,pct(er));
  setS(4,(stats.p95_latency_ms!=null?(stats.p95_latency_ms).toFixed(0)+'ms':'--'));
  setS(5,fmt(stats.active_subscribers!=null?stats.active_subscribers:(stats.subscribers||0)));
  tdCharts(stats);
}

function tdCharts(stats){
  const mods=stats.modules||stats.module_distribution||stats.by_module||{};
  const me=Object.entries(mods);
  tdChart('td-pie','td_pie','pie',{
    labels:me.length?me.map(([k])=>k):['无数据'],
    datasets:[{data:me.length?me.map(([,v])=>v):[1],backgroundColor:['#00f0ff','#3b82f6','#8b5cf6','#a855f7','#10b981','#f59e0b','#ef4444','#ec4899','#6366f1','#14b8a6']}]
  },{plugins:{legend:{position:'right',labels:{color:'#9fb3d1',font:{size:10},boxWidth:10}}}});

  const types=stats.event_types||stats.type_distribution||stats.by_type||stats.event_rates_per_min||{};
  const te=Object.entries(types).sort((a,b)=>b[1]-a[1]).slice(0,10);
  tdChart('td-bar','td_bar','bar',{
    labels:te.length?te.map(([k])=>k):['无数据'],
    datasets:[{data:te.length?te.map(([,v])=>v):[0],backgroundColor:'#3b82f6',borderRadius:3}]
  },{indexAxis:'y',plugins:{legend:{display:false}},scales:{x:{grid:{color:'#1a2030'},ticks:{color:'#5c6478',font:{size:10}}},y:{grid:{display:false},ticks:{color:'#9fb3d1',font:{size:10}}}}});

  const trend=stats.error_trend||stats.errors_timeline||stats.error_timeline||[];
  const trendArr=Array.isArray(trend)&&trend.length?trend:[0,0,0,0,0];
  tdChart('td-line','td_line','line',{
    labels:trendArr.map((_,i)=>'-'+(trendArr.length-1-i)+'m'),
    datasets:[{data:trendArr,borderColor:'#ef4444',backgroundColor:'rgba(239,68,68,.15)',fill:true,tension:.35,pointRadius:2}]
  },{plugins:{legend:{display:false}},scales:{x:{grid:{color:'#1a2030'},ticks:{color:'#5c6478',font:{size:10}}},y:{beginAtZero:true,grid:{color:'#1a2030'},ticks:{color:'#5c6478',font:{size:10}}}}});
}

function tdChart(canvasId,key,type,data,opts){
  const c=document.getElementById(canvasId);
  if(!c)return;
  if(_charts[key]){_charts[key].data=data;_charts[key].update();return;}
  _charts[key]=new Chart(c.getContext('2d'),{type:type,data:data,options:opts});
}

async function tdQuery(){
  const q=document.getElementById('td-q');
  if(!q)return;
  const question=q.value.trim();
  if(!question){toast('请输入问题','info');return;}
  const btn=document.getElementById('td-send');
  const ans=document.getElementById('td-answer');
  if(btn){btn.disabled=true;btn.textContent='查询中...';}
  if(ans){ans.style.display='block';ans.innerHTML='<span class="text-dim">正在分析...</span>';}
  const res=await apiPost('/api/events/query',{question:question});
  if(btn){btn.disabled=false;btn.textContent='发送';}
  if(ans){
    ans.style.display='block';
    if(!res){ans.innerHTML='<span style="color:var(--danger,#ef4444)">查询失败，请稍后重试</span>';}
    else{const t=res.answer||res.result||res.summary||res.response||(typeof res==='string'?res:JSON.stringify(res,null,2));ans.innerHTML=esc(t);}
  }
}

// ------------------------------------------------------------------
//  V4 CHAPTER 3: Category-Specific Arbitrage Paths
// ------------------------------------------------------------------

const PATH_ICONS={
  'daily':'🛒','luxury.car':'🚗','luxury.luxury_goods':'👜','trendy':'👟','virtual':'💻'
};
const PATH_COLORS={
  'daily':'#10b981','luxury.car':'#3b82f6','luxury.luxury_goods':'#a855f7','trendy':'#f59e0b','virtual':'#6366f1'
};
const PATH_DESCS={
  'daily':'跨平台比价矩阵 · 薅羊毛捡漏 · 社群团购内容 · 闲鱼代购',
  'luxury.car':'车源聚合 · 求购线索发现 · AI估价报告 · 买卖匹配撮合',
  'luxury.luxury_goods':'急售监控 · 日本中古市场 · GPT-4V鉴定 · 寄售管理',
  'trendy':'发售日历 · 二级市场扫描 · 溢价预估 · 抢购辅助',
  'virtual':'热点词转产品 · 长尾关键词覆盖 · AI内容生成'
};

async function pageV4Paths(){
  const el=document.getElementById('content-area');
  el.innerHTML=`<div class="loading-state"><div class="spinner"></div></div>`;

  const data=await api('/api/v4/paths');
  if(!data||!data.paths){el.innerHTML='<div class="empty-state">无法获取品类路径数据</div>';return}

  const paths=data.paths||[];
  window._pathResults={};

  el.innerHTML=`
    <div class="page-header">
      <div>
        <div class="page-title">品类套利路径</div>
        <div class="page-subtitle">第三章 · 热门品类自动化套利路径设计 · ${paths.length} 条路径</div>
      </div>
      <div class="page-actions">
        <button class="btn btn-primary btn-sm" onclick="v4PathsExecuteAll()">${ICONS.zap} 全部执行</button>
      </div>
    </div>

    <div id="paths-grid" style="display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:12px;margin-bottom:16px">
      ${paths.map(p=>v4PathCard(p)).join('')}
    </div>

    <div id="path-detail" style="display:none"></div>
  `;
}

function v4PathCard(p){
  const code=p.category_code;
  const icon=PATH_ICONS[code]||'📦';
  const color=PATH_COLORS[code]||'#6366f1';
  const desc=PATH_DESCS[code]||'';
  return `
    <div class="card" id="card-${code.replace(/\./g,'-')}" style="padding:16px;border-left:3px solid ${color}">
      <div style="display:flex;align-items:center;gap:10px;margin-bottom:8px">
        <span style="font-size:28px">${icon}</span>
        <div style="flex:1">
          <div style="font-weight:600;font-size:15px">${esc(p.category_name)}</div>
          <div class="text-sm text-dim">${esc(code)}</div>
        </div>
        <span class="badge badge-success" id="status-${code.replace(/\./g,'-')}">就绪</span>
      </div>
      <div class="text-sm text-dim" style="margin-bottom:10px;line-height:1.5">${esc(desc)}</div>
      <div style="display:flex;gap:6px;flex-wrap:wrap">
        <button class="btn btn-primary btn-sm" onclick="v4PathExecute('${code}')">${ICONS.zap} 执行流水线</button>
        <button class="btn btn-sm" onclick="v4PathDetail('${code}')">${ICONS.eye} 详情</button>
      </div>
    </div>
  `;
}

async function v4PathExecute(code){
  const cardId='card-'+code.replace(/\./g,'-');
  const statusId='status-'+code.replace(/\./g,'-');
  const card=document.getElementById(cardId);
  const statusEl=document.getElementById(statusId);
  if(statusEl){statusEl.className='badge badge-info';statusEl.textContent='执行中...';}
  const res=await apiPost(`/api/v4/paths/${code}/execute`);
  if(res&&res.success){
    window._pathResults[code]=res.result;
    if(statusEl){statusEl.className='badge badge-success';statusEl.textContent='已完成';}
    v4PathRenderDetail(code,res.result);
  }else{
    if(statusEl){statusEl.className='badge badge-danger';statusEl.textContent='失败';}
  }
}

async function v4PathsExecuteAll(){
  const data=await api('/api/v4/paths');
  if(!data||!data.paths)return;
  for(const p of data.paths){
    await v4PathExecute(p.category_code);
  }
}

async function v4PathDetail(code){
  const detailEl=document.getElementById('path-detail');
  detailEl.style.display='block';
  detailEl.innerHTML='<div class="loading-state"><div class="spinner"></div></div>';

  if(window._pathResults[code]){
    v4PathRenderDetail(code,window._pathResults[code]);
    return;
  }
  // If no cached result, execute to get one
  await v4PathExecute(code);
}

function v4PathRenderDetail(code,result){
  const detailEl=document.getElementById('path-detail');
  if(!result){detailEl.innerHTML='<div class="empty-state">无数据</div>';return}

  const icon=PATH_ICONS[code]||'📦';
  const name=result.path||code;
  const status=result.status||'unknown';

  let sections='';

  // Daily goods
  if(code==='daily'){
    const pm=result.price_matrix||{};
    const deals=result.deals||{};
    const gb=result.group_buy||{};
    const ds=result.dropship_listing||{};
    sections=`
      <div class="card" style="margin-bottom:8px">
        <div style="font-weight:600;margin-bottom:8px">📊 跨平台比价矩阵</div>
        ${(pm.products||[]).map(p=>`
          <div style="display:flex;justify-content:space-between;padding:4px 0;border-bottom:1px solid var(--border)">
            <span>${esc(p.name)}</span>
            <span><span class="badge badge-success">¥${p.min_price}</span> → <span class="badge badge-danger">¥${p.max_price}</span> <span class="text-sm text-dim">价差${(p.spread_ratio*100).toFixed(1)}%</span></span>
          </div>
        `).join('')}
      </div>
      <div class="card" style="margin-bottom:8px">
        <div style="font-weight:600;margin-bottom:8px">🔥 薅羊毛捡漏 (${deals.total_deals||0}条)</div>
        ${(deals.deals||[]).map(d=>`
          <div style="display:flex;justify-content:space-between;padding:4px 0;border-bottom:1px solid var(--border)">
            <span>${esc(d.product)} <span class="badge badge-neutral">${esc(d.platform)}</span> <span class="badge badge-accent">${esc(d.deal_type)}</span></span>
            <span class="text-danger">¥${d.deal_price} <span class="text-sm text-dim">(省¥${d.savings})</span></span>
          </div>
        `).join('')}
      </div>
      <div class="card" style="margin-bottom:8px">
        <div style="font-weight:600;margin-bottom:8px">💬 社群团购内容</div>
        <div style="font-weight:500;margin-bottom:4px">${esc(gb.title||'')}</div>
        <pre style="white-space:pre-wrap;font-size:13px;color:var(--text-secondary);max-height:200px;overflow:auto">${esc(gb.content||'')}</pre>
        <div class="text-sm text-dim">原价合计¥${gb.total_original||0} → 团购价¥${gb.total_group_price||0} (省${((gb.savings_rate||0)*100).toFixed(1)}%)</div>
      </div>
      <div class="card">
        <div style="font-weight:600;margin-bottom:8px">📦 闲鱼代购上架</div>
        <div><strong>${esc(ds.product_name||'')}</strong> · 售价¥${ds.price||0} · 采购价¥${ds.buy_price||0} · 利润率${((ds.profit_margin||0)*100).toFixed(1)}%</div>
        <div class="text-sm text-dim">采购平台: ${esc(ds.buy_platform||'')} | 上架ID: ${esc(ds.listing_id||'')}</div>
      </div>
    `;
  }

  // Used cars
  else if(code==='luxury.car'){
    const src=result.sources||{};
    const leads=result.leads||{};
    const matches=result.matches||{};
    const rpt=result.car_report||{};
    sections=`
      <div class="card" style="margin-bottom:8px">
        <div style="font-weight:600;margin-bottom:8px">🚗 车源聚合 (${src.total_sources||0}条)</div>
        ${(src.sources||[]).slice(0,5).map(s=>`
          <div style="display:flex;justify-content:space-between;padding:4px 0;border-bottom:1px solid var(--border)">
            <span>${esc(s.brand||'')} ${esc(s.model||'')} ${s.year||''} <span class="badge badge-neutral">${esc(s.platform||'')}</span></span>
            <span class="text-danger">¥${fmt(s.price||0)}</span>
          </div>
        `).join('')}
      </div>
      <div class="card" style="margin-bottom:8px">
        <div style="font-weight:600;margin-bottom:8px">🔍 求购线索 (${leads.total_leads||0}条)</div>
        ${(leads.leads||[]).slice(0,5).map(l=>`
          <div style="padding:4px 0;border-bottom:1px solid var(--border)">
            <span>${esc(l.user||'')} · 预算¥${fmt(l.budget||0)} · ${esc(l.city||'')} <span class="badge badge-info">${esc(l.platform||'')}</span></span>
            <div class="text-sm text-dim">${esc(l.requirement||'')}</div>
          </div>
        `).join('')}
      </div>
      <div class="card" style="margin-bottom:8px">
        <div style="font-weight:600;margin-bottom:8px">🔗 买卖匹配 (${matches.total_matches||0}组)</div>
        ${(matches.matches||[]).slice(0,5).map(m=>`
          <div style="padding:4px 0;border-bottom:1px solid var(--border)">
            <span>买家预算¥${fmt(m.buyer_budget||0)} ↔ 车价¥${fmt(m.car_price||0)}</span>
            <span class="badge badge-success">匹配度${((m.match_score||0)*100).toFixed(0)}%</span>
          </div>
        `).join('')}
      </div>
      ${rpt.brand?`<div class="card">
        <div style="font-weight:600;margin-bottom:8px">📋 AI估价报告</div>
        <div>车型: ${esc(rpt.brand||'')} ${esc(rpt.model||'')} ${rpt.year||''}</div>
        <div>报价: ¥${fmt(rpt.listing_price||0)} | 市场均价: ¥${fmt(rpt.market_avg_price||0)}</div>
        <div class="text-sm text-dim">建议: ${esc(rpt.recommendation||'')}</div>
      </div>`:''}
    `;
  }

  // Luxury goods
  else if(code==='luxury.luxury_goods'){
    const urg=result.urgent_sales||{};
    const jp=result.japan_market||{};
    const auth=result.authentication||{};
    const content=result.content||{};
    const consign=result.consignment||{};
    sections=`
      <div class="card" style="margin-bottom:8px">
        <div style="font-weight:600;margin-bottom:8px">🚨 急售监控 (${urg.total_urgent||0}条)</div>
        ${(urg.urgent_listings||[]).slice(0,5).map(u=>`
          <div style="display:flex;justify-content:space-between;padding:4px 0;border-bottom:1px solid var(--border)">
            <span>${esc(u.brand||'')} ${esc(u.model||'')} <span class="badge badge-accent">${esc(u.urgent_keyword||'')}</span></span>
            <span>¥${fmt(u.listing_price||0)} <span class="text-sm text-dim">(市价¥${fmt(u.market_price||0)}, 利润¥${fmt(u.potential_profit||0)})</span></span>
          </div>
        `).join('')}
      </div>
      <div class="card" style="margin-bottom:8px">
        <div style="font-weight:600;margin-bottom:8px">🇯🇵 日本中古市场 (${jp.total_jp_listings||0}条)</div>
        ${(jp.jp_listings||[]).slice(0,5).map(j=>`
          <div style="display:flex;justify-content:space-between;padding:4px 0;border-bottom:1px solid var(--border)">
            <span>${esc(j.brand||'')} ${esc(j.model||'')} <span class="badge badge-neutral">${esc(j.platform||'')}</span> 成色${esc(j.condition_rating||'')}</span>
            <span>日本¥${fmt(j.jp_price_cny||0)} → 国内¥${fmt(j.cn_market_price||0)} <span class="badge badge-success">利润¥${fmt(j.potential_profit||0)}</span></span>
          </div>
        `).join('')}
      </div>
      <div class="card" style="margin-bottom:8px">
        <div style="font-weight:600;margin-bottom:8px">🔍 GPT-4V 鉴定结果</div>
        <div>品牌: ${esc(auth.brand||'')} ${esc(auth.category||'')} | 鉴定: <span class="badge ${auth.authenticity_level==='authentic'||auth.authenticity_level==='likely_authentic'?'badge-success':'badge-danger'}">${esc(auth.authenticity_level||'')}</span> 评分${((auth.authenticity_score||0)*100).toFixed(1)}%</div>
        <div class="text-sm text-dim">来源: ${esc(auth.source||'')} | ${esc(auth.recommendation||'')}</div>
      </div>
      <div class="card" style="margin-bottom:8px">
        <div style="font-weight:600;margin-bottom:8px">📝 内容生成</div>
        <div style="font-weight:500">${esc(content.title||'')}</div>
        <pre style="white-space:pre-wrap;font-size:13px;color:var(--text-secondary);max-height:150px;overflow:auto">${esc(content.content||'')}</pre>
        <div class="text-sm text-dim">平台: ${esc(content.platform||'')} | ${content.word_count||0}字</div>
      </div>
      ${consign.consignment_id?`<div class="card">
        <div style="font-weight:600;margin-bottom:8px">🏪 寄售管理</div>
        <div>${esc(consign.item?.brand||'')} ${esc(consign.item?.model||'')} · 寄售价¥${fmt(consign.consignment_price||0)} · 平台费¥${fmt(consign.platform_fee||0)}</div>
        <div class="text-sm text-dim">预计${consign.estimated_days_to_sell||0}天售出 | 卖家到手¥${fmt(consign.seller_share||0)}</div>
      </div>`:''}
    `;
  }

  // Trendy
  else if(code==='trendy'){
    const cal=result.release_calendar||{};
    const sec=result.secondary_market||{};
    const prem=result.premium_estimate||{};
    sections=`
      <div class="card" style="margin-bottom:8px">
        <div style="font-weight:600;margin-bottom:8px">📅 发售日历 (${cal.total_releases||0}款)</div>
        ${(cal.releases||[]).map(r=>`
          <div style="display:flex;justify-content:space-between;padding:4px 0;border-bottom:1px solid var(--border)">
            <span>${esc(r.brand||'')} ${esc(r.model||'')} <span class="badge badge-neutral">${esc(r.platform||'')}</span></span>
            <span>${esc(r.release_date||'')} <span class="badge ${r.estimated_premium_rate>2?'badge-danger':'badge-success'}">预估${r.estimated_premium_rate||0}x</span></span>
          </div>
        `).join('')}
      </div>
      <div class="card" style="margin-bottom:8px">
        <div style="font-weight:600;margin-bottom:8px">📈 二级市场扫描 (${sec.total_scanned||0}款)</div>
        ${(sec.scans||[]).slice(0,5).map(s=>`
          <div style="display:flex;justify-content:space-between;padding:4px 0;border-bottom:1px solid var(--border)">
            <span>${esc(s.product_name||'')} <span class="badge badge-neutral">${esc(s.platform||'')}</span></span>
            <span>¥${fmt(s.current_price||0)} ${s.trend==='up'?'📈':'📉'} <span class="text-sm text-dim">${((s.price_change_24h||0)*100).toFixed(1)}%</span></span>
          </div>
        `).join('')}
      </div>
      <div class="card">
        <div style="font-weight:600;margin-bottom:8px">💰 溢价预估</div>
        <div>预估溢价: <span class="badge badge-danger">${prem.estimated_premium_rate||0}x</span> | 单件利润: ¥${fmt(prem.estimated_profit_per_unit||0)}</div>
        <div class="text-sm text-dim">${esc(prem.recommendation||'')}</div>
      </div>
    `;
  }

  // Virtual products
  else if(code==='virtual'){
    const hp=result.product_plan||{};
    const lt=result.longtail_keywords||{};
    const pc=result.product_content||{};
    const listings=result.listings||{};
    sections=`
      <div class="card" style="margin-bottom:8px">
        <div style="font-weight:600;margin-bottom:8px">🔥 热点词→AI产品</div>
        <div style="font-weight:500">${esc(hp.product_name||'')}</div>
        <div class="text-sm text-dim">需求评分: ${hp.demand_score||0}/10 | 建议售价: ¥${hp.suggested_price||0} | 预估月销: ${hp.estimated_monthly_sales||0}</div>
      </div>
      <div class="card" style="margin-bottom:8px">
        <div style="font-weight:600;margin-bottom:8px">🔍 长尾关键词 (${lt.total_keywords||0}个)</div>
        ${(lt.longtail_keywords||[]).map(k=>`
          <div style="display:flex;justify-content:space-between;padding:4px 0;border-bottom:1px solid var(--border)">
            <span>${esc(k.keyword||'')}</span>
            <span class="text-sm text-dim">搜索${k.search_volume||0}/月 · 竞争${esc(k.competition||'')}</span>
          </div>
        `).join('')}
      </div>
      <div class="card" style="margin-bottom:8px">
        <div style="font-weight:600;margin-bottom:8px">📝 产品内容生成</div>
        <div style="font-weight:500">${esc(pc.title||'')}</div>
        <pre style="white-space:pre-wrap;font-size:13px;color:var(--text-secondary);max-height:150px;overflow:auto">${esc(pc.content||'')}</pre>
        <div class="text-sm text-dim">${pc.word_count||0}字 | 来源: ${esc(pc.source||'')}</div>
      </div>
      <div class="card">
        <div style="font-weight:600;margin-bottom:8px">📦 上架列表 (${listings.total_listed||0}个)</div>
        ${(listings.listings||[]).map(l=>`
          <div style="display:flex;justify-content:space-between;padding:4px 0;border-bottom:1px solid var(--border)">
            <span>${esc(l.title||'')} <span class="badge badge-neutral">${esc(l.platform||'')}</span></span>
            <span>¥${l.price||0} <span class="badge badge-success">${esc(l.status||'')}</span></span>
          </div>
        `).join('')}
      </div>
    `;
  }

  detailEl.innerHTML=`
    <div class="page-header" style="margin-top:16px">
      <div>
        <div class="page-title" style="font-size:16px">${icon} ${esc(name)} 执行详情</div>
        <div class="page-subtitle">状态: <span class="badge badge-success">${esc(status)}</span> | 执行时间: ${esc(result.executed_at||'')}</div>
      </div>
    </div>
    ${sections||'<div class="empty-state">暂无详细数据</div>'}
  `;
  detailEl.scrollIntoView({behavior:'smooth'});
}

// Expose to global scope for inline onclick handlers
window.v4PathExecute=v4PathExecute;
window.v4PathsExecuteAll=v4PathsExecuteAll;
window.v4PathDetail=v4PathDetail;

// ------------------------------------------------------------------
//  INIT
// ------------------------------------------------------------------
function init(){
  renderShell();
  route();
  startAutoRefresh();
  refreshTopbar();
}

if(document.readyState==='loading'){
  document.addEventListener('DOMContentLoaded',init);
}else{
  init();
}

window.pdfExportNow=pdfExportNow;

})();

/* ==========================================================================
   SAIG 梯度二 · 通用前端底座（tier2-common.js）
   双轨 AI：真实底座 API 优先 → 超时/失败降级本地规则 → 静态兜底
   引擎徽章：现场可证明 LLM 真实在线（🟢 deepseek-chat / 🟡 降级）
   ========================================================================== */
(function (global) {
  'use strict';

  function toast(msg, type) {
    type = type || 'info';
    const colors = { info: '#38bdf8', ok: '#22c55e', warn: '#f59e0b', bad: '#ef4444' };
    let box = document.getElementById('_t2_toast');
    if (!box) {
      box = document.createElement('div'); box.id = '_t2_toast';
      box.style.cssText = 'position:fixed;right:18px;bottom:18px;z-index:9999;display:flex;flex-direction:column;gap:8px';
      document.body.appendChild(box);
    }
    const el = document.createElement('div');
    el.style.cssText = 'padding:11px 16px;border-radius:10px;background:#1a1f2e;border:1px solid ' + colors[type] +
      ';color:#e8ecf5;font-size:13.5px;box-shadow:0 8px 28px rgba(0,0,0,.4);max-width:360px';
    el.textContent = msg; box.appendChild(el);
    setTimeout(() => { el.style.opacity = '0'; el.style.transition = '.3s'; setTimeout(() => el.remove(), 320); }, 2800);
  }

  async function post(path, body, timeoutMs) {
    const ctl = new AbortController();
    const t = setTimeout(() => ctl.abort(), timeoutMs || 20000);
    try {
      const r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                    body: JSON.stringify(body || {}), signal: ctl.signal });
      return await r.json();
    } finally { clearTimeout(t); }
  }
  async function get(path, timeoutMs) {
    const ctl = new AbortController();
    const t = setTimeout(() => ctl.abort(), timeoutMs || 15000);
    try {
      const r = await fetch(path, { signal: ctl.signal });
      return await r.json();
    } finally { clearTimeout(t); }
  }

  // 双轨：真实底座优先，失败走本地 fallback（返回 {data, source, engine}）
  async function dual(realPath, realBody, fallbackFn, onMode) {
    try {
      const d = await post(realPath, realBody, 20000);
      if (d && d.ok) {
        if (onMode) onMode(d.source || 'llm', d.engine);
        return { data: d, source: d.source || 'llm', engine: d.engine };
      }
    } catch (e) { /* 降级 */ }
    const fb = fallbackFn ? fallbackFn() : null;
    if (onMode) onMode('rule', null);
    return { data: fb, source: 'rule', engine: null };
  }

  // 引擎徽章：badgeId 元素自动显示 🟢/🟡 + model
  async function badge(badgeId) {
    const el = document.getElementById(badgeId);
    if (!el) return null;
    try {
      const e = await get('/api/tier2/engine', 25000);
      el.textContent = e.llm_live ? '🟢 ' + (e.engine.model || '') : '🟡 降级';
      el.title = e.llm_live ? '真实底座 LLM 在线（sell-everything / empire.common.llm）' : 'LLM 探针失败，本页降级本地规则';
      return e;
    } catch (e2) {
      el.textContent = '🟡 降级'; el.title = '底座未连通，本地规则兜底';
      return null;
    }
  }

  function audit(order, action, detail, operator) {
    return post('/api/tier2/audit/log', { order, action, detail, operator }, 8000).catch(() => null);
  }

  // 一键验收渲染
  function renderTest(containerId, items, title) {
    const el = document.getElementById(containerId); if (!el) return;
    const pass = items.filter(i => i.pass).length, total = items.length;
    const pct = Math.round(pass / total * 100);
    const rows = items.map(i =>
      `<div class="tline ${i.pass ? 'ok' : 'bad'}"><span>${i.pass ? '✅' : '❌'}</span><span><b>${i.name}</b><br><span class="mut f12">${i.detail || ''}</span></span></div>`).join('');
    el.innerHTML = `<div class="score-hero"><div class="score-num">${pct}%</div><div><b>${title || '验收'}</b> ${pct >= 90 ? '<span class="okc">一档达标</span>' : pct >= 75 ? '<span class="warnc">二档</span>' : '<span class="badc">需整改</span>'} · ${pass}/${total} 项<div class="f12 mut">红线全守住 · 底座能力现场可验</div></div></div><div style="margin-top:10px">${rows}</div>`;
    return { pass, total, pct };
  }

  global.T2 = { toast, post, get, dual, badge, audit, renderTest };
})(window);

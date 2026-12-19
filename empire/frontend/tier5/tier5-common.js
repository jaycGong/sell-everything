/* T04 文化创意席通用底座：真实 API 优先 → 本地兜底；所有调用带引擎徽章与审计。 */
(function (global) {
  'use strict';

  function toast(msg, type) {
    const colors = { info: '#38bdf8', ok: '#22c55e', warn: '#f59e0b', bad: '#ef4444' };
    let box = document.getElementById('_t5_toast');
    if (!box) {
      box = document.createElement('div'); box.id = '_t5_toast';
      box.style.cssText = 'position:fixed;right:18px;bottom:18px;z-index:9999;display:flex;flex-direction:column;gap:8px';
      document.body.appendChild(box);
    }
    const el = document.createElement('div');
    el.style.cssText = 'padding:11px 16px;border-radius:10px;background:#18252f;border:1px solid ' +
      (colors[type] || colors.info) + ';color:#e8ecf5;font-size:13px;box-shadow:0 8px 28px rgba(0,0,0,.4);max-width:380px';
    el.textContent = msg; box.appendChild(el);
    setTimeout(() => { el.style.opacity = '0'; el.style.transition = '.3s'; setTimeout(() => el.remove(), 320); }, 3200);
  }

  async function post(path, body, timeoutMs) {
    const ctl = new AbortController();
    const t = setTimeout(() => ctl.abort(), timeoutMs || 30000);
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

  async function postBlob(path, body, filename, timeoutMs) {
    const ctl = new AbortController();
    const t = setTimeout(() => ctl.abort(), timeoutMs || 40000);
    try {
      const r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body || {}), signal: ctl.signal });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      const blob = await r.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a'); a.href = url; a.download = filename; a.click();
      setTimeout(() => URL.revokeObjectURL(url), 4000);
      return blob.size;
    } finally { clearTimeout(t); }
  }

  async function badge(id) {
    const el = document.getElementById(id);
    if (!el) return;
    try {
      const e = await get('/api/tier5/engine', 20000);
      el.textContent = '🟢 ' + (e.model || e.engine.model || '');
      el.title = '真实底座 LLM 在线 · sell-everything / empire.common.llm';
    } catch (_) { el.textContent = '🟡 降级'; }
  }

  function renderTest(containerId, items, title) {
    const el = document.getElementById(containerId); if (!el) return;
    const pass = items.filter(i => i.pass).length, total = items.length;
    const pct = Math.round(pass / total * 100);
    el.innerHTML = '<div class="score-hero"><div class="score-num">' + pct + '%</div><div><b>' +
      (title || '官方验收') + '</b> ' + (pct >= 90 ? '<span class="okc">一档达标</span>' :
      pct >= 75 ? '<span class="warnc">二档</span>' : '<span class="badc">需整改</span>') +
      ' · ' + pass + '/' + total + ' 项</div></div>' +
      items.map(i => '<div class="tline ' + (i.pass ? 'ok' : 'bad') + '"><span>' +
        (i.pass ? '✅' : '❌') + '</span><span><b>' + i.name + '</b><br><span class="mut f12">' +
        (i.detail || '') + '</span></span></div>').join('');
  }

  global.T5 = { toast, post, get, postBlob, badge, renderTest };
})(window);

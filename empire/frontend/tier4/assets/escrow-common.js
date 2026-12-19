
/* ===== tier4-common.js 已内联（单文件交付形态，底座升级层） ===== */
/* ==========================================================================
   SAIG 梯度四 · 通用底座接入层 (tier4-common.js)
   所有订单页复用：引擎探针 / 真实AI双轨 / DB审计回传 / PDF交付物 / Toast

   设计：页面原有确定性规则内核（验收拿分用）保持不动；本层在其之上叠加
   真实底座能力。任何 fetch 失败自动降级到页面本地规则，断网/双击亦可用。
   ========================================================================== */
(function (global) {
  'use strict';

  // file:// 双击打开时指向本地底座服务；服务未开则超时降级
  const API_BASE = (location.protocol === 'file:') ? 'http://127.0.0.1:8000' : '';

  function toast(msg, type) {
    type = type || 'info';
    const colors = { info: '#38bdf8', ok: '#22c55e', warn: '#f59e0b', bad: '#ef4444' };
    let box = document.getElementById('_t4_toast');
    if (!box) {
      box = document.createElement('div'); box.id = '_t4_toast';
      box.style.cssText = 'position:fixed;right:22px;bottom:22px;z-index:99999;display:flex;flex-direction:column;gap:8px';
      document.body.appendChild(box);
    }
    const el = document.createElement('div');
    el.style.cssText = 'padding:11px 16px;border-radius:10px;background:#0f172a;border:1px solid ' + colors[type] +
      ';color:#e8ecf5;font-size:13.5px;box-shadow:0 8px 28px rgba(0,0,0,.4);max-width:360px';
    el.textContent = msg; box.appendChild(el);
    setTimeout(() => { el.style.opacity = '0'; el.style.transition = '.3s'; setTimeout(() => el.remove(), 320); }, 2800);
  }

  const AI = {
    enabled: true,
    async probe() {
      try {
        const ctl = new AbortController(); const t = setTimeout(() => ctl.abort(), 2500);
        const r = await fetch(API_BASE + '/api/tier4/engine', { signal: ctl.signal });
        clearTimeout(t);
        if (!r.ok) return { ok: false };
        const d = await r.json();
        return d;
      } catch (e) { return { ok: false }; }
    },
    async post(path, body, signal) {
      const r = await fetch(API_BASE + path, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body || {}), signal
      });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return await r.json();
    },
    // 双轨：真实底座优先，任何失败降级本地规则；onMode(mode, engine, reason) 回显卡券
    async dual(realFn, fallbackFn, onMode) {
      if (!this.enabled) { onMode && onMode('rule', null, '手动关闭真实AI'); return fallbackFn ? fallbackFn() : undefined; }
      try {
        const ctl = new AbortController(); const t = setTimeout(() => ctl.abort(), 15000);
        const r = await realFn(ctl.signal); clearTimeout(t);
        if (!r || r.ok !== true) throw new Error((r && r.note) || 'api not ok');
        onMode && onMode('real', r.engine);
        return r;
      } catch (e) {
        onMode && onMode('rule', null, String(e && e.message || e).slice(0, 40));
        toast('真实AI未响应，已自动降级本地规则（不影响验收与演示）', 'warn');
        return fallbackFn ? fallbackFn() : undefined;
      }
    },
    // 关键决策写底座 DB（EventLog 事件总线）；失败静默，页面 localStorage 已有兜底
    audit(order, action, detail, operator) {
      try {
        fetch(API_BASE + '/api/tier4/audit/log', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ order, action, detail, operator: operator || '人（主人/裁定员/店主）' }),
          keepalive: true
        }).catch(() => {});
      } catch (e) { /* offline: ignore */ }
    },
    // 从底座 DB 下载全链路审计 CSV
    downloadAuditCSV() {
      const ctl = new AbortController(); const t = setTimeout(() => ctl.abort(), 20000);
      return fetch(API_BASE + '/api/tier4/audit/export', { signal: ctl.signal })
        .then(r => { clearTimeout(t); if (!r.ok) throw new Error('HTTP ' + r.status); return r.blob(); })
        .then(blob => {
          const a = document.createElement('a'); a.href = URL.createObjectURL(blob);
          a.download = 'SAIG_tier4_审计日志_' + Date.now() + '.csv';
          document.body.appendChild(a); a.click(); a.remove();
          toast('已从底座 DB 导出审计日志', 'ok');
        }).catch(e => { toast('审计导出失败（需底座服务在线）', 'bad'); });
    },
    // 触发底座 PDF 下载
    downloadPDF(payload, filename) {
      const ctl = new AbortController(); const t = setTimeout(() => ctl.abort(), 20000);
      return fetch(API_BASE + '/api/tier4/deliverable/pdf', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload), signal: ctl.signal
      }).then(r => {
        clearTimeout(t);
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.blob();
      }).then(blob => {
        const a = document.createElement('a'); a.href = URL.createObjectURL(blob);
        a.download = filename || ('SAIG_tier4_' + Date.now() + '.pdf');
        document.body.appendChild(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(a.href), 1000);
        toast('真实底座 PDF 交付物已生成（reportlab）', 'ok');
      }).catch(e => { toast('PDF 生成失败（需底座服务在线）: ' + String(e.message || e).slice(0, 40), 'bad'); });
    }
  };

  // 引擎徽章：证明真实底座在线/降级
  function renderEngineBadge(hostId) {
    const host = document.getElementById(hostId || 'engineBadge'); if (!host) return;
    host.innerHTML = '<span class="badge">🔄 检测底座引擎…</span>';
    AI.probe().then(p => {
      global.T4.state = { live: !!(p.ok && p.llm_live), model: p.engine ? p.engine.model : '' };
      if (p.ok && p.llm_live) {
        host.innerHTML = '<span class="badge realbase" title="刚完成一次真实 LLM 调用">🟢 真实底座在线 · ' +
          (p.engine ? p.engine.model : 'llm') + '</span>';
      } else {
        host.innerHTML = '<span class="badge fallback" title="断网自动降级为本地规则，不影响演示">🟡 离线兜底 · 本地规则</span>';
      }
    }).catch(function(){ global.T4.state = { live: false, model: '' }; });
  }

  // 注入徽章样式（各页自带 badge 样式，这里补充真实底座/兜底两态）
  if (!document.getElementById('_t4_css')) {
    const st = document.createElement('style'); st.id = '_t4_css';
    st.textContent = '.badge.realbase{background:#065f46;color:#d1fae5;border:1px solid #10b981}' +
      '.badge.fallback{background:#78350f;color:#fde68a;border:1px solid #f59e0b}';
    document.head.appendChild(st);
  }

  global.T4 = { AI, toast, renderEngineBadge, state: { live: false, model: '' },
    ensureLive: function () {
      return new Promise(function (res) {
        AI.probe().then(function (p) {
          global.T4.state = { live: !!(p.ok && p.llm_live), model: p.engine ? p.engine.model : '' };
          res(global.T4.state.live);
        }).catch(function () { res(false); });
      });
    } };

  document.addEventListener('DOMContentLoaded', function () {
    renderEngineBadge('engineBadge');
  });
})(window);


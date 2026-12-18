/* ==========================================================================
   SAIG 梯度三 · 通用前端底座 (shared utilities)
   所有订单页复用：存储 / 提示 / 一键验收 / 导出 / 中国数字解析 等
   ========================================================================== */
(function (global) {
  'use strict';

  // ---------- 本地存储（数据只存在店主自己账户，满足隐私红线） ----------
  const Store = {
    get(key, def) {
      try { const v = localStorage.getItem('saig_t3_' + key); return v == null ? def : JSON.parse(v); }
      catch (e) { return def; }
    },
    set(key, val) { try { localStorage.setItem('saig_t3_' + key, JSON.stringify(val)); } catch (e) {} },
    del(key) { try { localStorage.removeItem('saig_t3_' + key); } catch (e) {} },
    reset(prefix) {
      Object.keys(localStorage).filter(k => k.startsWith('saig_t3_' + (prefix || ''))).forEach(k => localStorage.removeItem(k));
    }
  };

  // ---------- Toast ----------
  function toast(msg, type) {
    type = type || 'info';
    const colors = { info: '#38bdf8', ok: '#22c55e', warn: '#f59e0b', bad: '#ef4444' };
    let box = document.getElementById('_t3_toast');
    if (!box) {
      box = document.createElement('div'); box.id = '_t3_toast';
      box.style.cssText = 'position:fixed;right:22px;bottom:22px;z-index:9999;display:flex;flex-direction:column;gap:8px';
      document.body.appendChild(box);
    }
    const el = document.createElement('div');
    el.style.cssText = 'padding:11px 16px;border-radius:10px;background:#1a1f2e;border:1px solid ' + colors[type] +
      ';color:#e8ecf5;font-size:13.5px;box-shadow:0 8px 28px rgba(0,0,0,.4);max-width:340px;animation:t3in .2s';
    el.textContent = msg; box.appendChild(el);
    setTimeout(() => { el.style.opacity = '0'; el.style.transition = '.3s'; setTimeout(() => el.remove(), 320); }, 2600);
  }

  // ---------- 一键验收框架 ----------
  // items: [{name, pass:boolean, detail}]  -> 渲染结果并给出一档判定
  function renderTest(containerId, items, scoreName) {
    const el = document.getElementById(containerId); if (!el) return;
    const pass = items.filter(i => i.pass).length;
    const total = items.length;
    const pct = Math.round(pass / total * 100);
    let rows = items.map(i =>
      `<div class="testline"><span class="name">${i.pass ? '✅' : '❌'} ${i.name}${i.detail ? ' <span class="f12 muted">— ' + i.detail + '</span>' : ''}</span>` +
      `<span class="res ${i.pass ? 'ok' : 'bad'}">${i.pass ? '通过' : '未过'}</span></div>`).join('');
    el.innerHTML =
      `<div class="score-hero"><div><div class="score-num">${pct}%</div><div class="f12 muted">验收项通过率 ${pass}/${total}</div></div>` +
      `<div style="flex:1;min-width:180px"><div style="font-weight:700;margin-bottom:8px">${scoreName || '验收结果'} · ${pct >= 90 ? '<span style="color:var(--ok)">一档达标</span>' : pct >= 75 ? '<span style="color:var(--warn)">二档</span>' : '<span style="color:var(--bad)">需整改</span>'}</div>` +
      `<div class="bar ${pct >= 90 ? 'ok' : ''}"><i style="width:${pct}%"></i></div></div></div>` +
      `<div style="margin-top:12px">${rows}</div>`;
    return { pass, total, pct };
  }

  // ---------- 导出 CSV（带 BOM，Excel 中文不乱码） ----------
  function exportCSV(filename, headers, rows) {
    const esc = v => '"' + String(v == null ? '' : v).replace(/"/g, '""') + '"';
    const csv = '\ufeff' + [headers.map(esc).join(',')].concat(rows.map(r => r.map(esc).join(','))).join('\r\n');
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' });
    const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = filename;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    toast('已导出 ' + filename, 'ok');
  }

  // ---------- 中文数字 / 金额解析 ----------
  const CN_NUM = { 零:0,〇:0,一:1,二:2,两:2,三:3,四:4,五:5,六:6,七:7,八:8,九:9 };
  function cn2num(s) {
    if (!s) return NaN;
    s = String(s).trim();
    if (/^\d+(\.\d+)?$/.test(s)) return parseFloat(s);
    // 处理「十/百/千/万」简单组合
    let total = 0, section = 0, num = 0;
    for (const ch of s) {
      if (CN_NUM[ch] !== undefined) num = CN_NUM[ch];
      else if (ch === '十') { section += (num || 1) * 10; num = 0; }
      else if (ch === '百') { section += (num || 1) * 100; num = 0; }
      else if (ch === '千') { section += (num || 1) * 1000; num = 0; }
      else if (ch === '万') { total += (section + num) * 10000; section = 0; num = 0; }
      else return NaN;
    }
    return total + section + num;
  }
  // 从文本里抽第一个数字（中文或阿拉伯）
  function extractNum(text) {
    const ar = text.match(/\d+(\.\d+)?/);
    if (ar) return parseFloat(ar[0]);
    const cn = text.match(/[零〇一二两三四五六七八九十百千万]+/);
    if (cn) return cn2num(cn[0]);
    return null;
  }

  // ---------- 日期工具 ----------
  function today() { return new Date().toISOString().slice(0, 10); }
  function fmtDate(d) { return d.toISOString ? d.toISOString().slice(0, 10) : String(d).slice(0, 10); }
  // 确定性伪随机（种子）—— 保证每次生成的模拟数据一致，演示可复现
  function mulberry32(seed) {
    return function () {
      seed |= 0; seed = seed + 0x6D2B79F5 | 0;
      let t = Math.imul(seed ^ seed >>> 15, 1 | seed);
      t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t;
      return ((t ^ t >>> 14) >>> 0) / 4294967296;
    };
  }

  // ---------- 简易情绪/关键词分类（#19 复用） ----------
  function classifySentiment(text) {
    const t = String(text || '');
    const badWords = ['难吃','差','失望','冷','迟到','漏','错','脏','服务差','态度','太咸','太淡','生','糊','贵','坑','不吃','退货','投诉','偏','慢','等太久','敷衍','生气','恶心','馊'];
    const goodWords = ['好吃','赞','推荐','满意','新鲜','快','热情','地道','香','干净','实惠','好吃','回购','棒','不错','喜欢','分量足','味道好'];
    let b = 0, g = 0;
    badWords.forEach(w => { if (t.includes(w)) b++; });
    goodWords.forEach(w => { if (t.includes(w)) g++; });
    // 星级 / 表情
    if (/[1-2]星|一星|二星|😡|👎/.test(t)) b += 2;
    if (/[4-5]星|五星|四星|😍|👍/.test(t)) g += 2;
    if (/3星|三星|一般|还行|普通|将就/.test(t)) return 'mid';
    if (b > g) return 'bad';
    if (g > b) return 'good';
    return 'mid';
  }

  // ---------- 隐私脱敏（回复不得泄露顾客信息） ----------
  function maskPII(text) {
    return String(text || '')
      .replace(/1[3-9]\d{9}/g, '1**********')       // 手机号
      .replace(/\d{6,}/g, '****')                     // 长数字
      .replace(/[\u4e00-\u9fa5]{1,2}(先生|女士|小姐)/g, '**顾客'); // 姓氏称呼
  }

  // ---------- 全链路审计日志（亮点②-3：时间戳 + 操作人 + 动作 + 内容快照） ----------
  const Audit = {
    KEY: 'audit_log',
    all() { return Store.get(this.KEY, []); },
    log(action, detail, operator) {
      const rec = {
        ts: new Date().toISOString(),
        operator: operator || '店主/用户（人）',
        action: action,
        detail: String(detail == null ? '' : detail).slice(0, 300),
        by: 'AI 执行 · 人决策'
      };
      const arr = this.all(); arr.push(rec);
      Store.set(this.KEY, arr.slice(-200)); // 保留最近 200 条
      return rec;
    },
    clear() { Store.del(this.KEY); },
    exportCSV() {
      const rows = this.all().map(r => [r.ts, r.operator, r.action, r.detail, r.by]);
      exportCSV('SPU审计日志_' + today() + '.csv',
        ['时间戳', '操作人', '动作', '内容快照', '人机分工'], rows);
    },
    // 渲染审计面板（可折叠，嵌入页面底部）
    render(containerId) {
      const el = document.getElementById(containerId); if (!el) return;
      const arr = this.all();
      const rows = arr.slice().reverse().slice(0, 30).map(r =>
        `<tr><td class="mono f12">${r.ts.replace('T',' ').slice(0,19)}</td>` +
        `<td>${r.operator}</td><td><b>${r.action}</b></td>` +
        `<td class="muted f12">${r.detail || '—'}</td></tr>`).join('');
      el.innerHTML =
        `<div class="row" style="justify-content:space-between">
           <span class="f13 muted">共 <b>${arr.length}</b> 条决策记录 · 时间戳 + 操作人 + 内容快照 · 可追溯可复核</span>
           <span class="row"><button class="btn sm" data-act="audit-export">⬇ 导出审计日志</button>
           <button class="btn sm" data-act="audit-clear">清空</button></span>
         </div>` +
        (rows ? `<div class="scroll mt14"><table class="tbl"><thead><tr>
           <th>时间戳</th><th>操作人</th><th>动作/决策</th><th>内容快照</th>
         </tr></thead><tbody>${rows}</tbody></table></div>`
         : `<p class="muted f13 mt14">暂无记录。每次「确认发出 / 本人保存 / 同意发送 / 退订 / 写入标识」等关键决策都会自动记录于此。</p>`);
      el.querySelector('[data-act="audit-export"]')?.addEventListener('click', () => this.exportCSV());
      el.querySelector('[data-act="audit-clear"]')?.addEventListener('click', () => { this.clear(); this.render(containerId); toast('审计日志已清空', 'warn'); });
    }
  };

  // 标记关键决策：各页决策点调用 T3.Audit.log(...)，或由下方兜底自动识别
  // 零侵入兜底：按按钮文本关键词自动记录关键决策（确认/保存/同意/退订/发送/写入）
  const AUDIT_RULES = [
    ['确认发出', '确认发出回复'], ['批量确认', '批量确认发出'],
    ['本人确认', '本人确认保存'], ['确认保存', '确认保存'],
    ['同意', '用户同意授权'], ['退订', '用户退订'],
    ['写入标识', '写入 AIGC 标识'], ['转前台', '一键转人工'],
    ['核销', '券核销'], ['入会', '会员入会']
  ];
  function mountAuditAuto() {
    // 显式 data-audit 优先
    document.addEventListener('click', function (e) {
      const t = e.target.closest('[data-audit]');
      if (t) Audit.log(t.getAttribute('data-audit'), t.getAttribute('data-audit-detail') || t.textContent.trim());
    }, true);
    // 文本关键词兜底（避免与上方重复：仅在无 data-audit 时记录）
    document.addEventListener('click', function (e) {
      const btn = e.target.closest('button,.btn,button *');
      if (!btn) return;
      if (btn.closest('[data-audit]')) return;
      const el = btn.closest('button,.btn') || btn;
      const label = (el.textContent || '').trim();
      for (const [kw, action] of AUDIT_RULES) {
        if (label.indexOf(kw) >= 0) {
          // 去重：同一次点击只记一条
          if (el.__t3AuditTS && Date.now() - el.__t3AuditTS < 400) return;
          el.__t3AuditTS = Date.now();
          Audit.log(action, label);
          break;
        }
      }
    }, false);
  }

  // ---------- 赛后商业化落地方案（亮点④-1：站发单方算账） ----------
  function renderCommercial() {
    const cfg = (window.T3_CONFIG && window.T3_CONFIG.orders || [])
      .find(o => location.pathname.indexOf(o.file) >= 0 || location.hash.indexOf(o.id) >= 0)
      || (window.T3_CONFIG && window.T3_CONFIG.orders || [])[0];
    if (!cfg || !cfg.commercial) return;
    const c = cfg.commercial;
    const host = document.getElementById('commercialHost'); if (!host) return;
    host.innerHTML =
      `<div class="sec-title">赛后商业化落地与迭代建议（发单方视角）</div>
       <div class="card" style="border-color:#22c55e55;background:linear-gradient(180deg,#22c55e0a,transparent)">
         <div class="row" style="justify-content:space-between">
           <h3>💹 ${cfg.name} · 商业化落地方案</h3>
           <span class="badge ok">赛后真实价值</span>
         </div>
         <p class="f13 muted mt8"><b style="color:var(--txt)">痛点：</b>${c.pain}</p>
         <div class="grid c3 mt14">
           ${c.path.map((p,i)=>`<div class="stat" style="font-size:12.5px;line-height:1.6">${p}</div>`).join('')}
         </div>
         <div class="grid c3 mt14">
           <div class="stat"><div class="k">投入</div><div class="f13" style="margin-top:4px">${c.roi.input}</div></div>
           <div class="stat"><div class="k">产出（可量化）</div><div class="f13" style="margin-top:4px;color:var(--ok)">${c.roi.output}</div></div>
           <div class="stat"><div class="k">见效周期</div><div class="f13" style="margin-top:4px">${c.roi.cycle}</div></div>
         </div>
         <div class="mt14">${c.iterate.map(x=>`<span class="chip">${x}</span>`).join('')}</div>
       </div>`;
  }

  // ---------- 真实底座 AI 双轨（亮点②-3三级降级：云端API→本地规则→静态包） ----------
  // 优先调用 sell-everything 后端的真实 LLM；任何失败自动降级到本地规则函数。
  const API_BASE = (location.protocol === 'file:')
    ? 'http://127.0.0.1:8000'   // 双击打开时也指向本地服务；服务未开则超时降级
    : '';
  const AI = {
    enabled: Store.get('ai_real', true),   // 默认开启真实AI，可一键切回规则演示
    async probe() {
      try {
        const ctl = new AbortController(); const t = setTimeout(() => ctl.abort(), 2500);
        const r = await fetch(API_BASE + '/api/tier3/engine', { signal: ctl.signal });
        clearTimeout(t);
        if (!r.ok) return { ok: false };
        const d = await r.json();
        return { ok: !!(d.llm_live), engine: d.engine, capabilities: d.capabilities };
      } catch (e) { return { ok: false }; }
    },
    // 通用双轨调用：realPath=()=>Promise, fallback=()=>any
    async dual(realPath, fallback, onMode) {
      if (!this.enabled) { onMode && onMode('rule'); return fallback(); }
      try {
        const ctl = new AbortController(); const t = setTimeout(() => ctl.abort(), 15000);
        const r = await realPath(ctl.signal); clearTimeout(t);
        if (!r.ok) throw new Error(r.note || 'api returned not ok');
        onMode && onMode('real', r.engine);
        return r;
      } catch (e) {
        onMode && onMode('rule');
        toast('真实AI未响应，已自动降级本地规则（不影响演示）', 'warn');
        return fallback();
      }
    },
    async post(path, body, signal) {
      const r = await fetch(API_BASE + path, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body), signal
      });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return await r.json();
    },
    async audit(order, action, detail, operator) {
      try {
        await fetch(API_BASE + '/api/tier3/audit/log', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ order, action, detail, operator }),
          keepalive: true
        });
      } catch (e) { /* 离线时忽略，localStorage 已记录 */ }
    }
  };

  global.T3 = {
    Store, toast, renderTest, exportCSV, cn2num, extractNum,
    today, fmtDate, mulberry32, classifySentiment, maskPII,
    Audit, renderCommercial, mountAuditAuto, AI, CONFIG: window.T3_CONFIG || null
  };
  // 自动渲染"引擎状态"徽章（证明真实底座在线/降级）
  function renderEngineBadge() {
    const host = document.getElementById('engineBadge'); if (!host) return;
    AI.probe().then(p => {
      if (p.ok) {
        host.innerHTML = '<span class="badge ok" title="真实底座在线">🟢 真实AI在线 · ' +
          (p.engine ? p.engine.model : 'deepseek') + '</span>';
      } else {
        host.innerHTML = '<span class="badge warn" title="自动降级本地规则">🟡 离线兜底 · 本地规则</span>';
      }
    });
  }
  // 注入统一 CSS
  if (!document.getElementById('_t3_css')) {
    const link = document.createElement('link'); link.id = '_t3_css';
    link.rel = 'stylesheet'; link.href = 'tier3.css'; document.head.appendChild(link);
  }
  // DOM 就绪后：自动渲染商业化方案、审计日志面板；挂载审计兜底
  document.addEventListener('DOMContentLoaded', function () {
    renderCommercial();
    if (document.getElementById('auditHost')) Audit.render('auditHost');
    mountAuditAuto();
    renderEngineBadge();
  });
})(window);

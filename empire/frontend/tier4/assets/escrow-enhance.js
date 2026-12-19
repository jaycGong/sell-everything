/* ==========================================================================
 * SAIG #13 互助单担保结算 · 可信结算中枢增强模块 (escrow-enhance.js)
 * --------------------------------------------------------------------------
 * 依赖 escrow-core.js 提供的全局：accounts/orders/ledger/NAMES/escOp/escApi/
 * applyServerState/escBackend/ESC_API/capPer/capDaily/renderAccScore 等。
 * 所有新增能力均为「增量叠加」，不改动确定性内核与资金状态机。
 * 铁律：AI 只做二次校验/解释/底纹；金额与状态一律服务端权威。
 * ========================================================================== */
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var API = (location.protocol === 'file:') ? 'http://127.0.0.1:8000' : '';
  function esc(s) { return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;'); }
  function shortName(n) { return String(n).replace(/\(.*/, ''); }
  function toast(msg, type) {
    if (window.T4 && T4.toast) return T4.toast(msg, type);
    console.log('[' + (type || 'info') + '] ' + msg);
  }

  /* -------------------- 信用分级限额（联动 #14） -------------------- */
  window.loadCreditCap = async function () {
    var score = +(($('creditScore') && $('creditScore').value) || 80);
    var box = $('creditCapBox'); if (!box) return;
    try {
      var r = await fetch(API + '/api/tier4/escrow/credit-cap', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ score: score })
      }).then(function (x) { return x.json(); });
      var c = r.cap;
      box.innerHTML = '<div class="kv blue" style="padding:8px 10px;margin-top:6px">' +
        '<span class="credit-tier" style="background:' + c.color + '22;color:' + c.color + '">' + c.tier + ' · ' + c.score + ' 分</span>' +
        '<div style="margin-top:6px">单笔上限 <b>¥' + c.per + '</b> ｜ 每日上限 <b>¥' + c.daily + '</b></div>' +
        '<div style="font-size:11px;color:#64748b;margin-top:4px">' +
        '优质档放宽需主人二次确认（沙盒演示）；基础红线单笔≤50/每日≤200。</div></div>';
    } catch (e) {
      box.innerHTML = '<div style="color:#EF4444;font-size:12px;margin-top:6px">查询失败（需底座服务在线）</div>';
    }
  };

  /* -------------------- qwen4-max 二次校验 + 智能超额引导 -------------------- */
  // 下单前调用：把确定性内核的判定交给 AI 复核、解释；不覆盖任何金额/状态。
  window.aiValidateOrder = async function (ctx) {
    var box = $('aiValidateBox'); if (!box) return;
    box.innerHTML = '<span style="color:#3B6EF0">🌐 qwen4-max 二次校验中…</span>';
    try {
      var r = await fetch(API + '/api/tier4/escrow/validate', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          op: '下单', payer: ctx.payer, runner: ctx.runner, amount: ctx.amount, task: ctx.task,
          caps: { per: (typeof capPer !== 'undefined' ? capPer : 50), daily: (typeof capDaily !== 'undefined' ? capDaily : 200) },
          server_decision: ctx.server_decision || { allowed: true }
        })
      }).then(function (x) { return x.json(); });
      if (!r.ok) throw new Error('fallback');
      var agreeColor = r.agreement === 'agree' ? '#22C55E' : '#F59E0B';
      box.innerHTML = '<div style="border-left:3px solid #3B6EF0;padding-left:10px">' +
        '<div style="font-size:11px;color:#3B6EF0;margin-bottom:4px">🌐 qwen4-max 二次校验 · ' +
        (r.engine && r.engine.model ? esc(r.engine.model) : 'llm') + '</div>' +
        '<div style="font-size:12.5px;color:#1E293B">✔ 复核结论：<b style="color:' + agreeColor + '">' +
        (r.agreement === 'agree' ? '同意内核判定' : '提示异常') + '</b></div>' +
        '<div style="font-size:12px;color:#475569;margin:4px 0">' + esc(r.plain) + '</div>' +
        (r.suggestion ? '<div style="font-size:12px;color:#1E293B;background:#eff4ff;border-radius:8px;padding:6px 8px">' + esc(r.suggestion) + '</div>' : '') +
        '<div style="font-size:10.5px;color:#94a3b8;margin-top:6px">资金以服务端确定性内核为准 · AI 仅复核与解释</div></div>';
    } catch (e) {
      // 智能超额引导（本地兜底）：给出可执行建议，而非简单拦截
      var per = (typeof capPer !== 'undefined' ? capPer : 50);
      var sug = (ctx.amount > per)
        ? ('单笔 ¥' + ctx.amount + ' 超过 ¥' + per + ' 上限，建议拆成 ' + Math.ceil(ctx.amount / per) + ' 单发布，或提升信用分提高限额。')
        : '资金由确定性内核校验，AI 复核暂不可用（不影响账目）。';
      box.innerHTML = '<div style="font-size:12px;color:#F59E0B">⚠ ' + esc(sug) + '</div>';
    }
  };

  /* -------------------- 订单状态进度条 -------------------- */
  // 把「待接单→待交付→待确认→已完成」四阶段映射到资金状态。
  window._enhProgress = function (o) {
    var stages = ['待接单', '待交付', '待确认', '已完成'];
    var idxMap = { CREATED: 0, ACCEPTED: 1, DELIVERED: 2, DISPUTED: 2, RELEASED: 3, REFUNDED: 3 };
    var idx = idxMap[o.state] != null ? idxMap[o.state] : 0;
    var refunded = o.state === 'REFUNDED';
    var h = '<div class="prog">';
    stages.forEach(function (s, i) {
      var cls = i < idx ? 'done' : (i === idx ? 'cur' : '');
      var label = s;
      if (refunded && i === 3) label = '已退回';
      h += '<div class="seg ' + cls + '">' + label + '</div>';
    });
    h += '</div>';
    var fund = o.state === 'CREATED' ? '💰 已冻结 → 冻结池' :
               o.state === 'ACCEPTED' ? '💰 冻结中 → 待划转' :
               o.state === 'DELIVERED' ? '💰 待确认 → 待划转' :
               o.state === 'DISPUTED' ? '🔒 资金锁定 → 人工' :
               o.state === 'RELEASED' ? '✅ 已到账 → 接单方' : '↩ 已原路退回';
    return h + '<div style="font-size:11px;color:#64748b;margin-top:6px">' + fund + '</div>';
  };
  // 注入到订单卡片：重写 renderOrders 的输出（在 core 渲染后调用）
  function injectProgress() {
    var board = $('orderBoard'); if (!board) return;
    var cards = board.querySelectorAll('.order');
    cards.forEach(function (card) {
      if (card.querySelector('.prog')) return; // 已注入
      var txt = card.querySelector('.ot');
      if (!txt) return;
      var m = String(txt.textContent).match(/#(\d+)/);
      if (!m) return;
      var o = (typeof findOrder === 'function') ? findOrder(+m[1]) : null;
      if (!o) return;
      var el = document.createElement('div');
      el.innerHTML = window._enhProgress(o);
      card.appendChild(el);
    });
  }

  /* -------------------- 资金看板（纯 Canvas/SVG，零外部依赖） -------------------- */
  function ledgerStats() {
    // 聚合最近 7 天（按流水顺序近 7 笔日期分布模拟趋势；沙盒用时间标签聚合）
    var income = 0, expense = 0, freeze = 0, refund = 0;
    var typeCount = {};
    (ledger || []).forEach(function (l) {
      typeCount[l.type] = (typeCount[l.type] || 0) + 1;
      (l.moves || []).forEach(function (m) {
        if (m.frozen) { freeze += m.delta; }
        else if (m.delta > 0) { income += m.delta; }
        else { expense += Math.abs(m.delta); }
      });
    });
    return { income: income, expense: expense, freeze: freeze, refund: refund, typeCount: typeCount };
  }
  window.renderBoard = function () {
    var st = ledgerStats();
    // 趋势：用账户初始化 + 各场景类型累计做一个可读的条形图
    var tc = $('trendChart');
    if (tc) {
      var max = Math.max(1, st.income, st.expense, st.freeze);
      tc.innerHTML =
        barRow('发放', st.income, max, '#22C55E') +
        barRow('支出/冻结', st.expense, max, '#3B6EF0') +
        barRow('冻结池', Math.abs(st.freeze), max, '#F59E0B') +
        '<div style="font-size:11px;color:#94a3b8;margin-top:8px">统计口径：全部流水累计（沙盒演示）· 共 ' + (ledger || []).length + ' 笔</div>';
    }
    var pc = $('typeChart');
    if (pc) {
      var total = 0; for (var k in st.typeCount) total += st.typeCount[k];
      var colors = { '发放': '#22C55E', '冻结': '#F59E0B', '放款': '#3B6EF0', '退回': '#94a3b8', '接单': '#6366F1', '送达': '#0EA5E9', '争议': '#EF4444' };
      var h = '';
      Object.keys(st.typeCount).forEach(function (k) {
        var pct = total ? Math.round(st.typeCount[k] / total * 100) : 0;
        h += barRow(k, pct, 100, colors[k] || '#3B6EF0', '%');
      });
      pc.innerHTML = h || '<div style="color:#94a3b8;font-size:12px">暂无流水</div>';
    }
    var snap = $('accountSnapshot');
    if (snap) {
      var s = '<table class="tt"><tr><th>账户</th><th>可用</th><th>今日下单</th></tr>';
      NAMES.forEach(function (n) {
        var a = accounts[n] || {};
        s += '<tr><td>' + shortName(n) + '</td><td class="amt">' + (a.avail || 0) + '</td><td>¥' + (a.today || 0) + '</td></tr>';
      });
      s += '<tr><td><b>冻结池</b></td><td class="amt" colspan="2">' + (typeof frozenPool !== 'undefined' ? frozenPool : 0) + '</td></tr></table>';
      snap.innerHTML = s;
    }
  };
  function barRow(label, val, max, color, suffix) {
    var pct = max ? Math.min(100, Math.round(val / max * 100)) : 0;
    return '<div class="bar-row"><span class="bl">' + esc(label) + '</span>' +
      '<span class="bar-track"><span class="bar-fill" style="width:' + pct + '%;background:' + color + '"></span></span>' +
      '<span class="bv">' + val + (suffix || '') + '</span></div>';
  }

  /* -------------------- 多维对账报表 -------------------- */
  window.runReconReport = async function () {
    var box = $('reconReport'); if (!box) return;
    box.innerHTML = '<span style="color:#3B6EF0">对账中…</span>';
    try {
      var r = await fetch(API + '/api/tier4/escrow/recon').then(function (x) { return x.json(); });
      var h = '<div class="kv ' + (r.recon_ok ? '' : 'red') + '" style="padding:8px 10px">' +
        '<b>深度对账：' + (r.recon_ok ? '✔ 账实相符' : '✘ 账实不符') + '</b></div>';
      h += '<table class="tt" style="margin-top:8px"><tr><th>账户</th><th>差异</th><th>结论</th></tr>';
      Object.keys(r.diff || {}).forEach(function (n) {
        h += '<tr><td>' + shortName(n) + '</td><td>' + r.diff[n] + '</td><td>' + (r.diff[n] === 0 ? '✔' : '✘') + '</td></tr>';
      });
      h += '<tr><td>冻结池</td><td>' + (Math.round((r.replay_pool - r.pool) * 100) / 100) + '</td><td>' + (Math.abs(r.replay_pool - r.pool) < 0.01 ? '✔' : '✘') + '</td></tr></table>';
      h += '<div style="font-size:11px;color:#64748b;margin-top:8px">对账维度：订单↔流水、收入↔支出、冻结↔解冻 · 恒等式 Σ可用+冻结=400 · ' + (r.invariant && r.invariant.ok ? '成立' : '不成立') + '</div>';
      box.innerHTML = h;
    } catch (e) { box.innerHTML = '<div style="color:#EF4444">对账服务不可用（需底座在线）</div>'; }
  };

  /* -------------------- Excel 导出 -------------------- */
  window.exportXLSX = function () {
    var a = document.createElement('a');
    a.href = API + '/api/tier4/escrow/export/xlsx'; a.download = 'SAIG_13_流水.xlsx';
    document.body.appendChild(a); a.click(); a.remove();
    toast('Excel 流水已生成（含沙盒水印）', 'ok');
  };

  /* -------------------- 规则中心 -------------------- */
  window.loadRules = async function () {
    var box = $('rulesView'); if (!box) return;
    try {
      var r = await fetch(API + '/api/tier4/escrow/rules').then(function (x) { return x.json(); });
      var ru = r.rules;
      var h = '<div class="kv blue" style="padding:8px 10px">单笔上限 <b>¥' + ru.per_cap + '</b> ｜ 每日上限 <b>¥' + ru.daily_cap + '</b> ｜ 超时 <b>' + ru.timeout_s + 's</b> ｜ 清算 <b>' + esc(ru.settle_mode) + '</b></div>';
      h += '<table class="tt" style="margin-top:8px"><tr><th>ID</th><th>规则</th><th>条件</th><th>动作</th><th>启用</th></tr>';
      (ru.rules || []).forEach(function (x) {
        h += '<tr><td>' + x.id + '</td><td>' + esc(x.name) + '</td><td><code>' + esc(x.cond) + '</code></td><td>' + esc(x.action) + '</td><td>' + (x.enabled ? '✔' : '✘') + '</td></tr>';
      });
      h += '</table>';
      box.innerHTML = h;
    } catch (e) { box.innerHTML = '<div style="color:#EF4444">规则读取失败（需底座在线）</div>'; }
  };
  window.genRulesDoc = async function () {
    var box = $('rulesDocBox'); if (!box) return;
    box.innerHTML = '<span style="color:#3B6EF0">🌐 qwen4-max 生成规则说明中…</span>';
    try {
      var r = await fetch(API + '/api/tier4/escrow/rulesdoc', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }).then(function (x) { return x.json(); });
      if (r.ok && r.markdown) {
        box.innerHTML = '<div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;padding:12px;white-space:pre-wrap;font-size:12.5px">' + esc(r.markdown) + '</div>';
      } else {
        box.innerHTML = '<div style="color:#F59E0B">AI 生成暂不可用，一页说明（说明·商业化 Tab）已含完整规则。</div>';
      }
    } catch (e) { box.innerHTML = '<div style="color:#EF4444">生成失败（需底座在线）</div>'; }
  };

  /* -------------------- 电子凭证（wan2.7-image-pro 底纹 + Canvas 叠加真实数据） -------------------- */
  var voucherBg = null;
  function loadVoucherBg(cb) {
    var cv = $('voucherCanvas'); if (!cv) return;
    var ctx = cv.getContext('2d');
    // 先画兜底底纹
    drawFallbackBg(ctx, cv.width, cv.height);
    fetch(API + '/api/tier4/escrow/voucher-bg', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
      .then(function (x) { return x.json(); })
      .then(function (r) {
        if (r.ok && r.url) {
          voucherBg = new Image();
          voucherBg.onload = function () { cb && cb(); };
          voucherBg.src = r.url;
        } else { cb && cb(); }
      })
      .catch(function () { cb && cb(); });
  }
  function drawFallbackBg(ctx, w, h) {
    var g = ctx.createLinearGradient(0, 0, w, h);
    g.addColorStop(0, '#eef4ff'); g.addColorStop(1, '#f0fdf4');
    ctx.fillStyle = g; ctx.fillRect(0, 0, w, h);
    ctx.strokeStyle = '#3B6EF0'; ctx.lineWidth = 8; ctx.strokeRect(16, 16, w - 32, h - 32);
    ctx.strokeStyle = '#22C55E'; ctx.lineWidth = 2; ctx.strokeRect(28, 28, w - 56, h - 56);
  }
  window.fillVoucherLedger = function () {
    var sel = $('voucherLedger'); if (!sel) return;
    var h = '';
    (ledger || []).slice().reverse().forEach(function (l, i) {
      h += '<option value="' + i + '">#' + l.orderId + ' · ' + esc(l.type) + ' · ' + esc(l.desc.slice(0, 22)) + '</option>';
    });
    sel.innerHTML = h || '<option value="">暂无流水，请先下单</option>';
  };
  window.genVoucher = function () {
    var cv = $('voucherCanvas'); if (!cv) return;
    var sel = $('voucherLedger');
    var list = (ledger || []).slice().reverse();
    var l = list[+(sel && sel.value || 0)];
    if (!l) { toast('请先下一单产生流水', 'warn'); return; }
    loadVoucherBg(function () {
      var ctx = cv.getContext('2d');
      var w = cv.width, h = cv.height;
      if (voucherBg && voucherBg.complete) {
        ctx.drawImage(voucherBg, 0, 0, w, h);
      } else { drawFallbackBg(ctx, w, h); }
      // 半透明白底提升可读性
      ctx.fillStyle = 'rgba(255,255,255,0.82)';
      ctx.fillRect(70, 90, w - 140, h - 180);
      ctx.strokeStyle = '#cbd5e1'; ctx.lineWidth = 1;
      ctx.strokeRect(70, 90, w - 140, h - 180);
      // 标题
      ctx.fillStyle = '#1E293B'; ctx.font = 'bold 34px "Microsoft YaHei",sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('沙盒担保结算凭证', w / 2, 150);
      ctx.font = '16px "Microsoft YaHei",sans-serif'; ctx.fillStyle = '#EF4444';
      ctx.fillText('虚拟积分沙盒 · 非真实支付 · 不可用于银行对账', w / 2, 182);
      // 明细
      ctx.textAlign = 'left'; ctx.font = '18px "Microsoft YaHei",sans-serif';
      var lines = [
        ['流水摘要', l.desc],
        ['交易类型', l.type],
        ['关联订单', '#' + l.orderId],
        ['记录时间', l.t],
        ['资金变动', (l.moves || []).map(function (m) { return (m.frozen ? '冻结池' : m.acct) + ' ' + (m.delta >= 0 ? '+' : '') + m.delta; }).join('  /  ')]
      ];
      var y = 240;
      lines.forEach(function (p) {
        ctx.fillStyle = '#64748b'; ctx.fillText(p[0], 120, y);
        ctx.fillStyle = '#1E293B'; ctx.font = 'bold 18px "Microsoft YaHei",sans-serif';
        ctx.fillText(String(p[1]).slice(0, 40), 260, y);
        ctx.font = '18px "Microsoft YaHei",sans-serif';
        ctx.strokeStyle = '#e2e8f0'; ctx.beginPath(); ctx.moveTo(120, y + 14); ctx.lineTo(w - 120, y + 14); ctx.stroke();
        y += 52;
      });
      // 电子印章（Canvas 绘制，非图片模型文字）
      ctx.save();
      ctx.translate(w - 210, h - 190); ctx.rotate(-0.22);
      ctx.strokeStyle = '#EF4444'; ctx.lineWidth = 5;
      ctx.beginPath(); ctx.arc(0, 0, 62, 0, Math.PI * 2); ctx.stroke();
      ctx.fillStyle = '#EF4444'; ctx.font = 'bold 17px "Microsoft YaHei",sans-serif'; ctx.textAlign = 'center';
      ctx.fillText('沙盒结算专用章', 0, -6);
      ctx.font = '12px "Microsoft YaHei",sans-serif'; ctx.fillText('SAIG #13 · 虚拟', 0, 16);
      ctx.restore();
      // 流水号
      ctx.fillStyle = '#94a3b8'; ctx.font = '13px Consolas,monospace'; ctx.textAlign = 'left';
      ctx.fillText('TXN-' + String(l.orderId).padStart(4, '0') + '-' + (l.t || '').replace(/:/g, ''), 120, h - 110);
      var info = $('voucherInfo');
      if (info) info.innerHTML = '<div class="kv blue" style="padding:8px 10px">✔ 凭证已生成<br>' +
        '<span style="font-size:11px;color:#64748b">底纹：wan2.7-image-pro ｜ 文字：Canvas 叠加真实流水数据 ｜ 印章：Canvas 绘制（沙盒标识）</span></div>';
    });
  };
  window.downloadVoucher = function () {
    var cv = $('voucherCanvas'); if (!cv) return;
    var a = document.createElement('a');
    a.href = cv.toDataURL('image/png'); a.download = 'SAIG_13_结算凭证_' + Date.now() + '.png';
    document.body.appendChild(a); a.click(); a.remove();
    toast('凭证 PNG 已保存', 'ok');
  };

  /* -------------------- 初始化 + 挂钩 -------------------- */
  function boot() {
    // 下单成功后自动触发 qwen4-max 二次校验（不改金额/状态，仅复核+解释）
    if (typeof window.createOrder === 'function') {
      var _create = window.createOrder;
      window.createOrder = function () {
        var beforeCount = (typeof orders !== 'undefined' && orders) ? orders.length : 0;
        var r = _create.apply(this, arguments);
        // 读取本次下单上下文（从表单与最新订单）
        var o = (typeof orders !== 'undefined' && orders[0]) ? orders[0] : null;
        if (o && orders.length > beforeCount) {
          window.aiValidateOrder({
            payer: shortName(o.payer), runner: (o.runner && o.runner !== '（广播）') ? shortName(o.runner) : '广播',
            amount: o.amount, task: o.task,
            server_decision: { allowed: true, state: 'CREATED', frozen: o.amount }
          });
        }
        return r;
      };
    }
    // 原有 renderOrders 渲染后注入进度条
    if (typeof window.renderOrders === 'function') {
      var _render = window.renderOrders;
      window.renderOrders = function () { var r = _render.apply(this, arguments); setTimeout(injectProgress, 0); return r; };
    }
    // 进度条定时刷新
    setInterval(injectProgress, 2500);
    // 切到看板/凭证 Tab 时刷新
    if (typeof window.switchTab === 'function') {
      var _switch = window.switchTab;
      window.switchTab = function (t) {
        var r = _switch.apply(this, arguments);
        if (t === 'board') { renderBoard(); runReconReport(); }
        if (t === 'voucher') { fillVoucherLedger(); }
        if (t === 'rules') { loadRules(); }
        return r;
      };
    }
    // 服务状态同步后刷新看板
    if (typeof window.applyServerState === 'function') {
      var _apply = window.applyServerState;
      window.applyServerState = function () { var r = _apply.apply(this, arguments); setTimeout(renderBoard, 0); return r; };
    }
    setTimeout(function () { renderBoard(); loadCreditCap(); }, 800);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();

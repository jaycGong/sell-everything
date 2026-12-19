/* ==========================================================================
   #18 小店经营智能中枢 · 公共运行时
   API 统一走 /api/tier2/*（密钥在服务端 .env，前端零密钥、零硬编码）
   语音：Web Speech API（浏览器原生，零 API 消耗）+ 语音反馈 speechSynthesis
   ========================================================================== */
(function (g) {
  'use strict';

  const $ = id => document.getElementById(id);
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const money = n => '¥' + Number(n || 0).toLocaleString('zh-CN', {maximumFractionDigits: 2});

  function toast(msg, type) {
    let box = $('toast');
    if (!box) { box = document.createElement('div'); box.id = 'toast'; document.body.appendChild(box); }
    const el = document.createElement('div');
    el.textContent = msg;
    box.appendChild(el);
    setTimeout(() => { el.style.opacity = '0'; el.style.transition = '.3s'; setTimeout(() => el.remove(), 320); }, 2600);
  }

  async function api(path, body, timeoutMs, method) {
    const ctl = new AbortController();
    const t = setTimeout(() => ctl.abort(), timeoutMs || 20000);
    try {
      const opt = { method: method || (body === undefined ? 'GET' : 'POST'), signal: ctl.signal,
                   headers: {} };
      if (body !== undefined) { opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
      const r = await fetch(path, opt);
      return await r.json();
    } catch (e) { return { ok: false, error: String(e) }; }
    finally { clearTimeout(t); }
  }
  const get = (p, t) => api(p, undefined, t);
  const post = (p, b, t) => api(p, b || {}, t, 'POST');

  /* ---------- 引擎徽章 ---------- */
  async function badge(id) {
    const el = $(id); if (!el) return;
    const e = await get('/api/tier2/engine', 25000);
    const live = e && e.llm_live;
    el.textContent = live ? '● qwen4-max 在线' : '○ 规则兜底';
    el.className = 'chip ' + (live ? 'ok' : 'warn');
    el.title = '文本 qwen4-max · 图片 wan2.7-image-pro · 密钥在服务端 .env';
  }

  /* ---------- 语音识别（Web Speech API） ---------- */
  const terms = ['热干面','炸酱面','鱼籽面','面窝','豆皮','蛋酒','米酒','过早','下碗面','打包带走','多把葱','码子',
    '面粉','酱料','鸡蛋','黄瓜','青菜','猪肉','鱼籽','打包盒','房租','水电','燃气'];
  let rec = null;
  function speak(text) {
    try {
      if (!('speechSynthesis' in window) || !text) return;
      speechSynthesis.cancel();
      const u = new SpeechSynthesisUtterance(text);
      u.lang = 'zh-CN'; u.rate = 1.0; u.pitch = 0.9;
      speechSynthesis.speak(u);
    } catch (e) {}
  }
  function voiceSupported() { return !!(window.SpeechRecognition || window.webkitSpeechRecognition); }
  function listen(opts) {
    opts = opts || {};
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) { toast('当前浏览器不支持语音识别，请用文字录入（Chrome/Edge 支持）'); return null; }
    if (rec) { try { rec.stop(); } catch (e) {} rec = null; return null; }
    rec = new SR();
    rec.lang = 'zh-CN'; rec.interimResults = false; rec.maxAlternatives = 1;
    rec.continuous = false;
    try { if (terms.length && rec.grammars) { /* 词库提示：浏览器支持度有限，主要靠服务端行话解析 */ } } catch (e) {}
    rec.onstart = () => opts.onstart && opts.onstart();
    rec.onresult = e => {
      const txt = e.results[e.results.length - 1][0].transcript;
      rec = null; opts.onresult && opts.onresult(txt);
    };
    rec.onerror = ev => { rec = null; toast('语音识别失败：' + (ev.error || '未知') + '，请用文字录入'); opts.onend && opts.onend(); };
    rec.onend = () => { rec = null; opts.onend && opts.onend(); };
    try { rec.start(); return rec; }
    catch (e) { rec = null; toast('无法启动麦克风，请检查浏览器权限'); return null; }
  }

  /* ---------- 数字滚动 ---------- */
  function countUp(el, to, prefix, suffix) {
    if (!el) return;
    const from = Number(el.dataset.v || 0), target = Number(to || 0);
    const t0 = performance.now(), dur = 500;
    function frame(t) {
      const k = Math.min(1, (t - t0) / dur), ease = 1 - Math.pow(1 - k, 3);
      const v = from + (target - from) * ease;
      el.textContent = (prefix || '') + v.toLocaleString('zh-CN', {maximumFractionDigits: 2}) + (suffix || '');
      if (k < 1) requestAnimationFrame(frame); else el.dataset.v = target;
    }
    requestAnimationFrame(frame);
  }

  /* ---------- 底部导航高亮 ---------- */
  function nav(active) {
    document.querySelectorAll('.nav a').forEach(a => {
      if (a.dataset.k === active) a.classList.add('on');
    });
  }

  /* ---------- 一键验收渲染 ---------- */
  function renderTest(containerId, items, title) {
    const el = $(containerId); if (!el) return null;
    const pass = items.filter(i => i.pass).length, pct = Math.round(pass / items.length * 100);
    const rows = items.map(i => `<div class="tline ${i.pass ? 'ok' : 'bad'}"><span>${i.pass ? '✓' : '✕'}</span><span><b>${esc(i.name)}</b><br><span class="mut f12">${esc(i.detail || '')}</span></span></div>`).join('');
    el.innerHTML = `<div class="notice ${pct >= 90 ? 'ok' : 'warn'}">` +
      `<div class="row" style="gap:14px"><div class="score">${pct}<span style="font-size:15px">%</span></div>` +
      `<div><b>${esc(title || '')}</b><br><span class="f12 mut">${pass}/${items.length} 项通过 · 满分标准 100 分口径 · AI 生成建议仅供参考</span></div></div></div>` + rows;
    return { pass, total: items.length, pct };
  }

  /* ---------- 本地偏好（语音反馈开关等） ---------- */
  const pref = {
    get(k, d) { try { const v = localStorage.getItem('o18_' + k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } },
    set(k, v) { try { localStorage.setItem('o18_' + k, JSON.stringify(v)); } catch (e) {} }
  };

  g.O18 = { $, esc, money, toast, api, get, post, badge, speak, voiceSupported, listen,
            countUp, nav, renderTest, pref, terms };
})(window);

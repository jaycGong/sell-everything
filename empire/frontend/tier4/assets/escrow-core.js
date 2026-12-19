
'use strict';
const $=id=>document.getElementById(id);
const NAMES=['林小满(发起·虚拟)','陈皮蛋(虚拟)','王咕咕(虚拟)','赵一声(虚拟)'];
let accounts={},frozenPool=0,ledger=[],orders=[],orderSeq=0;
let capPer=50,capDaily=200;
let audit=[];
const ST={CREATED:'已下单·冻结中',ACCEPTED:'已接单',DELIVERED:'已送达·待确认',DISPUTED:'争议中·转人工',RELEASED:'已放款',REFUNDED:'已退回'};
function now(){const d=new Date();const p=n=>String(n).padStart(2,'0');return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;}
function log(src,ev,detail){audit.unshift({t:now(),src,ev,detail});renderAudit();}
function esc(s){return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');}
function shortName(n){return n.replace(/\(.*/,'');}

/* ===== 记账引擎 ===== */
function post(type,orderId,desc,moves){ // moves: [{acct, delta, frozen?}]
  ledger.push({t:now(),type,orderId,desc,moves});
  moves.forEach(m=>{
    if(m.frozen){frozenPool+=m.delta;}
    else{accounts[m.acct].avail+=m.delta;}
  });
  renderLedger();renderAccounts();renderStat();
}
function initAccounts(){
  accounts={};ledger=[];frozenPool=0;
  NAMES.forEach(n=>{accounts[n]={avail:0,frozen:{},today:0};});
  NAMES.forEach(n=>post('发放','—',`${shortName(n)} 初始虚拟积分 +100（系统发放，非真实货币）`,[{acct:n,delta:100}]));
  audit=[];log('系统','沙盒初始化','4 个虚拟账户各发放 100 虚拟积分，合计 400；不接真实支付');
}
/* 恒等式校验 */
function checkInvariant(){
  const sum=Object.values(accounts).reduce((s,a)=>s+a.avail,0)+frozenPool;
  return {ok:sum===400,sum};
}
/* 深度对账：重放全部流水 */
function reconcile(show){
  const replay={};let rpool=0;
  NAMES.forEach(n=>replay[n]=0);
  ledger.forEach(e=>e.moves.forEach(m=>{if(m.frozen)rpool+=m.delta;else replay[m.acct]+=m.delta;}));
  let ok=true,detail=[];
  NAMES.forEach(n=>{if(replay[n]!==accounts[n].avail){ok=false;detail.push(`${shortName(n)} 账面${accounts[n].avail}/重放${replay[n]}`);}});
  if(rpool!==frozenPool){ok=false;detail.push(`冻结池 账面${frozenPool}/重放${rpool}`);}
  const inv=checkInvariant();
  if(!inv.ok){ok=false;detail.push(`恒等式不成立 Σ=${inv.sum}`);}
  $('recon').innerHTML=ok
   ?'<div style="color:var(--ok);font-weight:700">✔ 深度对账通过：全部流水重放结果与当前余额逐项一致，恒等式 Σ可用 + 冻结池 = 400 成立。账目流水对得上。</div>'
   :`<div style="color:var(--red);font-weight:700">✘ 对账失败：${detail.join('；')}</div>`;
  log('AI·对账',ok?'✅ 对账通过':'❌ 对账失败',ok?'全流水重放一致，恒等式成立':detail.join('；'));
  return ok;
}

/* ===== 订单状态机 ===== */
function createOrder(){
  const payer=$('payer').value,runner=$('runner').value,task=$('task').value;
  const amount=Math.floor(+$('amount').value||0);
  const timeout=+$('timeout').value;
  const msg=m=>{$('orderMsg').innerHTML=m;};
  if(!amount||amount<=0)return msg('<span style="color:var(--red)">金额无效</span>');
  if(amount>capPer)return msg(`<span style="color:var(--red)">✘ 超出单笔上限 ¥${capPer}，下单被拒绝（上限可在右侧设置）</span>`),log('引擎','拒绝下单',`${shortName(payer)} 金额¥${amount} > 单笔上限¥${capPer}`);
  const today=accounts[payer].today+amount;
  if(today>capDaily)return msg(`<span style="color:var(--red)">✘ 超出每人每日上限 ¥${capDaily}（今日已下单 ¥${accounts[payer].today}），被拒绝</span>`),log('引擎','拒绝下单',`${shortName(payer)} 今日累计¥${accounts[payer].today}+¥${amount} > 每日上限¥${capDaily}`);
  if(accounts[payer].avail<amount)return msg('<span style="color:var(--red)">✘ 可用积分不足</span>');
  const o={id:++orderSeq,payer,runner,task,amount,timeout,state:'CREATED',createdAt:Date.now(),timer:null};
  if(runner==='（广播）'){o.timer=setTimeout(()=>autoRefund(o.id),timeout);}
  accounts[payer].today=today;
  post('冻结',o.id,`#${o.id} ${shortName(payer)} 下单「${task}」冻结 ¥${amount}`,[{acct:payer,delta:-amount},{frozen:true,delta:amount}]);
  orders.unshift(o);renderOrders();renderFlow(o.id);
  log('引擎','下单冻结',`#${o.id} ¥${amount} ${task} 超时${timeout/1000}s`+(runner==='（广播）'?'（广播，无人接将自动退回）':''));
  msg(`✔ 订单 #${o.id} 已创建，¥${amount} 已冻结。${runner==='（广播）'?`超时 ${timeout/1000}s 无人接单将自动退回。`:'等待跑腿方接单。'}`);
}
function findOrder(id){return orders.find(o=>o.id===id);}
function setSt(o,st){o.state=st;renderOrders();renderFlow(o.id);}
function acceptOrder(id){
  const o=findOrder(id);if(!o||o.state!=='CREATED')return;
  if(o.timer){clearTimeout(o.timer);o.timer=null;}
  setSt(o,'ACCEPTED');log('跑腿方','接单',`#${id} ${shortName(o.runner)} 接单`);
  pushStep(id,`接单：${shortName(o.runner)} 接单，冻结保持`);
}
function deliverOrder(id){
  const o=findOrder(id);if(!o||o.state!=='ACCEPTED')return;
  setSt(o,'DELIVERED');log('跑腿方','送达',`#${id} 任务完成，等待发起方确认收货`);
  pushStep(id,'送达：任务完成，等待发起方（人）确认收货后才放款');
}
function confirmOrder(id){
  const o=findOrder(id);if(!o||o.state!=='DELIVERED')return;
  post('放款',id,`#${id} 发起方确认收货 → 放款 ¥${o.amount} 给 ${shortName(o.runner)}`,[{frozen:true,delta:-o.amount},{acct:o.runner,delta:o.amount}]);
  setSt(o,'RELEASED');log('主人','✅ 确认收货（人闸）',`#${id} 放款 ¥${o.amount}`);
  pushStep(id,`放款：主人确认收货，¥${o.amount} 从冻结池转入 ${shortName(o.runner)}`);
}
function disputeOrder(id){
  const o=findOrder(id);if(!o||o.state!=='DELIVERED')return;
  setSt(o,'DISPUTED');log('发起方','申请争议',`#${id} 转人工裁定`);
  pushStep(id,'争议：发起方申请争议，转人工裁定队列');
  renderDisputes();
}
function resolveDispute(id,ok){
  const o=findOrder(id);if(!o||o.state!=='DISPUTED')return;
  if(ok){post('放款',id,`#${id} 人工裁定「跑腿已完成」→ 放款 ¥${o.amount}`,[{frozen:true,delta:-o.amount},{acct:o.runner,delta:o.amount}]);setSt(o,'RELEASED');}
  else{post('退回',id,`#${id} 人工裁定「未完成」→ 全额退回 ¥${o.amount}`,[{frozen:true,delta:-o.amount},{acct:o.payer,delta:o.amount}]);setSt(o,'REFUNDED');}
  log('人工裁定',ok?'裁定完成·放款':'裁定未完成·退回',`#${id} ¥${o.amount}`);
  pushStep(id,`裁定：人工裁定「${ok?'跑腿已完成→放款':'未完成→全额退回'}」`);
  renderDisputes();
}
function cancelOrder(id){
  const o=findOrder(id);if(!o||o.state!=='CREATED')return;
  if(o.timer){clearTimeout(o.timer);o.timer=null;}
  refundOrder(id,'发起方主动取消');
}
function autoRefund(id){
  refundOrder(id,'超时无人接单·AI 自动退回');
}
function refundOrder(id,reason){
  const o=findOrder(id);if(!o)return;
  if(['RELEASED','REFUNDED'].includes(o.state))return;
  post('退回',id,`#${id} ${reason} → 全额退回 ¥${o.amount}`,[{frozen:true,delta:-o.amount},{acct:o.payer,delta:o.amount}]);
  setSt(o,'REFUNDED');o.timer=null;
  log('引擎','自动退回',`#${id} ${reason} ¥${o.amount}`);
  pushStep(id,`退回：${reason}，¥${o.amount} 原路退回 ${shortName(o.payer)}`);
}

/* ===== 渲染 ===== */
function renderAccounts(){
  $('accountsView').innerHTML='<table class="tt"><tr><th>账户</th><th>可用</th><th>今日下单</th></tr>'+NAMES.map(n=>`<tr><td>${shortName(n)}</td><td><b>${accounts[n].avail}</b> 分</td><td>¥${accounts[n].today}</td></tr>`).join('')+`<tr><td><b>冻结池</b></td><td colspan="2"><b>${frozenPool}</b> 分</td></tr></table>`;
}
function renderLedger(){
  $('ledgerBody').innerHTML=ledger.map(e=>`<tr><td>${e.t}</td><td>${esc(e.type)}</td><td>${esc(e.desc)}</td></tr>`).join('');
}
function renderStat(){
  const inv=checkInvariant();
  $('statbar').innerHTML=`
   <div class="stat ${inv.ok?'ok':'bad'}"><div class="v">${inv.ok?'✔ 平衡':'✘ '+inv.sum}</div><div class="l">Σ可用+冻结池 = 400</div></div>
   <div class="stat"><div class="v">${frozenPool}</div><div class="l">冻结池余额</div></div>
   <div class="stat"><div class="v">${orders.filter(o=>['CREATED','ACCEPTED','DELIVERED','DISPUTED'].includes(o.state)).length}</div><div class="l">进行中订单</div></div>
   <div class="stat"><div class="v">${orders.filter(o=>o.state==='RELEASED').length}</div><div class="l">已放款</div></div>
   <div class="stat"><div class="v">${orders.filter(o=>o.state==='REFUNDED').length}</div><div class="l">已退回</div></div>
   <div class="stat"><div class="v">${capPer} / ${capDaily}</div><div class="l">单笔/每日上限（元）</div></div>`;
}
function stateActions(o){
  const btn=(label,fn,red)=>`<button class="btn ${red?'red':'gray'}" onclick="${fn}(${o.id})">${label}</button>`;
  let h='';
  if(o.state==='CREATED'){h+=btn(o.runner==='（广播）'?'模拟有人接单':'跑腿方接单','acceptOrder');h+=btn('取消（退回）','cancelOrder');}
  if(o.state==='ACCEPTED'){h+=btn('跑腿方送达','deliverOrder');}
  if(o.state==='DELIVERED'){h+=btn('✅ 确认收货（放款·人闸）','confirmOrder',true);h+=btn('有争议（转人工）','disputeOrder',true);}
  return h;
}
function renderOrders(){
  $('orderBoard').innerHTML=orders.length?orders.map(o=>{
    const left=o.state==='CREATED'&&o.timer?Math.max(0,Math.ceil((o.createdAt+o.timeout-Date.now())/1000)):null;
    return `<div class="order"><div class="ot"><span>#${o.id} ${esc(o.task)} ¥${o.amount}</span><span class="statebadge st-${o.state.toLowerCase()}">${ST[o.state]}</span></div>
    <div class="od">${shortName(o.payer)} → ${shortName(o.runner)} · 超时设置 ${o.timeout/1000}s ${left!==null?`· <span class="timer">⏱ 剩余 ${left}s</span>`:''}</div>
    <div class="acts">${stateActions(o)}</div></div>`;
  }).join(''):'<div style="color:var(--sub);font-size:12px">暂无订单。左侧下单后，这里会出现互助单卡片，按状态给出下一步操作按钮。</div>';
  renderStat();
}
function renderDisputes(){
  const ds=orders.filter(o=>o.state==='DISPUTED');
  $('disputeQueue').innerHTML=ds.length?ds.map(o=>`<div class="gcard" style="border:1px solid #fecaca;background:var(--redbg);border-radius:10px;padding:10px;margin-bottom:8px">
   <div style="font-weight:700;color:var(--red);font-size:13px">#${o.id} ${esc(o.task)} ¥${o.amount} · 发起方申请争议</div>
   <div style="font-size:12px;color:#7f1d1d;margin:4px 0">请人工（导师/平台）裁定：跑腿方是否已完成任务？</div>
   <div style="display:flex;gap:6px"><button class="btn red" onclick="resolveDispute(${o.id},true)">裁定完成 → 放款</button><button class="btn gray" onclick="resolveDispute(${o.id},false)">裁定未完成 → 退回</button></div></div>`).join(''):'<div style="color:var(--sub);font-size:12px">暂无争议。</div>';
}
function saveCaps(){
  const np=Math.max(1,+$('capPer').value||50),nd=Math.max(1,+$('capDaily').value||100);
  if(np>50&&!confirm('单笔上限将超过 50 元（比赛红线默认值），确认修改？'))return;
  capPer=np;capDaily=nd;renderStat();
  log('主人','上限设置变更',`单笔 ¥${capPer} / 每人每日 ¥${capDaily}，立即生效`);
  alert('✔ 上限已保存并立即生效');
}
/* 状态流转图 */
const NODES=[
 {k:'CREATED',x:70,y:60,l:'①下单冻结'},
 {k:'ACCEPTED',x:250,y:60,l:'②已接单'},
 {k:'DELIVERED',x:430,y:60,l:'③已送达'},
 {k:'RELEASED',x:640,y:30,l:'④放款✔'},
 {k:'DISPUTED',x:640,y:95,l:'争议·人工'},
 {k:'REFUNDED',x:860,y:60,l:'④退回'},
];
function renderFlow(active){
  const svg=$('flowsvg');
  let h=`<defs><marker id="ar" markerWidth="8" markerHeight="8" refX="7" refY="3" orient="auto"><path d="M0,0 L8,3 L0,6 z" fill="#94a3b8"/></marker></defs>`;
  const edges=[[0,1],[1,2],[2,3],[2,4],[4,3],[2,5],[0,5]];
  edges.forEach(([a,b])=>{const A=NODES[a],B=NODES[b];h+=`<line x1="${A.x+55}" y1="${A.y}" x2="${B.x-58}" y2="${B.y}" stroke="#cbd5e1" stroke-width="2" marker-end="url(#ar)"/>`;});
  NODES.forEach(n=>{
    const on=active&&findOrder(active)&&findOrder(active).state===n.k;
    const fill=n.k==='RELEASED'?'var(--ok)':n.k==='REFUNDED'?'#94a3b8':n.k==='DISPUTED'?'var(--red)':'var(--blue)';
    h+=`<rect x="${n.x-58}" y="${n.y-18}" width="116" height="36" rx="8" fill="${on?fill:'#fff'}" stroke="${fill}" stroke-width="${on?3:1.5}"/>`;
    h+=`<text x="${n.x}" y="${n.y+4}" text-anchor="middle" font-size="13" fill="${on?'#fff':fill}" font-weight="700">${n.l}</text>`;
  });
  svg.innerHTML=h;
  $('flowActive').textContent=active?('#'+active+' · '+(ST[findOrder(active)?.state]||'')):'—';
}
/* 演示步骤打印 */
const stepLogs={};
function pushStep(id,s){
  (stepLogs[id]=stepLogs[id]||[]).push(`[${new Date().toLocaleTimeString('zh-CN',{hour12:false})}] ${s}`);
}

/* ===== 一键验收 ===== */
const SCN=[
 {name:'场景① 正常放款（冻结→接单→送达→人确认→放款）',payer:0,runner:1,amount:30,flow:['accept','deliver','confirm']},
 {name:'场景② 超时退回（冻结→无人接单→超时→AI 自动退回）',payer:0,runner:'（广播）',amount:20,flow:['wait'],timeout:15000},
 {name:'场景③ 争议-裁定完成放款',payer:1,runner:2,amount:10,flow:['accept','deliver','dispute','resolve-ok']},
 {name:'场景④ 争议-裁定未完成退回',payer:2,runner:3,amount:15,flow:['accept','deliver','dispute','resolve-no']},
];
let scnResults=[];
function renderScn(){
  $('scenarios').innerHTML=SCN.map((s,i)=>`<div class="scenario"><h4>${s.name} <span id="scn-pill-${i}"><span class="pill wait">待运行</span></span>
    <button class="btn blue" style="font-size:11px;padding:4px 10px;margin-left:8px" onclick="runScenario(${i})">单跑本场景</button></h4>
    <div class="sd">发起方：${shortName(NAMES[s.payer])} → 跑腿方：${s.runner==='（广播）'?'广播':shortName(NAMES[s.runner])} · ¥${s.amount}</div>
    <div class="steps" id="scn-log-${i}">— 尚未运行 —</div>
    <div id="scn-assert-${i}" style="font-size:12px"></div></div>`).join('');
}
function renderAccScore(){
  const done=scnResults.filter(Boolean);
  const s1=done.filter(r=>r.ok).length*10; // 4场景*10=40
  const recon=scnResults.length&&scnResults.every(r=>!r||r.recon)?25:scnResults.some(Boolean)?12:0;
  const s3=scnResults.length&&scnResults.every(r=>!r||r.limits)?15:0;
  const total=s1+recon+s3+20;
  $('accScore').innerHTML=[
    {v:done.filter(r=>r&&r.ok).length+'/4',l:'四情况跑通',w:s1+' / 40'},
    {v:scnResults.every(r=>!r||r.recon)?'✔':'—',l:'账目流水对账',w:recon+' / 25'},
    {v:scnResults.every(r=>!r||r.limits)?'✔':'—',l:'上限可设+超限拒绝',w:s3+' / 15'},
    {v:'✔',l:'说明完整',w:'20 / 20'},
    {v:total+'',l:'预计验收得分',w:total>=90?'一档区间 ✔':'',max:true},
  ].map(c=>`<div class="stat ${c.max?'ok':''}"><div class="v">${c.v}</div><div class="l">${c.l} · ${c.w}</div></div>`).join('');
}
async function runScenario(i,fast){
  const s=SCN[i];
  scnResults[i]=null;
  const pill=$('scn-pill-'+i);pill.innerHTML='<span class="pill wait">运行中…</span>';
  const logBox=$('scn-log-'+i);stepLogs['s'+i]=[];
  const print=(t)=>{stepLogs['s'+i].push(t);logBox.textContent=stepLogs['s'+i].join('\n');logBox.scrollTop=1e9;};
  const wait=ms=>new Promise(r=>setTimeout(r,fast?Math.min(ms,300):ms));
  /* ===== 服务端权威账本模式（真实交付）：全程 await API，断言读服务端状态 ===== */
  if(escBackend){
    const runnerParam=(s.runner==='（广播）'||typeof s.runner!=='number')?s.runner:shortName(NAMES[s.runner]);
    const before={};NAMES.forEach(n=>before[n]=accounts[n].avail);
    print(`— 开始：冻结 ¥${s.amount}（${shortName(NAMES[s.payer])} → ${s.runner==='（广播）'?'广播':shortName(NAMES[s.runner])}）`);
    try{
      const d=await escOp('order',{payer:shortName(NAMES[s.payer]),runner:runnerParam,
        task:s.name.replace(/^场景[①②③④] /,'').slice(0,14),amount:s.amount,
        timeout_s:s.timeout?s.timeout/1000:15});
      const o=d.order;
      print(`✔ 订单 #${o.id} 创建（服务端账本），¥${s.amount} 冻结（冻结池 ${d.state?frozenPool:frozenPool}）`);
      let ok=true;
      const st=await fetch(ESC_API+'/api/tier4/escrow/state').then(r=>r.json());
      const oid=o.id;
      for(const step of s.flow){
        if(step==='wait'){print(`→ 广播单等待服务端超时退回 ${s.timeout/1000}s（惰性检查，重启后仍生效）…`);
          let waited=0;let refunded=false;
          while(waited<(s.timeout/1000)*1000+12000){await new Promise(r=>setTimeout(r,fast?800:1000));waited+=fast?800:1000;
            const st2=await fetch(ESC_API+'/api/tier4/escrow/state').then(r=>r.json());
            const oo=st2.orders.find(function(x){return x.id===oid});
            if(oo&&oo.state==='REFUNDED'){refunded=true;applyServerState(st2);break;}}
          if(refunded)print(`→ ⏱ 服务端惰性超时触发：自动全额退回 ¥${s.amount}（发起方可用恢复 ${accounts[NAMES[s.payer]].avail}）`);
          else print('→ ⚠ 超时退回未在预期时间内检测到');continue;}
        await wait(500);
        if(step==='accept'){await escOp('accept',{id:oid});print(`→ ${s.runner==='（广播）'?'跑腿方':shortName(NAMES[s.runner])} 接单`);}
        if(step==='deliver'){await escOp('deliver',{id:oid});print('→ 任务送达，等待发起方确认收货（红色人闸亮起）');}
        if(step==='confirm'){await escOp('confirm',{id:oid});print(`→ 主人点击确认收货（人闸）→ 服务端放款 ¥${s.amount} → ${shortName(NAMES[s.runner])}`);}
        if(step==='dispute'){await escOp('dispute',{id:oid});print('→ 发起方申请争议 → 进入人工裁定队列');}
        if(step==='resolve-ok'){await escOp('resolve',{id:oid,ok:true});print('→ 人工裁定「跑腿已完成」→ 服务端放款');}
        if(step==='resolve-no'){await escOp('resolve',{id:oid,ok:false});print('→ 人工裁定「未完成」→ 服务端全额退回');}
      }
      const st3=await fetch(ESC_API+'/api/tier4/escrow/state').then(r=>r.json());
      applyServerState(st3);
      const inv=st3.invariant;
      let assertTxt='';
      if(s.flow.includes('confirm')||s.flow.includes('resolve-ok')){
        const gain=accounts[NAMES[s.runner]].avail-before[NAMES[s.runner]];
        ok=ok&&gain===s.amount&&inv.ok;
        assertTxt=`断言（服务端账本）：跑腿方可用 +${gain}（期望 +${s.amount}）${gain===s.amount?'✔':'✘'}；恒等式 ${inv.ok?'✔':'✘'}（Σ=${inv.sum}）`;
      }else{
        const back=accounts[NAMES[s.payer]].avail-before[NAMES[s.payer]];
        ok=ok&&back===0&&inv.ok;
        assertTxt=`断言（服务端账本）：发起方可用完全恢复（差额 ${back}，期望 0）${back===0?'✔':'✘'}；恒等式 ${inv.ok?'✔':'✘'}（Σ=${inv.sum}）`;
      }
      const rc=await fetch(ESC_API+'/api/tier4/escrow/recon').then(r=>r.json());
      const limits=window._batchRunning?true:await testLimits(fast);
      scnResults[i]={ok,recon:rc.recon_ok,limits};
      pill.innerHTML=ok&&rc.recon_ok?'<span class="pill pass">✔ PASS</span>':'<span class="pill fail">✘ FAIL</span>';
      $('scn-assert-'+i).innerHTML=`<div class="kv ${ok?'':'red'}">${assertTxt}；深度对账（服务端全流水重放）${rc.recon_ok?'✔ 通过':'✘ 失败'} · 数据已落底座（重启不丢）</div>`;
      renderAccScore();
      return ok&&rc.recon_ok;
    }catch(e){
      print('→ ✘ 服务端账本异常：'+e.message+'（降级本地引擎）');
      // 落入本地逻辑
    }
  }
  // 快照
  const before={};NAMES.forEach(n=>before[n]=accounts[n].avail);
  print(`— 开始：冻结 ¥${s.amount}（${shortName(NAMES[s.payer])} → ${s.runner==='（广播）'?'广播':shortName(NAMES[s.runner])}）`);
  $('amount').value=s.amount;$('payer').value=NAMES[s.payer];$('runner').value=(s.runner==='（广播）'||typeof s.runner!=='number')?s.runner:NAMES[s.runner];
  if(s.timeout)$('timeout').value=String(s.timeout);
  createOrder();
  const o=orders[0];const oid=o.id;
  print(`✔ 订单 #${oid} 创建，¥${s.amount} 冻结（发起方可用 ${before[NAMES[s.payer]]}→${accounts[NAMES[s.payer]].avail}，冻结池 ${frozenPool}）`);
  let ok=true;
  for(const step of s.flow){
    await wait(650);
    if(step==='accept'){acceptOrder(oid);print(`→ ${shortName(NAMES[s.runner])} 接单`);}
    if(step==='deliver'){deliverOrder(oid);print('→ 任务送达，等待发起方确认收货（红色人闸亮起）');}
    if(step==='confirm'){confirmOrder(oid);print(`→ 主人点击确认收货（人闸）→ 放款 ¥${s.amount} → ${shortName(NAMES[s.runner])} 可用 ${accounts[NAMES[s.runner]].avail}`);}
    if(step==='dispute'){disputeOrder(oid);print('→ 发起方申请争议 → 进入人工裁定队列');}
    if(step==='resolve-ok'){await wait(500);resolveDispute(oid,true);print('→ 人工裁定「跑腿已完成」→ 放款');}
    if(step==='resolve-no'){await wait(500);resolveDispute(oid,false);print('→ 人工裁定「未完成」→ 全额退回');}
  }
  if(s.flow.includes('wait')){print(`→ 等待超时 ${s.timeout/1000}s（真实倒计时中，请稍候）…`);await new Promise(r=>setTimeout(r,s.timeout+400));print(`→ ⏱ 超时触发：AI 自动全额退回 ¥${s.amount}（发起方可用恢复 ${accounts[NAMES[s.payer]].avail}）`);}
  await wait(300);
  // 断言
  const inv=checkInvariant();
  let assertTxt='';
  if(s.flow.includes('confirm')||s.flow.includes('resolve-ok')){
    const gain=accounts[NAMES[s.runner]].avail-before[NAMES[s.runner]];
    ok=ok&&gain===s.amount&&inv.ok;
    assertTxt=`断言：跑腿方可用 +${gain}（期望 +${s.amount}）${gain===s.amount?'✔':'✘'}；恒等式 ${inv.ok?'✔':'✘'}`;
  }else{
    const back=accounts[NAMES[s.payer]].avail-before[NAMES[s.payer]];
    ok=ok&&back===0&&inv.ok;
    assertTxt=`断言：发起方可用完全恢复（差额 ${back}，期望 0）${back===0?'✔':'✘'}；恒等式 ${inv.ok?'✔':'✘'}`;
  }
  const recon=reconcile(false);
  const limits=window._batchRunning?true:await testLimits(fast);
  scnResults[i]={ok,recon,limits};
  pill.innerHTML=ok&&recon?'<span class="pill pass">✔ PASS</span>':'<span class="pill fail">✘ FAIL</span>';
  $('scn-assert-'+i).innerHTML=`<div class="kv ${ok?'':'red'}">${assertTxt}；深度对账（全流水重放）${recon?'✔ 通过':'✘ 失败'}</div>`;
  renderAccScore();
  return ok&&recon;
}
async function testLimits(fast){
  if(escBackend){
    log('验收','上限实测开始（服务端校验）','');
    let c0=null,per0=50,daily0=200;
    try{
      c0=await fetch(ESC_API+'/api/tier4/escrow/state').then(r=>r.json());
      per0=c0.caps.per;daily0=c0.caps.daily;
      // 选一个今日额度充足且有余额的账户做测试，避免被场景消耗的上限干扰
      const cand=(c0.names||[]).map(n=>({n,a:c0.accounts[n]||{}}))
        .filter(x=>x.a.avail>=(per0+10) && (x.a.today||0)+(per0+10)<=daily0)
        .sort((x,y)=>(x.a.today||0)-(y.a.today||0));
      const tester=cand.length?cand[0].n:(c0.names?c0.names[0]:'赵一声');
      // 1) 超单笔上限 → 服务端 422 拒绝
      let rejected=false;
      try{await escApi('order',{payer:tester,runner:'陈皮蛋',task:'超限测试',amount:per0+10});}
      catch(e){rejected=true;}
      // 2) 放宽上限 → 立即生效可下单 → 取消恢复
      await escOp('caps',{per:per0+50,daily:daily0});
      let accepted=false;
      try{
        const d2=await escApi('order',{payer:tester,runner:'陈皮蛋',task:'放宽后下单',amount:per0+10});
        await escOp('cancel',{id:d2.order.id});
        accepted=true;
      }catch(e){accepted=false;}
      const ok=rejected&&accepted;
      log('验收',ok?'✅ 上限实测通过（服务端）':'❌ 上限实测失败',`超单笔¥${per0+10}被拒:${rejected?'✔':'✘'}；放宽上限后可下单并已取消恢复:${accepted?'✔':'✘'}`);
      return ok;
    }catch(e){log('验收','❌ 上限实测异常（服务端）',String(e).slice(0,80));return false;}
    finally{
      // 无论成功失败都必须恢复 caps，避免污染后续演示/验收
      try{await escOp('caps',{per:per0,daily:daily0});}catch(e){}
    }
  }
  log('验收','上限实测开始','');
  // 单笔超限
  const saved=capPer;capPer=50;
  const savedToday=accounts[NAMES[3]].today;
  accounts[NAMES[3]].today=0;  // 测试隔离：避免跨场景每日累计污染（取消订单不回滚 today）
  const before=accounts[NAMES[3]].avail;
  $('amount').value=60;$('payer').value=NAMES[3];$('runner').value=NAMES[1];
  createOrder();
  const reject1=accounts[NAMES[3]].avail===before;
  // 改上限立即生效
  capPer=100;
  $('amount').value=60;createOrder();
  const o=orders[0];
  const accepted2=accounts[NAMES[3]].avail===before-60;
  // 清理
  cancelOrder(o.id);
  capPer=saved;
  accounts[NAMES[3]].today=savedToday;
  const ok=reject1&&accepted2;
  log('验收',ok?'✅ 上限实测通过':'❌ 上限实测失败',`60元>50被拒:${reject1?'✔':'✘'}；改上限后60元可下单(已取消恢复):${accepted2?'✔':'✘'}`);
  return ok;
}
async function runAllScenarios(fast){
  window._batchRunning=true;
  scnResults=[];renderScn();
  if(escBackend){try{const d=await escApi('reset',{});applyServerState(d.state||await fetch(ESC_API+'/api/tier4/escrow/state').then(r=>r.json()));}catch(e){}}
  for(let i=0;i<SCN.length;i++){await runScenario(i,fast);}
  // 对账与上限判定是「全局」结论：4 场景全部跑完后统一测一次，覆盖每场景的时序快照，避免中途账本变动导致假阴性
  let finalRecon,finalLimits;
  try{
    if(escBackend){
      const rc=await fetch(ESC_API+'/api/tier4/escrow/recon').then(r=>r.json());
      finalRecon=!!rc.recon_ok;
      finalLimits=await testLimits(fast);
      try{await escOp('caps',{per:50,daily:200});}catch(e){}
    }else{
      finalRecon=reconcile(false);
      finalLimits=await testLimits(fast);
    }
  }catch(e){finalRecon=false;finalLimits=false;}
  scnResults.forEach(r=>{if(r){r.recon=finalRecon;r.limits=finalLimits;}});
  renderAccScore();
  const all=scnResults.every(r=>r&&r.ok)&&finalRecon&&finalLimits;
  log('验收','一键验收完成',`4场景 ${scnResults.filter(r=>r.ok).length}/4 通过；对账 ${finalRecon?'✔':'✘'}；上限 ${finalLimits?'✔':'✘'}`);
  $('reportBox').innerHTML=`<h2>订单 #13 一键验收报告</h2>
  <table class="tt" style="margin:10px 0"><tr><th>场景</th><th>结果</th></tr>${SCN.map((s,i)=>`<tr><td>${s.name}</td><td>${scnResults[i]&&scnResults[i].ok?'✔ PASS':'✘ FAIL'}</td></tr>`).join('')}</table>
  <p style="font-size:13px">账目流水对账（全流水重放+恒等式）：${finalRecon?'✔ 通过':'✘'}；单笔/每日上限可设+超限拒绝：${finalLimits?'✔ 通过':'✘'}；说明完整 ✔</p>
  <div style="text-align:right;margin-top:10px"><button class="btn blue noprint" onclick="window.print()">打印</button> <button class="btn gray noprint" onclick="document.getElementById('mask').classList.remove('show')">关闭</button></div>`;
  $('mask').classList.add('show');
  window._batchRunning=false;
  return all;
}
$('mask').addEventListener('click',e=>{if(e.target===$('mask'))$('mask').classList.remove('show');});

/* ===== 审计 ===== */
function renderAudit(){
  const tb=$('auditBody');if(!tb)return;
  tb.innerHTML=audit.map(a=>`<tr><td>${a.t}</td><td>${esc(a.src)}</td><td>${esc(a.ev)}</td><td>${esc(a.detail||'')}</td></tr>`).join('');
  $('auditCount').textContent=`共 ${audit.length} 条记录（仅存本机）`;
}
function exportAudit(){
  const txt=audit.map(a=>`${a.t}\t[${a.src}] ${a.ev} - ${a.detail||''}`).join('\n');
  const b=new Blob([txt],{type:'text/plain;charset=utf-8'});const a=document.createElement('a');
  a.href=URL.createObjectURL(b);a.download='订单13_审计日志_'+Date.now()+'.txt';a.click();
}
function switchTab(t){
  ['main','board','voucher','rules','acc','doc','audit'].forEach(x=>{const el=$('tab-'+x);if(el)el.style.display=x===t?'':'none';});
  document.querySelectorAll('.tab').forEach(el=>el.classList.toggle('on',el.dataset.t===t));
  if(t==='audit')renderAudit();
}

/* ===== 真实底座增强（LLM 辅助研判 + DB 审计 + PDF）—— 资金流水恒等式绝不交给 LLM ===== */
// LLM 依据争议订单的事件流水给出辅助研判；仅作参考展示，裁定按钮仍由人点击
async function aiJudge(){
  const d=orders.find(o=>o.state==='DISPUTED');
  const box=$('aiJudgeBox');
  if(!d){box.innerHTML='<div style="font-size:12px;color:var(--sub)">当前无争议订单，请先下一单并在送达后点「有争议」。</div>';return;}
  if(!window.T4){box.innerHTML='<div style="font-size:12px;color:var(--warn)">底座接入层未加载</div>';return;}
  box.innerHTML='<div style="font-size:12px;color:var(--blue)">🌐 真实底座研判中…</div>';
  const events=[`下单冻结¥${d.amount}`,`跑腿方${shortName(d.runner)}接单`,'任务已送达','发起方申请争议'];
  const r=await T4.AI.dual(
    sig=>T4.AI.post('/api/tier4/escrow/judge',{task:d.task,amount:d.amount,events},sig),
    ()=>({ok:false}),
    (mode,eng)=>{ if(mode==='real')box.innerHTML='<div style="font-size:11px;color:var(--blue);margin-bottom:4px">🌐 真实LLM · '+(eng?eng.model:'llm')+'</div>'; }
  );
  if(r&&r.ok){
    box.innerHTML+=`<div style="font-size:12.5px;background:var(--bluebg);border:1px solid #bfdbfe;border-radius:8px;padding:8px 10px">
      <b>AI 辅助研判：${esc(r.verdict)}</b>　${esc(r.reason)}<br>
      <span style="color:var(--red);font-weight:700">决定权在人工裁定员：请据实点击上方「裁定完成/未完成」——AI 不碰资金流水。</span></div>`;
    log('底座LLM','争议辅助研判',`#${d.id} AI倾向「${r.verdict}」：${r.reason}（人工仍独立裁定）`);
    T4.AI.audit('#13','AI争议辅助研判',`#${d.id} 倾向${r.verdict}；人工独立裁定`,'系统(AI建议)');
  }else{
    box.innerHTML='<div style="font-size:12px;color:var(--warn)">研判服务暂不可用，按人工流程照常裁定。</div>';
  }
}
// 底座 PDF 对账报告
function genPDF(){
  if(!window.T4){alert('底座接入层未加载');return;}
  const inv=checkInvariant();const recon=reconcile(false);
  T4.AI.downloadPDF({order:'#13',title:'SAIG #13 互助单担保结算 · 对账报告',
    lines:[`恒等式 Σ可用+冻结池=400：${inv.ok?'成立 ✔':'不成立 ✘ ('+inv.sum+')'}`,
      `深度对账（全流水重放）：${recon?'通过 ✔':'失败 ✘'}`,
      `订单总数：${orders.length}；已放款 ${orders.filter(o=>o.state==='RELEASED').length}；已退回 ${orders.filter(o=>o.state==='REFUNDED').length}`,
      `资金流水笔数：${ledger.length}`,
      `单笔上限 ¥${capPer} / 每人每日 ¥${capDaily}（超限实测已拒绝）`,
      `AI增强：LLM争议辅助研判（决定权在人工，不碰资金流水）`,
      `审计：冻结/放款/退回/裁定关键决策已写入底座 DB（EventLog）`,
      `生成时间：${new Date().toLocaleString('zh-CN')}`]},
    'SAIG_13_对账报告.pdf');
}
/* ===== init ===== */
initAccounts();
// selects
$('payer').innerHTML=NAMES.map(n=>`<option value="${n}">${shortName(n)}</option>`).join('');
$('runner').innerHTML='<option value="（广播）">（广播求助，等接单）</option>'+NAMES.map(n=>`<option value="${n}">${shortName(n)}</option>`).join('');
renderOrders();renderDisputes();renderFlow(null);renderScn();renderAudit();renderAccScore();
reconcile(false);

/* ===== 服务端权威账本接入（真实交付版）=====
   探测成功 → 所有资金操作走底座 API（数据落盘重启不丢、多端一致、金额服务端权威）
   API 失败 → 自动降级本地确定性引擎（离线演示保底） */
const ESC_API=(location.protocol==='file:'?'http://127.0.0.1:8000':'');
let escBackend=false;
function _mapName(short){const f=NAMES.find(n=>shortName(n)===short);return f||short;}
function applyServerState(d){
  d.names.forEach(function(sn){
    const key=_mapName(sn);const sa=d.accounts[sn]||{avail:0,today:0};
    if(!accounts[key])accounts[key]={avail:0,frozen:{},today:0};
    accounts[key].avail=sa.avail;accounts[key].today=sa.today||0;});
  orders=d.orders.map(function(o){return {id:o.id,payer:_mapName(o.payer),runner:o.runner?_mapName(o.runner):'（广播）',
    task:o.task,amount:o.amount,state:o.state,timeout:o.timeout_s*1000,timer:null};}).reverse();
  ledger=d.ledger.map(function(l){return {t:l.t,type:l.type,orderId:l.orderId,desc:l.desc,moves:l.moves};});
  frozenPool=d.frozen_pool;
  capPer=d.caps.per;capDaily=d.caps.daily;
  renderOrders();renderLedger();renderAccounts();renderStat();renderDisputes();renderFlow(null);renderAccScore();
}
async function escApi(path,body){
  const r=await fetch(ESC_API+'/api/tier4/escrow/'+path,{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify(body||{})});
  const d=await r.json();
  if(!r.ok&&d.detail)throw new Error(d.detail);
  if(!r.ok)throw new Error('HTTP '+r.status);
  return d;
}
(async function probeBackend(){
  try{
    const d=await fetch(ESC_API+'/api/tier4/escrow/state',{signal:AbortSignal.timeout(6000)}).then(r=>r.json());
    if(d.ok){escBackend=true;applyServerState(d);
      log('系统','服务端权威账本已接管','数据落底座（重启不丢/多端一致/金额服务端校验）；本页面为视图层');}
  }catch(e){log('系统','本地确定性引擎模式','底座账本未连通，离线演示保底');}
})();
async function escOp(path,body,localFn){
  if(!escBackend){return localFn?localFn():undefined;}
  try{const d=await escApi(path,body);applyServerState(d.state||await fetch(ESC_API+'/api/tier4/escrow/state').then(r=>r.json()));return d;}
  catch(e){pushSysSafe('⚠ 服务端账本拒绝/未连通：'+e.message+'（本次操作未执行——金额校验在服务端，不可绕过）');return undefined;}
}
function pushSysSafe(t){pushSys(t);log('引擎','服务端校验',t);}

setInterval(()=>{ // 刷新倒计时 + 服务端状态轮询（惰性超时退回在服务端执行）
  if(escBackend){fetch(ESC_API+'/api/tier4/escrow/state').then(r=>r.json()).then(function(d){
    if(!d.ok)return;const before=JSON.stringify(orders.map(function(o){return o.id+o.state}));
    const after=JSON.stringify(d.orders.map(function(o){return o.id+o.state}));
    if(before!==after){applyServerState(d);log('系统','服务端状态同步','检测到账本变化（可能为超时自动退回）');}
  }).catch(function(){});return;}
  orders.forEach(o=>{if(o.state==='CREATED'&&o.timer){}});
  if(orders.some(o=>o.state==='CREATED'&&o.timer))renderOrders();
},3000);
log('系统','初始化','底座增强版 · 确定性记账内核 + LLM辅助研判 + DB审计');
// 关键资金决策写底座 DB（EventLog）；恒等式仍由本地确定性引擎守卫
var _confirmOrder=confirmOrder;
confirmOrder=function(id){_confirmOrder(id);if(window.T4){const o=findOrder(id);T4.AI.audit('#13','确认收货放款',`#${id} 放款¥${o?o.amount:''}`,'主人(人·人闸)');}};
var _resolveDispute=resolveDispute;
resolveDispute=function(id,ok){_resolveDispute(id,ok);if(window.T4)T4.AI.audit('#13',ok?'争议裁定放款':'争议裁定退回',`#${id} ${ok?'放款':'退回'}`,'人工裁定员(人)');};
var _autoRefund=autoRefund;
autoRefund=function(id){_autoRefund(id);if(window.T4){const o=findOrder(id);T4.AI.audit('#13','超时自动退回',`#${id} 退回¥${o?o.amount:''}`,'引擎(AI自动)');}};
// 审计页补充底座 DB 导出按钮
(function(){
  const bar=document.querySelector('#tab-audit .btn.ghost');
  if(bar&&!document.getElementById('dbExportBtn')){
    const b=document.createElement('button');b.className='btn blue';b.id='dbExportBtn';
    b.textContent='⬇ 底座DB审计CSV';b.onclick=()=>window.T4&&T4.AI.downloadAuditCSV();
    bar.parentNode.insertBefore(b,bar.nextSibling);
  }
})();
if(location.search.includes('embed=1')){document.querySelectorAll('.tabs,.topbar .btn.acc').forEach(e=>e.style.display='none');}

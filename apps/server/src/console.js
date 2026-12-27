'use strict';
const $ = id => document.getElementById(id);
const fmt = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 8});
const stamp = t => new Date(t).toISOString().slice(0, 16).replace('T', ' ');
const base = '/api/native/paper';
let setup = false, busy = false, opened = null;
const names = new Map();
function item(tag, text, cls) {
  const el = document.createElement(tag);
  if (text != null) el.textContent = text;
  if (cls) el.className = cls;
  return el;
}
async function api(path, body) {
  const headers = {};
  if (body) {
    headers['Content-Type'] = 'application/json';
    headers['X-CSRF-Token'] = document.cookie.split('; ').find(s => s.startsWith('qc_csrf='))?.slice(8) || '';
  }
  const r = await fetch(path, {method: body ? 'POST' : 'GET', headers, body: JSON.stringify(body), cache: 'no-store'});
  if (!r.ok) {
    if (r.status === 401 && !$('desk').hidden) location.reload();
    throw Error(({401:'请检查用户名和密码。',403:'验证失败，请刷新页面。',409:'状态冲突，请刷新并检查账本。',422:'请检查用户名、密码长度或策略参数。',429:'服务正忙，请稍后再试。',503:'无法打开数据库。'})[r.status] || `请求失败 (${r.status})`);
  }
  return r.json();
}
async function perform(fn) {
  if (busy) return;
  busy = true;
  $('notice').textContent = '';
  document.querySelectorAll('button').forEach(b => b.disabled = true);
  try { await fn(); }
  catch (error) { $('notice').textContent = error.message; }
  finally { busy = false; document.querySelectorAll('button').forEach(b => b.disabled = false); }
}
function action(label, fn) {
  const b = item('button', label);
  b.onclick = () => perform(fn);
  return b;
}
async function journal(article, id, kind, before) {
  const rows = await api(`${base}/${id}/${kind}` + (before ? `?before=${before}` : ''));
  const orders = kind === 'orders';
  const wrap = item('div',null,'scroll'), table = item('table'), head = item('tr');
  for (const title of (orders ? ['序号','信号 UTC','指令','状态','成交序号'] : ['序号','成交 UTC','方向','价格','数量','手续费'])) head.append(item('th', title));
  table.append(head);
  for (const r of rows) {
    const tr = item('tr');
    const values = orders ? [r.seq,stamp(r.signal_ms),JSON.stringify(r.intent),r.status,r.fill_seq ?? '—'] :
      [r.seq,stamp(r.time),r.fill.side === 'Buy' ? '买入' : '卖出',...[r.fill.price,r.fill.quantity,r.fill.fee].map(fmt.format)];
    for (const value of values) tr.append(item('td', value));
    table.append(tr);
  }
  wrap.append(table);
  article.append(wrap);
  const nav = item('div',null,'actions');
  if (before) nav.append(action('最新', () => expand(id, kind)));
  if (rows.length === 100 && rows.at(-1).seq > 1) nav.append(action('更早记录', () => expand(id,kind,rows.at(-1).seq)));
  article.append(nav);
}
async function expand(id, kind, before) { opened = {id, kind, before}; await refresh(); }
async function mutate(path, body) {
  const result = await api(base + path, body);
  await refresh();
  if (result.verified_bars != null) $('notice').textContent = `账本验证通过，已核对 ${result.verified_bars} 根行情。`;
}
async function refresh() {
  const runs = await api(base), result = document.createDocumentFragment();
  const count = runs.filter(r => r.running).length;
  for (const run of runs) {
    const {id, summary:s, running} = run;
    const card = item('article'), row = item('div',null,'row');
    row.append(item('h2',`#${id}　${s.market.symbol} · ${s.market.timeframe}`),item('span',`${running?'运行中':'已停止'} · ${run.auto?'自动':'手动'}`,running?'online':''));
    card.append(row,item('small',`${s.market.source} / ${names.get(s.spec.id) || s.spec.id}　${s.last_ms === null?'等待行情':stamp(s.last_ms)+' UTC'}`));
    if (run.error) card.append(item('p',run.error,'warn'));
    const stats = item('dl');
    for (const [label,n] of [['模拟权益',s.equity],['现金',s.cash],['持仓',s.quantity],['手续费',s.fees],['已处理 K 线',s.bars]]) {
      const col = item('div'); col.append(item('dt',label),item('dd',fmt.format(n))); stats.append(col);
    }
    const actions = item('div',null,'actions');
    actions.append(action(running?'停止':'启动', () => mutate(`/${id}/status`,{running:!running})));
    for (const [kind,name] of [['orders','订单'],['fills','成交']]) {
      if (!s[kind]) continue;
      const show = opened?.id === id && opened.kind === kind;
      actions.append(action(`${show?'收起':'查看'}${name} · ${s[kind]}`, () => {
        opened = show ? null : {id,kind}; return refresh();
      }));
    }
    if (!running && s.bars) actions.append(action('核对账本并重建检查点', () => mutate(`/${id}/rebuild`,{})));
    card.append(stats, actions);
    if (opened?.id === id) await journal(card,id,opened.kind,opened.before);
    result.append(card);
  }
  $('runs').replaceChildren(result);
  $('overview').textContent = runs.length ? `运行中 ${count}　已停止 ${runs.length-count}　需检查 ${runs.filter(r=>r.error).length}` : '尚无 Rust 模拟盘。';
  $('stamp').textContent = '同步于 '+new Date().toLocaleTimeString();
}
$('login').onsubmit = e => {
  e.preventDefault();
  perform(async () => {
    const credentials = Object.fromEntries(new FormData($('login')));
    if (setup) { await api('/api/auth/bootstrap',credentials); setup = false; }
    await api('/api/auth/login',credentials);
    location.reload();
  });
};
$('create').onsubmit = e => {
  e.preventDefault();
  const {strategy,...market} = Object.fromEntries(new FormData($('create')));
  perform(() => mutate('',{market,spec:{id:strategy},auto:true}));
};
$('logout').onclick = () => perform(async () => { await api('/api/auth/logout',{}); location.reload(); });
$('refresh').onclick = () => perform(refresh);
perform(async () => {
  setup = (await api('/api/auth/status')).setup_required;
  let user;
  if (!setup) {
    const response = await fetch('/api/auth/me');
    if (response.ok) user = await response.json();
    else if (response.status !== 401) throw Error('无法读取账户，请刷新重试。');
  }
  if (!user) {
    $('heading').textContent = $('enter').textContent = setup ? '创建管理员' : '登录';
    $('hint').textContent = setup ? '用户名至少 3 个字符，密码至少 10 个字符。' : '使用此数据目录中的已有账号。';
    if (setup) $('login').elements.password.autocomplete = 'new-password';
    $('account').hidden = false; return;
  }
  $('owner').textContent = user.username;
  $('identity').hidden = false;
  for (const d of await api('/api/native/strategies')) {
    if (d.perpetual_only) continue;
    names.set(d.id,d.name); $('strategy').add(new Option(d.name,d.id));
  }
  $('desk').hidden = false;
  setInterval(() => { if (!document.hidden && !$('notice').textContent) perform(refresh); },10000);
  await refresh();
});

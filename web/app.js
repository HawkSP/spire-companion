/* Spire Companion - app core: routing, live data, jobs, shared components */
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = (v, d = 1) => (v == null || isNaN(v)) ? '–' : Number(v).toFixed(d);
const sgn = (v, d = 1) => (v == null || isNaN(v)) ? '–' : (v > 0 ? '+' : '') + Number(v).toFixed(d);
const pct = v => v == null ? '–' : Math.round(v * 100) + '%';
const pctP = v => v == null ? '–' : v >= .995 ? '>99%' : v > 0 && v < .005 ? '<1%' : Math.round(v * 100) + '%';   // a simulated chance
const sleep = ms => new Promise(r => setTimeout(r, ms));

const API = {
  async get(p) { const r = await fetch('/api/' + p); const j = await r.json(); if (!r.ok) throw new Error(j.error || r.status); return j; },
  async post(p, b) {
    const r = await fetch('/api/' + p, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b || {}) });
    const j = await r.json(); if (!r.ok) throw new Error(j.error || r.status); return j;
  },
};

const App = {
  pages: [], page: null, run: null, version: -1, status: null,
  catalog: [], byId: {}, results: {}, jobs: {}, tiers: {}, pageData: null, pageText: '', pageName: 'page',
  settings: JSON.parse(localStorage.getItem('sc-settings') || '{}'),
  save() { localStorage.setItem('sc-settings', JSON.stringify(this.settings)); },
};

/* ---------------- pages registry + routing ---------------- */
function definePage(p) { App.pages.push(p); }

function buildNav() {
  const groups = {};
  App.pages.forEach(p => (groups[p.group] = groups[p.group] || []).push(p));
  $('#nav').innerHTML = Object.entries(groups).map(([g, ps]) =>
    `<div class="nav-group">${esc(g)}</div>` + ps.map(p =>
      `<a href="#/${p.id}" data-page="${p.id}" title="${esc(p.title)}">${icon(p.icon)}<span>${esc(p.title)}</span><span class="badge" id="nb-${p.id}" style="display:none"></span></a>`).join('')).join('');
}

/* ---------------- character theme ----------------
   The colours follow the character you're playing; pages with a character picker (Run History, Tier Lists) follow
   the one you pick. Changing character fades the theme over ~1.4 s (registered CSS colours) with a wash of colour. */
const CHAR_WASH = { defect: 'rgba(70,180,235,.38)', ironclad: 'rgba(226,85,63,.38)', silent: 'rgba(108,196,106,.34)',
                    necrobinder: 'rgba(212,90,208,.38)', regent: 'rgba(240,160,58,.38)' };
function setCharTheme(ch) {
  ch = CHAR_WASH[ch] ? ch : 'defect';
  const b = document.body;
  if (b.dataset.char === ch) return;
  const first = !b.dataset.char;
  b.dataset.char = ch;
  if (first || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const w = $('#charWash');
  w.style.setProperty('--wash', CHAR_WASH[ch]);
  w.classList.remove('go'); void w.offsetWidth; w.classList.add('go');
}
function themeFor(ch) { App.themeChar = ch; setCharTheme(ch); }      // a page's own character picker
const runChar = () => (App.run && App.run.found && App.run.char) || 'defect';

async function route() {
  const id = (location.hash.replace(/^#\//, '') || 'overview').split('?')[0];
  const p = App.pages.find(x => x.id === id) || App.pages[0];
  if (App.page !== p) { App.themeChar = null; setCharTheme(runChar()); }
  App.page = p;
  closeModals(); closeJSON();
  App.pageData = null; App.pageText = ''; App.pageName = p.id;
  $$('#nav a').forEach(a => a.classList.toggle('active', a.dataset.page === p.id));
  $('#pageTitle').textContent = p.title;
  $('#pageSub').textContent = p.sub || '';
  const el = $('#content');
  el.innerHTML = `<div class="page" id="page"></div>`;
  el.scrollTop = 0;
  try { await p.render($('#page')); } catch (e) { $('#page').innerHTML = errorBox(e); console.error(e); }
}

function setPageData(data, text, name) {
  App.pageData = data; App.pageText = text || ''; if (name) App.pageName = name;
}

/* ---------------- live status ---------------- */
async function poll() {
  try {
    const s = await API.get('status');
    App.status = s;
    $('#liveDot').classList.toggle('on', s.found);
    $('#liveTxt').textContent = (!s.ready ? s.message : s.demo ? 'Demo · sample run and history' : s.found ? 'Live · watching your save' : 'Waiting for a run…') + (s.engine === 'PyPy' ? ' · PyPy' : '');
    document.body.classList.toggle('demo', !!s.demo);
    const up = s.update && s.update.available ? s.update : null;
    const ub = $('#updBtn');
    ub.style.display = up ? '' : 'none';
    if (up) { ub.innerHTML = `${icon('arrowup')}Update ${esc(up.version)}`; ub.title = `Spire Companion ${up.version} is available`; }
    const running = s.jobs || [];
    $('#jobPill').classList.toggle('on', running.length > 0);
    if (running.length) $('#jobTxt').textContent = running[0].label + (running[0].last ? ' · ' + running[0].last : '');
    if (s.ready && s.version !== App.version) {
      const first = App.version === -1;
      App.version = s.version;
      App.run = await API.get('run');
      renderSideRun();
      setCharTheme(App.themeChar || runChar());
      if (!first && App.page && App.page.onRun) App.page.onRun($('#page'));
      if (!App.catalog.length) loadCatalog();
      document.dispatchEvent(new CustomEvent('run-updated'));
    }
  } catch (e) {
    $('#liveDot').classList.remove('on');
    $('#liveTxt').textContent = 'Can’t reach the app’s server';
  }
  setTimeout(poll, 2000);
}

function renderSideRun() {
  const r = App.run;
  const el = $('#sideRun');
  if (!r || !r.found) { el.innerHTML = `<div class="txt dim">No run in progress</div>`; return; }
  el.innerHTML = `<img src="/img/charicon/${r.char}" onerror="this.style.visibility='hidden'">
    <div class="txt"><b>${esc(r.character)} · A${r.asc}</b>
    <span class="pos" style="color:var(--red)">♥ ${r.hp}/${r.max_hp}</span> &nbsp;<span class="goldc">● ${r.gold}</span> &nbsp;<span class="dim">Act ${r.act}</span></div>`;
}

async function loadCatalog() {
  try {
    const c = await API.get('catalog');
    App.catalog = c.items; App.byId = {};
    c.items.forEach(i => App.byId[i.id] = i);
  } catch (e) { /* retried on next run update */ }
}

/* ---------------- jobs ---------------- */
async function runJob(kind, params = {}, ui = {}) {
  const { id } = await API.post('job/' + kind, params);
  App.jobs[kind] = { id, status: 'running' };
  ui.onStart && ui.onStart(id);
  while (true) {
    await sleep(650);
    let j;
    try { j = await API.get('job/' + id); } catch (e) { continue; }
    if (ui.onLog && j.log) ui.onLog(j.log[j.log.length - 1] || '', j);
    if (j.status !== 'running') {
      App.jobs[kind] = j;
      if (j.status === 'error') { toast(j.error, 'err'); throw new Error(j.error); }
      App.results[kind] = j.result;
      return j.result;
    }
  }
}

function working(label, id = 'wlog') {
  return `<div class="working"><div class="spin"></div><div><b>${esc(label)}</b><div class="wl" id="${id}">Starting on all CPU cores…</div></div></div>`;
}
const logTo = id => line => { const e = document.getElementById(id); if (e && line) e.textContent = line; };

/* ---------------- route strategy (shared by Overview and Routes) ---------------- */
function runSig() {
  const r = App.run;
  if (!r || !r.found) return '';
  const vis = r.map ? r.map.nodes.filter(n => n.visited).length : 0;
  return [r.seed, r.act, r.floor, vis, r.hp, r.max_hp, r.deck.length, r.deck.filter(c => c.upg).length, r.relics.length, r.potions.length].join('|');
}
function planStrategy(onLog) {
  const sig = runSig();
  if (App._strat && App._strat.sig === sig) return App._strat.p;
  const p = runJob('strategy', {}, { onLog }).then(res => { if (res) res.sig = sig; App.results.strategy = res; return res; })
    .finally(() => { if (App._strat && App._strat.p === p) App._strat = null; });
  App._strat = { sig, p };
  return p;
}
function gauge(p, label, size = 108) {
  const r = size / 2 - 9, c = 2 * Math.PI * r, v = Math.max(0, Math.min(1, p || 0));
  const col = v >= .8 ? '#8fc77a' : v >= .55 ? '#e9c25b' : '#e06a5c';
  return `<div class="gauge" style="width:${size}px;height:${size}px"><svg viewBox="0 0 ${size} ${size}">
    <circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="rgba(140,200,205,.12)" stroke-width="9"/>
    <circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="${col}" stroke-width="9" stroke-linecap="round"
      stroke-dasharray="${c * v} ${c}" transform="rotate(-90 ${size / 2} ${size / 2})" style="filter:drop-shadow(0 0 6px ${col}66)"/></svg>
    <div class="gv"><b style="color:${col}">${v >= .995 ? '&gt;99' : v > 0 && v < .01 ? '&lt;1' : Math.round(v * 100)}%</b><span>${esc(label)}</span></div></div>`;
}

/* ---------------- shared components ---------------- */
const rcVar = r => `--rc: var(--r${r || 'None'}, var(--muted))`;
const imgFail = `onerror="this.onerror=null;this.style.opacity=0"`;

function cardTile(c, o = {}) {
  if (!c) return '';
  const cost = c.cost === null || c.cost === undefined ? '' : `<div class="cost">${esc(c.cost)}</div>`;
  const gain = o.gain !== undefined ? `<div class="gain ${o.gain >= 0 ? 'pos' : 'neg'}">${sgn(o.gain)}</div>` : '';
  const qty = o.qty > 1 ? `<span class="chip qty">×${o.qty}</span>` : '';
  return `<div class="gcard type-${esc(c.type)} ${o.cls || ''}" style="${rcVar(c.rarity)}" data-tip="${esc(c.id)}|${c.upg ? 1 : 0}" data-item="${esc(c.id)}|${c.upg ? 1 : 0}">
    <div class="rarline"></div>
    <div class="art"><img loading="lazy" src="${c.img || ''}" ${imgFail}>${cost}${gain || qty}<div class="name ${c.upg ? 'up' : ''}">${esc(c.name)}</div></div>
    <div class="meta"><span class="ty">${esc(c.type || '')}</span>·<span class="rar">${esc(c.rarity || '')}</span>${c.ench ? `· <span class="chip violet" style="padding:0 7px">${esc(c.ench)}</span>` : ''}${patchFlag(c)}</div>
    <div class="txt">${esc(c.text || '')}${o.extra || ''}</div></div>`;
}

/* changed in the latest game update in a way the simulator may not follow yet */
const patchFlag = it => it && it.patch ? `<a class="patchflag" href="#/patch" title="${esc(it.patch)}">${icon('alert')}patched</a>` : '';

function relicIcon(r, o = {}) {
  if (!r) return `<div class="ritem empty ${o.size || ''}">${icon('plus')}</div>`;
  const cls = ['ritem', o.size || '', o.pick ? 'pick' : '', o.on ? 'on' : '', o.chosen ? 'chosen' : ''].join(' ');
  return `<div class="${cls}" style="${rcVar(r.rarity)}" data-tip="${esc(r.id)}" ${o.pick ? `data-pick="${esc(r.id)}"` : `data-item="${esc(r.id)}"`}>
    <img loading="lazy" src="${r.img || ''}" onerror="this.outerHTML='<span class=fallback>${esc((r.name || '?')[0])}</span>'">
    <span class="check">${icon('check')}</span></div>`;
}

function iconName(it, sub = '') {
  const isCard = (it.id || '').startsWith('CARD.');
  return `<div class="icon-name" data-tip="${esc(it.id)}|${it.upg ? 1 : 0}" style="${rcVar(it.rarity)}">
    <img class="${isCard ? 'c' : 't'}" loading="lazy" src="${it.img || ''}" ${imgFail}>
    <div style="min-width:0"><div class="nm">${esc(it.name)}${patchFlag(it)}</div>${sub ? `<div class="sb">${sub}</div>` : ''}</div></div>`;
}

function vbar(v, max, o = {}) {
  max = Math.max(max || 1, 0.0001);
  const w = Math.min(50, Math.abs(v) / max * 50) * (o.one ? 2 : 1);
  return `<div class="vbar ${o.one ? 'one' : ''}"><div class="track"><i class="${v >= 0 ? 'p' : 'n'}" style="width:${w}%"></i></div><b class="${v >= 0 ? 'pos' : 'neg'}">${o.text ?? sgn(v, o.d ?? 1)}</b></div>`;
}

function stat(ic, color, v, label) {
  return `<div class="stat"><div class="ic ${color}">${icon(ic)}</div><div><div class="v">${v}</div><div class="l">${esc(label)}</div></div></div>`;
}

function emptyState(ic, title, text, actions = '') {
  return `<div class="empty-state">${ic === 'spire' ? spireArt() : icon(ic)}<h3>${esc(title)}</h3><p>${text}</p>${actions}</div>`;
}

function errorBox(e) {
  return `<div class="callout warn">${icon('alert')}<div><b>Something went wrong.</b><br>${esc(e.message || e)}</div></div>`;
}

function noRun() {
  const r = App.run;
  if (!r) return emptyState('hourglass', 'Loading…', 'Reading your game data.');
  return emptyState('spire', 'No run in progress', esc(r.message || 'Start or continue a run in Slay the Spire 2. This page fills in by itself as soon as the game saves.'));
}

function panel(title, ic, body, o = {}) {
  return `<div class="panel ${o.cls || ''}" ${o.id ? `id="${o.id}"` : ''}><div class="panel-h"><h3>${icon(ic)}${esc(title)}</h3>${o.sub ? `<span class="sub">${o.sub}</span>` : ''}<div class="actions">${o.actions || ''}</div></div>${body}</div>`;
}

function seg(name, opts, cur) {
  return `<div class="seg" data-seg="${name}">` + opts.map(([v, l]) => `<button data-v="${esc(v)}" class="${v === cur ? 'on' : ''}">${l}</button>`).join('') + `</div>`;
}
function onSeg(root, name, fn) {
  const s = $(`[data-seg="${name}"]`, root);
  if (!s) return;
  s.addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return;
    $$('button', s).forEach(x => x.classList.toggle('on', x === b)); fn(b.dataset.v);
  });
}

function toggle(id, label, on) {
  return `<label class="toggle"><input type="checkbox" id="${id}" ${on ? 'checked' : ''}><span class="t"></span>${esc(label)}</label>`;
}

function toast(msg, kind = 'info') {
  const el = document.createElement('div');
  el.className = 'toast ' + kind;
  el.innerHTML = icon(kind === 'ok' ? 'check' : kind === 'err' ? 'alert' : 'info') + `<div>${esc(msg)}</div>`;
  $('#toasts').appendChild(el);
  setTimeout(() => { el.style.transition = 'opacity .3s'; el.style.opacity = 0; setTimeout(() => el.remove(), 300); }, kind === 'err' ? 7000 : 3500);
}

/* ---------------- search scoring ---------------- */
function score(name, q) {
  name = name.toLowerCase(); q = q.toLowerCase().trim();
  if (!q) return 0;
  if (name === q) return 100;
  if (name.startsWith(q)) return 80 - name.length * 0.1;
  const words = name.split(/[\s'\-]+/);
  if (words.some(w => w.startsWith(q))) return 60 - name.length * 0.1;
  const i = name.indexOf(q);
  if (i >= 0) return 40 - i;
  let j = 0;
  for (const ch of name) if (ch === q[j]) j++;
  return j === q.length ? 15 - name.length * 0.05 : -1;
}
function highlight(name, q) {
  const i = name.toLowerCase().indexOf(q.toLowerCase().trim());
  if (!q || i < 0) return esc(name);
  return esc(name.slice(0, i)) + '<mark>' + esc(name.slice(i, i + q.trim().length)) + '</mark>' + esc(name.slice(i + q.trim().length));
}
function searchItems(q, filter) {
  const ql = q.toLowerCase().trim();
  return App.catalog.filter(filter || (() => true))
    .map(it => { let s = score(it.name, q); if (s < 0 && ql.length >= 3 && (it.text || '').toLowerCase().includes(ql)) s = 5; return [s, it]; })
    .filter(x => x[0] >= 0)
    .sort((a, b) => b[0] - a[0]).slice(0, 40).map(x => x[1]);
}
const kindLabel = it => it.kind === 'card' ? `${it.rarity} ${it.type}${it.cost !== null && it.cost !== undefined ? ' · ' + it.cost + '⚡' : ''}` : `${it.rarity || ''} ${it.kind}`;

/* picker: autocomplete input that offers catalog items */
function picker(el, o = {}) {
  el.classList.add('picker');
  el.innerHTML = `<div class="pi">${icon('search')}<input placeholder="${esc(o.placeholder || 'Type a name…')}" autocomplete="off" spellcheck="false"></div><div class="dd"></div>`;
  const inp = $('input', el), dd = $('.dd', el);
  let list = [], hl = 0;
  const filter = it => (!o.kinds || o.kinds.includes(it.kind)) && (!o.filter || o.filter(it));
  function draw() {
    const q = inp.value.replace(/\+$/, '');
    list = q.trim() ? searchItems(q, filter).slice(0, 12) : [];
    hl = Math.min(hl, Math.max(0, list.length - 1));
    dd.innerHTML = list.length ? list.map((it, i) =>
      `<div class="opt-i ${i === hl ? 'hl' : ''}" data-i="${i}" style="${rcVar(it.rarity)}">
        <img class="${it.kind === 'card' ? 'c' : ''}" src="${it.img || ''}" ${imgFail}>
        <div style="min-width:0"><div class="nm">${highlight(it.name, q)}</div><div class="sb"><span style="color:var(--rc)">${esc(kindLabel(it))}</span> · ${esc(it.text || '')}</div></div></div>`).join('')
      : (q.trim() ? `<div class="empty">No match for “${esc(q)}”</div>` : '');
    el.classList.toggle('open', !!q.trim());
  }
  function pick(i) {
    const it = list[i]; if (!it) return;
    const upg = inp.value.trim().endsWith('+');
    inp.value = ''; el.classList.remove('open');
    o.onPick && o.onPick(it, upg);
  }
  inp.addEventListener('input', () => { hl = 0; draw(); });
  inp.addEventListener('keydown', e => {
    if (e.key === 'ArrowDown') { hl = Math.min(hl + 1, list.length - 1); draw(); e.preventDefault(); }
    else if (e.key === 'ArrowUp') { hl = Math.max(hl - 1, 0); draw(); e.preventDefault(); }
    else if (e.key === 'Enter') { pick(hl); e.preventDefault(); }
    else if (e.key === 'Escape') { inp.value = ''; el.classList.remove('open'); }
  });
  inp.addEventListener('blur', () => setTimeout(() => el.classList.remove('open'), 150));
  inp.addEventListener('focus', draw);
  dd.addEventListener('mousedown', e => { const r = e.target.closest('.opt-i'); if (r) { e.preventDefault(); pick(+r.dataset.i); } });
  return { focus: () => inp.focus(), input: inp };
}

/* ---------------- tooltip + detail ---------------- */
function itemFor(key) {
  if (!key) return null;
  const [id, up] = key.split('|');
  const it = App.byId[id];
  if (!it) return null;
  if (up === '1' && it.kind === 'card') return { ...it, name: it.name.endsWith('+') ? it.name : it.name + '+', text: it.upg_text || it.text, upg: true };
  return it;
}
document.addEventListener('mouseover', e => {
  const t = e.target.closest('[data-tip]');
  const tip = $('#tip');
  if (!t) { tip.classList.remove('on'); return; }
  const it = itemFor(t.dataset.tip);
  if (!it) { tip.classList.remove('on'); return; }
  tip.style.cssText = rcVar(it.rarity);
  tip.innerHTML = `<span class="r">${esc(kindLabel(it))}</span><b>${esc(it.name)}</b><p>${esc(it.text || '')}</p>`;
  const r = t.getBoundingClientRect();
  tip.classList.add('on');
  const w = tip.offsetWidth, h = tip.offsetHeight;
  let x = r.left + r.width / 2 - w / 2, y = r.top - h - 10;
  if (y < 8) y = r.bottom + 10;
  tip.style.left = Math.max(8, Math.min(innerWidth - w - 8, x)) + 'px';
  tip.style.top = y + 'px';
});
document.addEventListener('click', e => {
  const t = e.target.closest('[data-item]');
  if (t && !e.target.closest('button,input,.radio')) openDetail(t.dataset.item);
});

function tierOf(id) {
  for (const t of Object.values(App.tiers)) {
    for (const [sec, rows] of Object.entries(t.sections || {})) {
      const r = rows.find(x => x.id === id);
      if (r) return { tier: r.tier, sec, asc: t.asc };
    }
  }
  return null;
}

function openDetail(key) {
  const it = itemFor(key);
  if (!it) return;
  const card = it.kind === 'card';
  const tr = tierOf(it.id);
  $('#detail').innerHTML = `<div class="detail" style="${rcVar(it.rarity)}">
    <img class="dimg ${card ? '' : 'icon'}" src="${it.img || ''}" ${imgFail}>
    <div>
      <div class="row" style="gap:8px;margin-bottom:8px">
        <span class="chip" style="color:var(--rc);border-color:var(--rc)">${esc(it.rarity || '')}</span>
        <span class="chip">${esc(card ? it.type : it.kind)}</span>
        ${card && it.cost !== null ? `<span class="chip cyan">${icon('zap')}${esc(it.cost)} energy</span>` : ''}
        ${tr ? `<span class="chip t${tr.tier}" style="background:var(--tc);color:#0c1519;border:0">Tier ${tr.tier} · A${tr.asc}</span>` : ''}
      </div>
      <h2>${esc(it.name)}</h2>
      <p class="muted" style="font-size:14.5px">${esc(it.text || '')}</p>
      ${card && it.upg_text && !it.upg ? `<div class="mt-s"><span class="chip green">${icon('arrowup')}Upgraded</span><p class="muted">${esc(it.upg_text)}</p></div>` : ''}
      ${card && it.keywords && it.keywords.length ? `<div class="row mt-s">${it.keywords.map(k => `<span class="chip violet">${esc(k)}</span>`).join('')}</div>` : ''}
      <div class="row mt"><button class="btn sm" onclick="copyText('${esc(it.id)}')">${icon('copy')}Copy id</button>
      <button class="btn sm ghost" onclick="closeModals()">Close</button></div>
    </div></div>`;
  $('#detailBg').classList.add('open');
}
function closeModals() { $('#detailBg').classList.remove('open'); $('#paletteBg').classList.remove('open'); }
$('#detailBg').addEventListener('click', e => { if (e.target.id === 'detailBg') closeModals(); });

/* ---------------- command palette (Ctrl+K) ---------------- */
let palFilter = 'all', palHl = 0, palList = [];
function openPalette() {
  $('#paletteBg').classList.add('open');
  $('#palInput').value = ''; drawPalette(); $('#palInput').focus();
}
function drawPalette() {
  const q = $('#palInput').value;
  $('#palFilters').innerHTML = [['all', 'All'], ['card', 'Cards'], ['relic', 'Relics'], ['potion', 'Potions']]
    .map(([v, l]) => `<span class="chip click ${palFilter === v ? 'on' : ''}" data-f="${v}">${l}</span>`).join('') +
    `<span class="dim small" style="margin-left:auto">↑↓ to move · Enter to open</span>`;
  palList = q.trim() ? searchItems(q, it => palFilter === 'all' || it.kind === palFilter).slice(0, 30) : [];
  palHl = Math.min(palHl, Math.max(0, palList.length - 1));
  $('#palRes').innerHTML = palList.length ? `<div class="dd" style="display:block;position:static;box-shadow:none;border:0;background:transparent;max-height:none">` +
    palList.map((it, i) => `<div class="opt-i ${i === palHl ? 'hl' : ''}" data-i="${i}" style="${rcVar(it.rarity)}">
      <img class="${it.kind === 'card' ? 'c' : ''}" src="${it.img || ''}" ${imgFail}>
      <div style="min-width:0"><div class="nm">${highlight(it.name, q)}</div><div class="sb"><span style="color:var(--rc)">${esc(kindLabel(it))}</span> · ${esc(it.text || '')}</div></div></div>`).join('') + `</div>`
    : `<div class="empty-state" style="padding:26px">${q.trim() ? 'No matches' : `Type to search ${App.catalog.length} cards, relics and potions from your game.`}</div>`;
}
$('#palInput').addEventListener('input', () => { palHl = 0; drawPalette(); });
$('#palInput').addEventListener('keydown', e => {
  if (e.key === 'ArrowDown') { palHl = Math.min(palHl + 1, palList.length - 1); drawPalette(); e.preventDefault(); }
  if (e.key === 'ArrowUp') { palHl = Math.max(palHl - 1, 0); drawPalette(); e.preventDefault(); }
  if (e.key === 'Enter' && palList[palHl]) { closeModals(); openDetail(palList[palHl].id + '|0'); }
});
$('#palFilters').addEventListener('click', e => { const f = e.target.closest('[data-f]'); if (f) { palFilter = f.dataset.f; drawPalette(); $('#palInput').focus(); } });
$('#palRes').addEventListener('click', e => { const r = e.target.closest('.opt-i'); if (r) { closeModals(); openDetail(palList[+r.dataset.i].id + '|0'); } });
$('#paletteBg').addEventListener('click', e => { if (e.target.id === 'paletteBg') closeModals(); });

/* ---------------- JSON drawer ---------------- */
function jsonHtml(o) {
  const s = JSON.stringify(o, null, 2) ?? 'null';
  return esc(s).replace(/(&quot;(?:[^&]|&(?!quot;))*?&quot;)(\s*:)?|\b(true|false)\b|\bnull\b|-?\d+(?:\.\d+)?(?:e[+-]?\d+)?/g, (m, str, colon, bool) => {
    if (str) return colon ? `<span class="j-k">${str}</span>${colon}` : `<span class="j-s">${str}</span>`;
    if (bool) return `<span class="j-b">${m}</span>`;
    if (m === 'null') return `<span class="j-z">${m}</span>`;
    return `<span class="j-n">${m}</span>`;
  });
}
function currentJSON() {
  return { page: App.page && App.page.id, exported: new Date().toISOString(), app: 'Spire Companion',
           run: App.page && App.page.id === 'overview' ? undefined : (App.run && App.run.found ? { character: App.run.character, asc: App.run.asc, act: App.run.act, hp: App.run.hp, max_hp: App.run.max_hp, gold: App.run.gold } : null),
           data: App.pageData };
}
function openJSON() {
  closeModals();
  $('#drawerTitle').innerHTML = icon('code') + ' ' + esc((App.page && App.page.title) || '') + ' · JSON';
  const o = currentJSON();
  $('#drawerBody').innerHTML = jsonHtml(o);
  $('#dCopyText').style.display = App.pageText ? '' : 'none';
  $('#drawer').classList.add('open'); $('#drawerBg').classList.add('open');
}
function closeJSON() { $('#drawer').classList.remove('open'); $('#drawerBg').classList.remove('open'); }
function copyText(t) { navigator.clipboard.writeText(t).then(() => toast('Copied to clipboard', 'ok')); }
function download(name, text, type = 'application/json') {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([text], { type }));
  a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}

/* ---------------- boot ---------------- */
function boot() {
  $('#logo').innerHTML = icon('logo');
  $('#collapseBtn').innerHTML = icon('menu');
  $('#searchBtn').innerHTML = icon('search') + '<span>Search cards, relics, potions</span><kbd>Ctrl K</kbd>';
  $('#jsonBtn').innerHTML = icon('code') + 'JSON';
  $('#setBtn').innerHTML = icon('sliders');
  $('#setBtn').onclick = () => { location.hash = '#/settings'; };
  $('#palIcon').innerHTML = icon('search');
  $('#dCopy').innerHTML = icon('copy') + 'Copy JSON';
  $('#dCopyText').innerHTML = icon('copy') + 'Copy text';
  $('#dDownload').innerHTML = icon('download') + 'Download';
  $('#dClose').innerHTML = icon('x');
  if (App.settings.collapsed) $('#app').classList.add('collapsed');
  $('#collapseBtn').onclick = () => { $('#app').classList.toggle('collapsed'); App.settings.collapsed = $('#app').classList.contains('collapsed'); App.save(); };
  $('#searchBtn').onclick = openPalette;
  $('#jsonBtn').onclick = openJSON;
  $('#drawerBg').onclick = closeJSON; $('#dClose').onclick = closeJSON;
  $('#dCopy').onclick = () => copyText(JSON.stringify(currentJSON(), null, 2));
  $('#dCopyText').onclick = () => copyText(App.pageText);
  $('#dDownload').onclick = () => download(`spire-${App.pageName}-${new Date().toISOString().slice(0, 16).replace(/[:T]/g, '-')}.json`, JSON.stringify(currentJSON(), null, 2));
  document.addEventListener('keydown', e => {
    const typing = /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName);
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); openPalette(); }
    else if (e.key === 'Escape') { closeModals(); closeJSON(); }
    else if (!typing && e.key === '/') { e.preventDefault(); openPalette(); }
    else if (!typing && e.key.toLowerCase() === 'j' && !e.ctrlKey) { $('#drawer').classList.contains('open') ? closeJSON() : openJSON(); }
    else if (!typing && /^[1-8]$/.test(e.key) && !e.ctrlKey && !e.altKey) { const p = App.pages[+e.key - 1]; if (p) location.hash = '#/' + p.id; }
  });
  buildNav();
  window.addEventListener('hashchange', route);
  poll().then(() => {});
  const wait = () => App.run ? route() : setTimeout(wait, 150);
  wait();
}
window.addEventListener('DOMContentLoaded', boot);

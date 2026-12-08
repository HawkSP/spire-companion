/* Spire Companion - pages */
const PRICES = { card: { Common: 50, Uncommon: 75, Rare: 150 }, relic: { Common: 175, Uncommon: 225, Rare: 275, Shop: 200 },
                 potion: { Common: 50, Uncommon: 75, Rare: 100 } };
const ROOM_NAMES = { monster: 'Fight', elite: 'Elite', unknown: 'Unknown (?)', rest_site: 'Rest site', shop: 'Shop', treasure: 'Treasure', boss: 'Boss', ancient: 'Ancient' };
const PATH_COLORS = ['#e9c25b', '#63d2dc', '#f0b765'];
const charPool = it => it.kind === 'card' && (it.pool === (App.run && App.run.char) || it.pool === 'colorless');
const rewardRarity = it => ['Common', 'Uncommon', 'Rare'].includes(it.rarity);
const deckKind = () => 'standard ' + ((App.run && App.run.character) || 'character').replace(/^The /, '') + ' decks';

/* ---------------- interactive act map ---------------- */
function drawMap(m, o = {}) {
  if (!m) return emptyState('map', 'No map yet', 'The act map appears once you are on the map screen.');
  const W = m.width || 7, H = m.height, dx = 76, dy = 58, pad = 44;
  const w = pad * 2 + (W - 1) * dx, h = pad * 2 + (H + 1) * dy;
  const by = {}; m.nodes.forEach(n => by[n.key] = n);
  const P = n => [pad + n.col * dx, pad + (H - n.row + 1) * dy];
  const boss = [w / 2, pad - 6];
  const cur = m.nodes.find(n => n.current);
  // nodes still reachable from where you are
  const reach = new Set();
  const stack = cur ? [cur.key] : (m.start_children || []).slice();
  while (stack.length) { const k = stack.pop(); if (reach.has(k) || !by[k]) continue; reach.add(k); by[k].children.forEach(c => stack.push(c)); }
  let edges = '';
  m.nodes.forEach(n => {
    const [x1, y1] = P(n);
    const kids = n.children.length ? n.children : (n.row === H ? ['BOSS'] : []);
    kids.forEach(c => {
      const t = c === 'BOSS' ? null : by[c];
      const [x2, y2] = t ? P(t) : boss;
      const walked = n.visited && t && t.visited;
      const live = reach.has(n.key) || (cur && n.key === cur.key);
      edges += `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${walked ? '#f0b765' : 'rgba(140,200,205,' + (live ? .28 : .1) + ')'}" stroke-width="${walked ? 3 : 2}" ${walked ? '' : 'stroke-dasharray="4 5"'}/>`;
    });
  });
  let paths = '';
  (o.paths || []).forEach((p, i) => {
    const pts = (cur ? [cur.key] : []).concat(p.keys).map(k => by[k]).filter(Boolean).map(P);
    if (p.keys.length && by[p.keys[p.keys.length - 1]] && by[p.keys[p.keys.length - 1]].row === H) pts.push(boss);
    paths += `<polyline points="${pts.map(q => q.join(',')).join(' ')}" fill="none" stroke="${p.color}" stroke-width="${p.width || 5}" stroke-linecap="round" stroke-linejoin="round" opacity="${p.opacity ?? .9}" filter="url(#glow)"/>`;
  });
  if (o.flow) {             // strategy flow: how often the best strategy walks each edge
    const curK = cur ? cur.key : null;
    o.flow.edges.forEach(e => {
      const a = e.a ? by[e.a] : (curK ? by[curK] : null), b = by[e.b];
      if (!b || e.share < 0.01) return;
      const [x2, y2] = P(b);
      const [x1, y1] = a ? P(a) : [x2, y2 + dy];
      paths += `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="#e9c25b" stroke-width="${2 + 9 * e.share}" stroke-linecap="round" opacity="${.25 + .7 * e.share}" filter="url(#glow)"/>`;
    });
    const top = m.nodes.filter(n => n.row === H && (o.flow.nodes[n.key] || 0) > 0.01);
    top.forEach(n => { const [x1, y1] = P(n); paths += `<line x1="${x1}" y1="${y1}" x2="${boss[0]}" y2="${boss[1] + 8}" stroke="#e9c25b" stroke-width="${2 + 9 * o.flow.nodes[n.key]}" opacity="${.25 + .7 * o.flow.nodes[n.key]}" stroke-linecap="round" filter="url(#glow)"/>`; });
  }
  let nodes = '';
  m.nodes.forEach(n => {
    const [x, y] = P(n);
    const dim = cur && !reach.has(n.key) && !n.visited && !n.current;
    const ring = n.current ? `<circle cx="${x}" cy="${y}" r="27" fill="none" stroke="#63d2dc" stroke-width="2.5" class="pulse-ring"/>`
      : n.next ? `<circle cx="${x}" cy="${y}" r="26" fill="none" stroke="#f0b765" stroke-width="2" stroke-dasharray="5 4" class="pulse-ring"/>` : '';
    const fill = n.current ? 'rgba(99,210,220,.25)' : n.visited ? 'rgba(217,139,58,.30)' : '#1a2f36';
    const stroke = n.current ? '#63d2dc' : n.visited ? '#d98b3a' : n.next ? '#f0b765' : 'rgba(140,200,205,.25)';
    nodes += `<g class="map-node" data-key="${n.key}" opacity="${dim ? .32 : 1}">${ring}
      <circle cx="${x}" cy="${y}" r="20" fill="${fill}" stroke="${stroke}" stroke-width="2"/>
      <image href="/img/room/${n.icon}" x="${x - 15}" y="${y - 15}" width="30" height="30"/>
      ${o.flow && (o.flow.nodes[n.key] || 0) >= 0.05 ? `<text x="${n.col >= W - 2 ? x - 22 : x + 22}" y="${y - 14}" text-anchor="${n.col >= W - 2 ? 'end' : 'start'}" class="flowpct">${Math.round(o.flow.nodes[n.key] * 100)}%</text>` : ''}
      ${o.marks && o.marks[n.key] ? `<circle cx="${x - 19}" cy="${y - 17}" r="8" fill="${o.marks[n.key].color}" stroke="#0c1519" stroke-width="2"/><text x="${x - 19}" y="${y - 13.5}" text-anchor="middle" class="markt">${o.marks[n.key].t}</text>` : ''}
      <title>${n.id} · ${ROOM_NAMES[n.type] || n.type}${n.current ? ' (you are here)' : n.next ? ' (you can go here)' : ''}</title></g>`;
  });
  const bossImg = (App.run && App.run.boss && App.run.boss.img) || '/img/room/monster';
  return `<div class="map-wrap" style="max-height:${o.maxh || 760}px"><svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">
    <defs><filter id="glow" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="3" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
    <clipPath id="bossclip"><circle cx="${boss[0]}" cy="${boss[1] + 8}" r="30"/></clipPath></defs>
    ${edges}${paths}${nodes}
    <circle cx="${boss[0]}" cy="${boss[1] + 8}" r="32" fill="#3a1420" stroke="#e06a5c" stroke-width="2.5"/>
    <image href="${bossImg}" x="${boss[0] - 30}" y="${boss[1] - 22}" width="60" height="60" clip-path="url(#bossclip)"/>
    </svg></div>`;
}
function mapLegend() {
  return `<div class="map-legend mt-s">${['monster', 'elite', 'event', 'rest_site', 'shop', 'treasure'].map(k =>
    `<span><img src="/img/room/${k}">${ROOM_NAMES[k === 'event' ? 'unknown' : k]}</span>`).join('')}
    <span><svg width="18" height="18"><circle cx="9" cy="9" r="7" fill="none" stroke="#63d2dc" stroke-width="2"/></svg>You</span>
    <span><svg width="18" height="18"><circle cx="9" cy="9" r="7" fill="none" stroke="#f0b765" stroke-width="2" stroke-dasharray="3 3"/></svg>Next options</span></div>`;
}

/* deep links: #/page?key=value&go=1 - fill a page and start its simulation (shareable, and used for screenshots) */
const hashQ = () => new URLSearchParams(location.hash.split('?')[1] || '');
async function catalogReady() { for (let i = 0; i < 100 && !App.catalog.length; i++) await sleep(100); }

/* ================= OVERVIEW ================= */
definePage({
  id: 'overview', title: 'Overview', group: 'YOUR RUN', icon: 'home', sub: 'Your run at a glance. It updates as you play.',
  async render(el) {
    const r = App.run;
    if (!r || !r.found) { el.innerHTML = noRun(); setPageData(r); return; }
    el.innerHTML = `${patchNotice()}<div class="grid">${heroRun(r)}</div><div id="ovBody">${working('Reading the guide…', 'gl')}</div>`;
    const pd = $('#patchSeen', el);
    if (pd) pd.onclick = async () => { await API.post('patch/seen', {}); if (App.status && App.status.patch) App.status.patch.seen = true; $('#patchNote', el).remove(); };
    let guide = { sections: [] };
    try { guide = await API.get('guide'); } catch (e) { }
    const rt = App.results.routes;
    const best = rt && rt.rows && rt.rows[0];
    const relics = r.relics.map(x => relicIcon(x)).join('');
    const pots = Array.from({ length: Math.max(r.potion_slots, r.potions.length) }, (_, i) => relicIcon(r.potions[i] || null)).join('');
    $('#ovBody', el).innerHTML = `
      <div class="stats mt">
        ${stat('heart', 'red', `${r.hp}<span class="dim" style="font-size:14px">/${r.max_hp}</span>`, 'Health')}
        ${stat('coins', 'gold', r.gold, 'Gold')}
        ${stat('zap', 'cyan', r.energy, 'Energy')}
        ${stat('orb', 'blue', r.orb_slots, 'Orb slots')}
        ${stat('layers', 'violet', r.deck.length, 'Cards in deck')}
        ${stat('scissors', 'green', r.removal_price, 'Card removal')}
      </div>
      <div class="grid g-side mt">
        ${(() => { const sg = App.results.strategy && App.results.strategy.sig === runSig() ? App.results.strategy : null;
          return panel('Act map', 'map', drawMap(r.map, sg ? { flow: sg.flow } : { paths: best ? [{ keys: best.path, color: PATH_COLORS[0] }] : [] }) + mapLegend(),
          { sub: sg ? `Gold lines show the best plan; thicker ones are taken more often · ${pctP(sg.p_win)} chance to beat the boss` : best ? `Gold line: the best simulated route (${pct(best.p_win)} chance to beat the boss)` : 'Working out the best route…',
            actions: `<a class="btn sm" href="#/routes">${icon('route')}Routes</a>` }); })()}
        <div class="col">
          ${panel('Next move', 'target', `<div id="ovNext">${nextMoveHtml()}</div>`, { actions: `<a class="btn sm" href="#/routes">${icon('route')}Strategy</a>` })}
          <div id="ovLearn"></div>
          ${panel('This act', 'skull', `<div class="thisact">
            <div class="row nowrap"><img src="${r.boss.img}" class="bossimg" ${imgFail}>
              <div style="min-width:0"><div class="dim small" style="font-weight:700;letter-spacing:.8px">BOSS</div><div style="font:800 18px var(--font-d)">${esc(r.boss.name)}</div>
              ${r.second_boss ? `<div class="chip red" style="margin-top:4px">+ ${esc(r.second_boss.name)}</div>` : `<div class="muted small">Act ${r.act} · ${esc(r.act_name)}</div>`}</div></div>
            ${r.ancient ? `<div class="row nowrap ancrow"><img src="${r.ancient.img}" style="width:44px;height:44px;object-fit:contain" ${imgFail}>
              <div style="min-width:0"><div class="dim small" style="font-weight:700;letter-spacing:.8px">ANCIENT</div><b>${esc(r.ancient.name)}</b></div><div class="spacer"></div>
              ${r.ancient.pending ? `<a class="btn sm primary" href="#/events">${icon('sparkles')}Rank blessings</a>` : `<span class="chip green">${icon('check')}Taken</span>`}</div>` : ''}</div>`)}
          ${panel(`Relics · ${r.relics.length}`, 'gem', `<div class="items">${relics || '<span class="dim">None yet</span>'}</div>`)}
          ${panel(`Potions · ${r.potions.length}/${r.potion_slots}`, 'flask', `<div class="items">${pots}</div>`)}
          ${panel('Quick tools', 'wand', `<div class="col">
            <a class="btn" href="#/picker">${icon('target')}Pick a card reward</a>
            <a class="btn" href="#/events">${icon('sparkles')}Plan the next event</a>
            <a class="btn" href="#/shop">${icon('bag')}Plan a shop visit</a></div>`)}
        </div>
      </div>
      <div class="mt">${panel('Guide', 'book', guide.sections.map((s, i) =>
        `<details class="acc" ${i < 2 ? 'open' : ''}><summary>${icon('chev', 'chev')}${esc(s.title)}${s.sub ? `<span class="dim small" style="font-weight:500">${esc(s.sub)}</span>` : ''}<span class="dim small" style="margin-left:auto">${s.lines.length} lines</span></summary><div class="ab">${esc(s.lines.join('\n'))}</div></details>`).join('') || '<span class="dim">No guide yet.</span>',
        { sub: 'Notes on your deck, what it’s building towards, what to look for and what this ascension changes' })}</div>`;
    setPageData({ run: r, guide: guide.sections }, (r.text || '') + '\n\n' + (guide.text || ''), 'overview');
    API.get('insight').then(d => { const n = $('#ovLearn'); if (n && d.ready && d.useful && d.live) n.innerHTML = learnPanel(d); }).catch(() => {});
    const st = App.results.strategy;
    if ((!st || st.sig !== runSig()) && App.settings.autoStrategy !== false && r.map) {
      planStrategy().then(() => { if (App.page.id === 'overview' && $('#ovNext')) this.render(el); }).catch(() => {
        const n = $('#ovNext'); if (n) n.innerHTML = '<span class="dim small">Couldn’t plan the route. Open Routes to see why.</span>'; });
    }
  },
  onRun(el) { this.render(el); },
});

function patchNotice() {
  const p = App.status && App.status.patch;
  if (!p || p.seen) return '';
  const c = p.counts, total = Object.values(c).reduce((a, b) => a + b, 0), off = c.check + c.not_modelled, other = c.info + c.removed;
  return `<div class="callout ${off ? 'warn' : 'good'} mb" id="patchNote">${icon(off ? 'alert' : 'check')}<div style="flex:1">
    <b>Slay the Spire 2 updated${p.from ? ` from ${esc(p.from)}` : ''} to ${esc(p.to)}.</b> ${total} change${total === 1 ? '' : 's'} to cards, relics and potions:
    ${c.auto} picked up automatically${off ? `, <b>${off} may be simulated wrongly</b> until Spire Companion catches up (marked “patched”)` : ''}${other ? `, ${other} that don't affect the simulator` : ''}.</div>
    <a class="btn sm" href="#/patch">${icon('book')}What changed</a><button class="btn sm ghost" id="patchSeen">Got it</button></div>`;
}

function learnPanel(d) {
  const L = d.live;
  return panel('Your history says', 'history', `<div class="row nowrap" style="gap:16px">${gauge(L.p, 'clear act', 84)}
    <div class="col" style="gap:5px;min-width:0;flex:1">${L.parts.slice(0, 4).map(x => `<div class="row nowrap small" style="gap:8px">
      <span style="flex:1;min-width:0">${esc(x.name)} <span class="dim">${x.name === 'HP %' ? Math.round(x.value * 100) + '%' : typeof x.value === 'number' ? fmt(x.value, x.value % 1 ? 1 : 0) : ''}</span></span>
      <span class="${x.push >= 0 ? 'pos' : 'neg'}">${x.push >= 0 ? '▲' : '▼'}</span></div>`).join('')}</div></div>
    <div class="small dim mt-s">Based on ${d.runs} of your finished runs (${d.n} floors in all). Treat it as a second opinion: it only knows what the game’s history files record.</div>`,
    { sub: `act ${L.act}`, actions: `<a class="btn sm ghost" href="#/history?tab=habits">${icon('info')}Why</a>` });
}

function nextMoveHtml() {
  const s = App.results.strategy, r = App.run;
  if (!r || !r.map) return '<span class="dim small">Your next move shows up once you’re on the map.</span>';
  if (!s || s.sig !== runSig()) return `<div class="row nowrap" style="gap:12px"><div class="spin"></div><span class="dim small">Planning your route…</span></div>`;
  const b = s.best;
  const TN = { monster: 'Fight', elite: 'Elite', rest_site: 'Rest site', shop: 'Shop', treasure: 'Treasure', unknown: '? room' };
  const rule = s.rules.find(x => x.freq >= .3);
  return `<div class="nextmove">${gauge(s.p_win, 'boss win', 96)}<div style="min-width:0">
    <div class="dim small" style="font-weight:700;letter-spacing:.8px">GO TO</div>
    <div style="font:800 22px var(--font-d);display:flex;align-items:center;gap:8px"><img src="/img/room/${b.type === 'unknown' ? 'event' : b.type}" style="width:30px;height:30px" ${imgFail}>${esc(b.id)}<span class="dim" style="font-size:14px;font-weight:600">${esc(TN[b.type] || b.type)}</span></div>
    <div class="small muted">~${fmt(s.hp_at_boss, 0)} HP at the boss${s.options.length > 1 ? ` · next best ${esc(s.options[1].id)} ${pctP(s.options[1].p_win)}` : ''}</div>
    ${rule ? `<div class="small mt-s"><span class="chip cyan">${icon('sliders')}After ${esc(rule.at)}</span> ${rule.bands.map(x => `HP ${x.from}–${x.to} → ${esc(x.go)}`).join(' · ')}</div>` : ''}</div></div>`;
}

function heroRun(r) {
  const hpP = Math.round(r.hp / r.max_hp * 100);
  return `<div class="hero"><img class="art" src="/img/char/${r.char}" ${imgFail}>
    <div class="row" style="gap:8px"><span class="chip violet">${icon('flame')}Ascension ${r.asc}</span><span class="chip">${icon('map')}Act ${r.act} · ${esc(r.act_name)}</span>
    <span class="chip">${icon('flag')}Floor ${r.floor}</span><span class="chip">${icon('clock')}${r.minutes} min</span></div>
    <h2 style="margin-top:12px">${esc(r.character)}</h2>
    <div class="k">Seed ${esc(r.seed || '')}${r.map && r.map.nodes.find(n => n.current) ? ` · at room ${r.map.nodes.find(n => n.current).id}` : ' · at the start of the act'}</div>
    <div style="max-width:420px" class="mt-s"><div class="row small" style="justify-content:space-between"><span class="muted">Health</span><b class="num">${r.hp} / ${r.max_hp}</b></div>
    <div class="hpbar mt-s"><i style="width:${hpP}%"></i></div></div></div>`;
}

/* ================= DECK ================= */
definePage({
  id: 'deck', title: 'Deck', group: 'YOUR RUN', icon: 'layers', sub: 'Every card in your deck, and what the simulator says to add, upgrade or cut',
  state: { type: 'all', sort: 'type', group: true },
  async render(el) {
    const r = App.run;
    if (!r || !r.found) { el.innerHTML = noRun(); return; }
    const st = this.state;
    const d = r.deck;
    const cnt = t => d.filter(c => c.type === t).length;
    const costs = d.filter(c => typeof c.cost === 'number');
    const avg = costs.reduce((a, c) => a + c.cost, 0) / Math.max(1, costs.length);
    const upg = d.filter(c => c.upg).length;
    const types = [['Attack', '#e06a5c'], ['Skill', '#7fa8cf'], ['Power', '#e9c25b'], ['Curse', '#c084fc'], ['Status', '#a39a8c']];
    el.innerHTML = `
      <div class="stats">
        ${stat('layers', 'violet', d.length, 'Cards')}
        ${stat('zap', 'cyan', fmt(avg, 2), 'Average cost')}
        ${stat('sword', 'red', cnt('Attack'), 'Attacks')}
        ${stat('shield', 'blue', cnt('Skill'), 'Skills')}
        ${stat('star', 'gold', cnt('Power'), 'Powers')}
        ${stat('arrowup', 'green', upg, 'Upgraded')}
      </div>
      <div class="panel mt"><div class="distbar">${types.map(([t, c]) => `<i style="width:${cnt(t) / d.length * 100}%;background:${c}" title="${t}: ${cnt(t)}"></i>`).join('')}</div>
        <div class="map-legend mt-s">${types.filter(([t]) => cnt(t)).map(([t, c]) => `<span><i style="width:10px;height:10px;border-radius:3px;background:${c};display:inline-block"></i>${t} ${cnt(t)}</span>`).join('')}</div></div>
      <div class="grid g-side mt">
        <div class="panel"><div class="panel-h"><h3>${icon('layers')}Your deck</h3>
          <div class="actions">${seg('type', [['all', 'All'], ['Attack', 'Attacks'], ['Skill', 'Skills'], ['Power', 'Powers'], ['other', 'Other']], st.type)}
          ${seg('sort', [['type', 'Type'], ['cost', 'Cost'], ['name', 'A–Z'], ['rarity', 'Rarity']], st.sort)}
          ${toggle('grp', 'Stack copies', st.group)}</div></div>
          <div class="cards" id="deckGrid"></div></div>
        <div id="deckSim"></div>
      </div>`;
    const draw = () => {
      let cs = d.filter(c => st.type === 'all' || (st.type === 'other' ? !['Attack', 'Skill', 'Power'].includes(c.type) : c.type === st.type));
      const rk = { Basic: 0, Common: 1, Uncommon: 2, Rare: 3, Ancient: 4, Event: 5, Curse: 6 };
      const key = { type: c => c.type + c.name, cost: c => String(c.cost ?? 9).padStart(2, '0') + c.name, name: c => c.name, rarity: c => (9 - (rk[c.rarity] ?? 7)) + c.name }[st.sort];
      cs = [...cs].sort((a, b) => key(a).localeCompare(key(b)));
      let html = '';
      if (st.group) {
        const g = new Map();
        cs.forEach(c => { const k = c.id + c.upg + (c.ench || ''); g.set(k, [c, (g.get(k)?.[1] || 0) + 1]); });
        html = [...g.values()].map(([c, n]) => cardTile(c, { qty: n })).join('');
      } else html = cs.map(c => cardTile(c)).join('');
      $('#deckGrid', el).innerHTML = html || `<div class="dim">No cards of this type.</div>`;
    };
    onSeg(el, 'type', v => { st.type = v; draw(); });
    onSeg(el, 'sort', v => { st.sort = v; draw(); });
    $('#grp', el).onchange = e => { st.group = e.target.checked; draw(); };
    draw();
    this.drawSim(el);
  },
  drawSim(el) {
    const box = $('#deckSim', el);
    const res = App.results.deck;
    const btn = `<button class="btn primary" id="simDeck">${icon('play')}${res ? 'Simulate again' : 'Simulate my deck'}</button>`;
    setPageData({ deck: App.run.deck, simulation: res || null }, res ? res.text : '', 'deck');
    if (!res) {
      box.innerHTML = panel('Deck simulation', 'cpu', `<p class="muted">Plays your deck, with your relics and ascension, against this act's enemies thousands of times. Then it tries every
        removal, every upgrade and about 50 strong cards you could add. Expect a few minutes at the default depth.</p>${btn}`);
    } else {
      const mx = Math.max(...res.adds.map(x => Math.abs(x.gain)), ...res.removes.map(x => Math.abs(x.gain)), 1);
      box.innerHTML = `<div class="col">
        ${panel('Simulation', 'cpu', `<div class="row"><div><div class="dim small">Your deck loses per fight</div><div style="font:800 26px var(--font-d)" class="num">${fmt(res.base)} HP</div></div>
          ${res.steps.length ? `<div class="spacer"></div><div style="text-align:right"><div class="dim small">With the projected changes</div><div style="font:800 26px var(--font-d)" class="num pos">${fmt(res.proj)} HP</div></div>` : ''}</div>
          ${res.steps.length ? `<div class="callout good mt-s">${icon('wand')}<div><b>Projected deck:</b> ${esc(res.steps.join(', '))}</div></div>` : ''}<div class="mt-s">${btn}</div>`)}
        ${res.key_cards && res.key_cards.length ? panel('Your key cards', 'star', `<div class="col">${res.key_cards.map(c => `<div class="row nowrap">${iconName(c, esc(c.type))}<div class="spacer"></div>${vbar(c.worth, Math.max(...res.key_cards.map(k => k.worth), 1), { one: true, text: '+' + fmt(c.worth) + ' HP/fight' })}</div>`).join('')}</div>`,
          { sub: 'HP each card saves you per fight, which is what you’d lose without it' }) : ''}
        ${panel('Best cards to add', 'plus', `<div class="cards sm">${res.adds.slice(0, 8).map(c => cardTile(c, { gain: c.gain })).join('')}</div>
          <div class="col mt-s">${res.adds.slice(8, 18).map(c => `<div class="row nowrap">${iconName(c, esc(c.rarity))}<div class="spacer"></div>${vbar(c.gain, mx)}</div>`).join('')}</div>`, { sub: 'HP saved per fight' })}
        ${panel('Best upgrades', 'arrowup', `<div class="col">${res.upgrades.map(c => `<div class="row nowrap">${iconName(c)}<div class="spacer"></div>${vbar(c.gain, mx)}</div>`).join('') || '<span class="dim">Nothing to upgrade.</span>'}</div>`)}
        ${panel('Cut these', 'scissors', `<div class="col">${res.removes.map(c => `<div class="row nowrap">${iconName(c)}<div class="spacer"></div>${vbar(c.gain, mx)}</div>`).join('')}</div>`, { sub: 'a positive number means your deck is better without it' })}
        ${res.relics.length ? panel('What your relics are worth', 'gem', `<div class="col">${res.relics.map(x => `<div class="row nowrap">${iconName(x)}<div class="spacer"></div>${vbar(x.gain, mx)}</div>`).join('')}</div>`, { sub: 'HP per fight from their combat effects' }) : ''}
        <div class="footer-note">Differences smaller than about 1.5 HP per fight are just noise.</div></div>`;
    }
    if (hashQ().get('go') && !App.results.deck && !this._went) { this._went = true; setTimeout(() => $('#simDeck', el) && $('#simDeck', el).click(), 50); }
    $('#simDeck', el).onclick = async () => {
      box.innerHTML = working('Simulating your deck', 'dlog');
      try { await runJob('deck', {}, { onLog: logTo('dlog') }); toast('Deck simulation done', 'ok'); } catch (e) { }
      if (App.page.id === 'deck') this.drawSim(el);
    };
  },
  onRun(el) { this.render(el); },
});

/* ================= CARD PICKER ================= */
definePage({
  id: 'picker', title: 'Card Picker', group: 'YOUR RUN', icon: 'target', sub: 'Type in the cards you’re offered and see which one your deck wants',
  slots: [null, null, null], take: 1,
  async render(el) {
    const r = App.run;
    if (!r || !r.found) { el.innerHTML = noRun(); return; }
    const q = hashQ();
    if (q.get('cards') && !this._linked) {
      this._linked = true;
      await catalogReady();
      this.slots = q.get('cards').split(',').map(x => x.trim()).filter(Boolean).map(x => x.endsWith('+') ? itemFor(x.slice(0, -1) + '|1') : App.byId[x]).filter(Boolean);
      this.take = +(q.get('take') || 1);
    }
    const S = this.slots;
    const MAXS = 12;
    el.innerHTML = `
      <div class="callout">${icon('info')}<div>Type a card name in each slot. A few letters is enough; use <b>↑↓</b> and <b>Enter</b> to choose. Add <b>+</b> at the end for an upgraded card, then press <b>Rank for my deck</b>.</div></div>
      <div class="grid g3 mt" id="pslots"></div>
      <div class="row mt"><button class="btn primary" id="rank">${icon('target')}Rank for my deck</button>
        <button class="btn" id="addSlot">${icon('plus')}Add a slot</button><button class="btn ghost" id="clr">${icon('trash')}Clear</button>
        <div class="spacer"></div><span class="muted small">You can take</span>${seg('take', [['1', '1 card'], ['2', '2 cards'], ['3', '3 cards']], String(this.take))}</div>
      <div class="dim small mt-s" id="takeHint"></div>
      <div id="pres" class="mt"></div>`;
    const hint = () => { $('#takeHint', el).textContent = this.take > 1
      ? `Some events, like Room Full of Cheese, let you take more than one card. The best ${this.take} are also tested together, so you can see which cards work well as a ${this.take === 2 ? 'pair' : 'set'}. This takes about twice as long.`
      : 'Tested in your deck, with your relics and ascension. If you can take more than one card (Room Full of Cheese, for example), change “You can take”.'; };
    hint();
    onSeg(el, 'take', v => { this.take = +v; hint(); });
    const drawSlots = () => {
      $('#pslots', el).className = 'grid mt ' + (S.length > 6 ? 'g4' : 'g3');
      $('#pslots', el).innerHTML = S.map((c, i) => `<div class="panel flat" data-slot="${i}">
        <div class="panel-h"><h3>${icon('target')}Option ${i + 1}</h3><div class="actions">${c ? `<button class="btn sm ghost" data-up="${i}">${icon('arrowup')}${c.upg ? 'Upgraded' : 'Upgrade'}</button><button class="btn sm ghost icon" data-del="${i}">${icon('x')}</button>` : ''}</div></div>
        ${c ? cardTile(c, { cls: 'compact' }) : `<div class="ps"></div><div class="dim small mt-s">e.g. “glac”, “ball li”, “echo+”</div>`}</div>`).join('');
      $$('[data-slot]', el).forEach(p => {
        const i = +p.dataset.slot;
        const ps = $('.ps', p);
        if (ps) picker(ps, { kinds: ['card'], filter: it => charPool(it) && !['Basic', 'Curse'].includes(it.rarity), placeholder: 'Card name…',
          onPick: (it, upg) => { S[i] = upg ? itemFor(it.id + '|1') : it; if (!S.includes(null) && S.length < MAXS) S.push(null); drawSlots(); const nxt = $$('.ps input', el)[0]; nxt && nxt.focus(); } });
      });
      $$('[data-del]', el).forEach(b => b.onclick = () => { S[+b.dataset.del] = null; drawSlots(); });
      $$('[data-up]', el).forEach(b => b.onclick = () => { const i = +b.dataset.up; const c = S[i]; S[i] = c.upg ? App.byId[c.id] : itemFor(c.id + '|1'); drawSlots(); });
      const first = $('.ps input', el); first && first.focus();
    };
    drawSlots();
    $('#addSlot', el).onclick = () => { if (S.length < MAXS) { S.push(null); drawSlots(); } else toast(`Up to ${MAXS} cards`, 'info'); };
    $('#clr', el).onclick = () => { this.slots = [null, null, null]; App.results.offer = null; this.render(el); };
    $('#rank', el).onclick = async () => {
      const cards = S.filter(Boolean).map(c => ({ id: c.id, upg: !!c.upg }));
      if (!cards.length) return toast('Add at least one card first', 'info');
      if (this.take > cards.length) return toast(`Add at least ${this.take} cards to take ${this.take}`, 'info');
      $('#pres', el).innerHTML = working(this.take > 1 ? `Simulating each card, then the best ${this.take} together` : 'Simulating each card in your deck', 'plog');
      try { await runJob('offer', { cards, take: this.take }, { onLog: logTo('plog') }); } catch (e) { $('#pres', el).innerHTML = errorBox(e); return; }
      this.drawRes(el);
    };
    this.drawRes(el);
    if (q.get('go') && !App.results.offer && !this._went) { this._went = true; $('#rank', el).click(); }
  },
  drawRes(el) {
    const res = App.results.offer;
    setPageData({ offered: this.slots.filter(Boolean), result: res || null }, '', 'card-picker');
    if (!res) { $('#pres', el).innerHTML = ''; return; }
    const mx = Math.max(...res.rows.map(r => Math.abs(r.sim) + (r.noise || 0)), 1);
    const w = (res.weights || []).map(([a, x]) => `act ${a} ${Math.round(x * 100)}%`).join(' + ');
    const combo = res.take > 1 && res.combos && res.combos.length ? res.combos[0] : null;
    const names = cs => cs.map(c => c.name).join(' + ');
    const comboVerdict = combo ? (res.combo_verdict === 'take'
      ? `<div class="callout good">${icon('crown')}<div><b style="font-size:15px">Take ${esc(names(combo.cards))}</b> (${sgn(combo.sim)} HP/fight together)${res.combo_close ? `; ${res.combo_close} other pair${res.combo_close > 1 ? 's are' : ' is'} about as good (see below)` : ''}.</div></div>`
      : res.combo_verdict === 'close'
        ? `<div class="callout warn">${icon('info')}<div><b style="font-size:15px">${esc(names(combo.cards))}</b> are your best ${res.take}, but they only just beat taking nothing, and the gap is within the noise.</div></div>`
        : `<div class="callout warn">${icon('info')}<div><b style="font-size:15px">Least bad: ${esc(names(combo.cards))}</b>. You have to take ${res.take}, and none of them helps your deck much.</div></div>`) : '';
    const tbLine = tb => tb.rows.slice().sort((a, b) => b.p_win - a.p_win).map(r => `${esc(r.name)} ${fmt(r.p_win * 100, 0)}%`).join(', ');
    const tbTake = res.verdict === 'take' && res.tiebreak && res.tiebreak.pick && res.tiebreak.pick !== res.pick;
    const verdict = combo ? comboVerdict : res.verdict === 'take'
      ? `<div class="callout good">${icon('crown')}<div><b style="font-size:15px">Take ${esc(tbTake ? res.tiebreak.pick : res.pick)}</b>${tbTake
          ? `. It and ${esc(res.pick)} save about the same HP per fight, and it gives the better chance to beat this act's boss (${tbLine(res.tiebreak)})`
          : `${res.ties && res.ties.length ? `, though ${esc(res.ties.join(', '))} ${res.ties.length > 1 ? 'are' : 'is'} about as good` : ''}. It saves you the most HP per fight over the rest of this act and the next${res.tiebreak ? ` (boss win chance: ${tbLine(res.tiebreak)})` : ''}`}.</div></div>`
      : res.verdict === 'close' && res.tiebreak && res.tiebreak.pick
        ? `<div class="callout good">${icon('crown')}<div><b style="font-size:15px">${res.tiebreak.pick === 'Skip' ? 'Skip' : 'Take ' + esc(res.tiebreak.pick)}</b>. HP saved per fight can't separate the best options, so the tiebreak is your chance to beat this act's boss: ${tbLine(res.tiebreak)}.</div></div>`
      : res.verdict === 'close'
        ? `<div class="callout warn">${icon('info')}<div><b style="font-size:15px">Too close to call.</b> ${esc(res.pick)} is slightly ahead, but not by more than the noise${res.tiebreak ? `, and your chance to beat the boss is about the same either way (${tbLine(res.tiebreak)})` : ''}. Pick whatever fits your plan, or skip.</div></div>`
        : `<div class="callout warn">${icon('info')}<div><b style="font-size:15px">Skip.</b> None of these makes your deck better.</div></div>`;
    const actLine = c => (c.acts || []).map(a => `<span class="chip ${a.gain > 0.5 ? 'green' : a.gain < -0.5 ? 'red' : ''}">Act ${a.act}: ${sgn(a.gain)}${a.boss !== undefined ? ` · boss ${sgn(a.boss)}` : ''}</span>`).join('');
    const cmx = combo ? Math.max(...res.combos.map(r => Math.abs(r.sim) + (r.noise || 0)), 1) : 1;
    const combos = combo ? panel(`Best ${res.take} together`, 'layers', `<div class="col" style="gap:8px">${res.combos.slice(0, 10).map((r, i) => `
        <div class="row nowrap combo ${i === 0 ? 'top' : ''}"><span class="lrow" style="padding:0"><span class="n">${i + 1}</span></span>
          <div class="row nowrap" style="gap:6px;flex:1;min-width:0">${r.cards.map(c => mini(c, { on: i === 0 })).join('<span class="dim">+</span>')}</div>
          <div style="width:220px">${vbar(r.sim, cmx, { text: sgn(r.sim) })}</div><span class="dim small num" style="width:56px">± ${fmt(r.noise)}</span>
          <span class="chip ${r.together > 0.5 ? 'green' : r.together < -0.5 ? 'red' : ''}" title="How the pair does together compared with the two cards’ separate gains added up. Positive means they help each other" style="width:132px;justify-content:center">${r.together > 0.5 ? 'synergy ' : r.together < -0.5 ? 'overlap ' : 'together '}${sgn(r.together)}</span></div>`).join('')}</div>
        <div class="footer-note">Each combination is added to your deck together and tested like a single card (HP saved per fight). Only the ${res.combo_pool} best single cards are combined.
        “Synergy” means the pair does better together than their separate gains added up; “overlap” means they compete for the same job.</div>`, { cls: 'mt', sub: 'HP saved per fight with all of them in your deck' }) : '';
    $('#pres', el).innerHTML = verdict + combos + (combo ? `<h3 class="mt" style="font:650 15px var(--font-d);display:flex;gap:8px;align-items:center">${icon('target')}Each card on its own</h3>` : '') + `
      <div class="grid g3 mt">${res.rows.map(c => {
        const top = combo ? combo.cards.some(x => x.id === c.id && !!x.upg === !!c.upg) : c.name === res.pick && res.verdict === 'take';
        const tr = tierOf(c.id);
        return `<div class="panel ${top ? 'win' : 'flat'}">
        ${cardTile(c, { gain: c.sim, cls: 'compact' })}
        <div class="mt-s">${vbar(c.sim, mx, { text: sgn(c.sim) + ' HP/fight' })}</div>
        <div class="small dim" style="margin-top:4px">± ${fmt(c.noise)} noise</div>
        <div class="row mt-s" style="gap:6px">${actLine(c)}</div>
        <div class="row mt-s" style="gap:6px"><span class="chip violet">Rules score ${fmt(c.rules)}</span>${tr ? `<span class="chip t${tr.tier}" style="background:var(--tc);color:#0c1519;border:0" title="General tier list for ${esc(deckKind())}, not your deck">Tier ${tr.tier} overall</span>` : ''}</div>
        <ul class="small muted" style="padding-left:18px;margin:8px 0 0">${(c.why || []).map(x => `<li>${esc(x)}</li>`).join('')}</ul></div>`;
      }).join('')}</div>
      <div class="footer-note">Tested in your deck: HP saved per fight, weighted ${esc(w)}, because a card stays in your deck and scaling cards pay off
      most in later fights and bosses. ± is the measured noise. “Tier … overall” comes from the general tier list for ${esc(deckKind())},
      so your deck can disagree with it. The rules score is the guide’s rough rating of how well a card fits your deck.</div>`;
  },
});

/* ================= ROUTES ================= */
definePage({
  id: 'routes', title: 'Routes', group: 'PLAN AHEAD', icon: 'route', sub: 'The best move from every room at any HP, and every path played out with your deck',
  sel: 0, view: 'strategy',
  async render(el) {
    const r = App.run;
    if (!r || !r.found) { el.innerHTML = noRun(); return; }
    const res = App.results.routes;
    const strat = this.view === 'strategy';
    el.innerHTML = `<div class="row">${seg('rview', [['strategy', `${icon('target')}Strategy`], ['paths', `${icon('route')}Every path`]], this.view)}
      <button class="btn primary" id="go">${icon('play')}${strat ? (App.results.strategy ? 'Re-plan' : 'Plan my route') : res ? 'Simulate again' : 'Simulate routes'}</button>
      ${toggle('auto', 'Update automatically when I move on the map', App.settings.autoRoutes !== false)}
      <div class="spacer"></div><span class="dim small">${r.hp}/${r.max_hp} HP · ${r.gold} gold · ${r.potions.length} potions</span></div><div id="rbody" class="mt"></div>`;
    $('#auto', el).onchange = e => { App.settings.autoRoutes = e.target.checked; App.save(); };
    onSeg(el, 'rview', v => { this.view = v; this.render(el); });
    $('#go', el).onclick = () => strat ? this.plan(el) : this.run(el);
    if (strat) {
      if (!App.results.strategy || App.results.strategy.sig !== runSig()) return this.plan(el);
      return this.drawStrategy(el);
    }
    this.draw(el);
  },
  async plan(el) {
    $('#rbody', el).innerHTML = working('Simulating your upcoming fights, then working out the best route', 'slog');
    try { await planStrategy(logTo('slog')); } catch (e) { $('#rbody', el).innerHTML = errorBox(e); return; }
    if (App.page.id === 'routes' && this.view === 'strategy') this.drawStrategy(el);
  },
  drawStrategy(el) {
    const s = App.results.strategy, r = App.run;
    setPageData(s || null, s ? s.text : '', 'strategy');
    if (!s) { $('#rbody', el).innerHTML = panel('Act map', 'map', drawMap(r.map) + mapLegend()); return; }
    const TN = { monster: 'Fight', elite: 'Elite', rest_site: 'Rest site', shop: 'Shop', treasure: 'Treasure', unknown: '? room' };
    const keyOf = id => (r.map.nodes.find(n => n.id === id) || {}).key;
    const marks = {};
    s.rest_rules.forEach(x => { const k = keyOf(x.at); if (k) marks[k] = { color: '#8fc77a', t: 'R' }; });
    s.rules.forEach(x => { const k = keyOf(x.at); if (k) marks[k] = { color: '#63d2dc', t: '?' }; });
    const b = s.best;
    const kindCol = { normal: '', elite: 'gold', boss: 'red' };
    const mxl = Math.max(1, ...s.fights.map(f => f.avg_loss));
    const bandBar = rule => {
      const lo = rule.bands[0].from, hi = rule.bands[rule.bands.length - 1].to, span = Math.max(1, hi - lo + 1);
      const cols = ['#63d2dc', '#e9c25b', '#f0b765', '#8fc77a'], seen = {};
      return `<div class="bandbar">${rule.bands.map(x => { const c = seen[x.go] = seen[x.go] || cols[Object.keys(seen).length % cols.length];
        return `<i style="width:${(x.to - x.from + 1) / span * 100}%;background:${c}" title="HP ${x.from}-${x.to}: ${x.go}"></i>`; }).join('')}</div>
        <div class="col" style="gap:4px;margin-top:6px">${rule.bands.map(x => `<div class="row nowrap small"><span class="sw" style="background:${seen[x.go]}"></span>
          <b class="num" style="width:76px">HP ${x.from}–${x.to}</b><span>→ <b>${esc(x.go)}</b> <span class="dim">${esc(TN[x.type] || x.type)}</span></span></div>`).join('')}</div>`;
    };
    $('#rbody', el).innerHTML = `
      <div class="grid g2">
        <div class="hero" style="min-height:0"><div class="row nowrap" style="gap:22px">
          ${gauge(s.p_win, 'boss win')}
          <div><div class="dim small" style="letter-spacing:1px;font-weight:700">NEXT ROOM</div>
          <h2 style="display:flex;align-items:center;gap:10px"><img src="/img/room/${b.type === 'unknown' ? 'event' : b.type}" style="width:40px;height:40px" ${imgFail}>${esc(b.id)} <span class="dim" style="font-size:16px;font-weight:600">${esc(TN[b.type] || b.type)}</span></h2>
          <div class="k">Playing well from here: ${pctP(s.p_reach)} chance to reach the boss, with about ${fmt(s.hp_at_boss, 0)} HP left</div></div></div></div>
        ${panel('Your options now', 'flag', `<div class="col">${s.options.map((o, i) => `<div class="row nowrap"><b style="width:56px">${esc(o.id)}</b><span class="dim small" style="width:74px">${esc(TN[o.type] || o.type)}</span>
          ${vbar(o.p_win * 100, 100, { one: true, text: pctP(o.p_win), d: 0 })}${i === 0 ? `<span class="chip green">best</span>` : `<span class="chip" style="opacity:${o.p_win > b.p_win - .03 ? 1 : .55}">${sgn((o.p_win - b.p_win) * 100, 0)} pts</span>`}</div>`).join('')}</div>`,
          { sub: 'your chance to beat the boss if you go there and play well after' })}
      </div>
      <div class="grid g-side mt">
        ${panel('Strategy map', 'map', drawMap(r.map, { flow: s.flow, marks }) + `<div class="map-legend mt-s"><span><i class="sw" style="background:#e9c25b"></i>How often the best plan goes there</span>
          <span><i class="sw" style="background:#63d2dc"></i>Choice depends on HP</span><span><i class="sw" style="background:#8fc77a"></i>Rest site advice</span></div>`,
          { sub: `${s.routes.length ? 'most likely: ' + esc(s.routes[0].path) : ''}` })}
        <div class="col">
          ${s.rules.length ? panel('It depends on your HP', 'sliders', `<div class="col" style="gap:14px">${s.rules.map(x => `<div><div class="row nowrap"><b>After ${esc(x.at)}</b><span class="spacer"></span><span class="dim small">${x.at === 'start' ? '' : `you get here in ${pct(x.freq)} of runs`}</span></div>${bandBar(x)}</div>`).join('')}</div>`)
            : panel('It depends on your HP', 'sliders', '<span class="dim">The best route doesn’t change with your HP.</span>')}
          ${s.rest_rules.length ? panel('Rest sites', 'flame', `<div class="col" style="gap:10px">${s.rest_rules.map(x => `<div><div class="row nowrap"><b>${esc(x.at)}</b><span class="spacer"></span>
            <span class="small">${x.heal_below > 1 ? `Heal below <b>${x.heal_below}</b> HP, otherwise upgrade` : 'Upgrade'}</span></div>
            <div class="restbar"><i style="width:${Math.min(100, x.heal_below / s.maxhp * 100)}%"></i></div></div>`).join('')}</div>
            <div class="small dim mt-s">Resting heals ${s.rest_heal} HP. An upgrade is worth about ${s.smith_hp} HP over the rest of the act, plus whatever it saves in later acts.</div>`) : ''}
          ${panel('Where runs end', 'skull', `<div class="col" style="gap:6px">${s.deaths.length ? s.deaths.map(d => `<div class="row nowrap"><span>${d.at === 'boss' ? 'At the boss' : 'Room ' + esc(d.at)}</span><span class="spacer"></span><span class="chip red">${pctP(d.share)}</span></div>`).join('') : '<span class="dim">No deaths in the simulated runs.</span>'}</div>`,
            { sub: `${pctP(s.sim_win)} of simulated runs beat the boss following this plan` })}
          ${s.relic_effects.length || s.potions_for_boss.length ? panel('Also counted', 'gem', `<div class="col" style="gap:6px">${s.relic_effects.map(x => `<span class="small">${esc(x)}</span>`).join('')}
            ${s.potions_for_boss.length ? `<span class="small">Potions saved for the boss: ${esc(s.potions_for_boss.join(', '))}</span>` : ''}</div>`) : ''}
        </div></div>
      ${panel('Your upcoming fights', 'sword', `<table class="t"><thead><tr><th></th><th>Encounter</th><th>Average HP lost (from full HP)</th><th class="r">Bad case</th><th class="r">Death chance at full HP</th></tr></thead><tbody>
        ${s.fights.map(f => `<tr><td><span class="chip ${kindCol[f.kind]}">${f.kind === 'normal' ? 'Fight ' + (f.i + 1) : f.kind === 'elite' ? 'Elite ' + (f.i + 1) : 'Boss'}</span></td><td><b>${esc(f.name)}</b></td>
          <td style="min-width:220px"><div class="row nowrap" style="gap:8px"><div class="bar2"><i class="r" style="width:${f.avg_loss / mxl * 100}%"></i></div><b class="neg num" style="width:30px;text-align:right">${fmt(f.avg_loss, 0)}</b></div></td>
          <td class="r num">${fmt(f.p90, 0)}</td><td class="r num">${f.p_death_full > 0.005 ? `<span class="neg">${pct(f.p_death_full)}</span>` : '<span class="dim">–</span>'}</td></tr>`).join('')}</tbody></table>`,
        { cls: 'mt', sub: `the fights your save has lined up, in order · each played ${s.n} times with your deck and relics` })}
      <div class="footer-note">How it works: your deck plays each upcoming fight ${s.n} times. Then the planner works backwards from the boss and, for every room and HP,
      finds the move with the best chance of beating the boss. Relics, card rewards and upgrades along the way count as a bonus. ? rooms use your save's odds
      (fight ${pct(s.uodds.monster)}, treasure ${pct(s.uodds.treasure)}, shop ${pct(s.uodds.shop)}). It doesn't count new cards and relics making later fights easier
      (the “Every path” view does), and events only add a small bonus. Took ${fmt(s.secs, 1)} s.</div>`;
  },
  async run(el) {
    $('#rbody', el).innerHTML = working('Simulating every route to the boss', 'rlog');
    try { await runJob('routes', {}, { onLog: logTo('rlog') }); toast('Routes simulated', 'ok'); } catch (e) { }
    this.sel = 0;
    if (App.page.id === 'routes') this.draw(el);
  },
  draw(el) {
    const res = App.results.routes, r = App.run;
    setPageData(res || null, res ? res.text : '', 'routes');
    if (!res) {
      $('#rbody', el).innerHTML = panel('Act map', 'map', drawMap(r.map) + mapLegend(), { sub: 'Press “Simulate routes” to find the best path' });
      return;
    }
    const rows = res.rows, sel = rows[this.sel] || rows[0];
    const top = rows[0];
    const first = top.ids[0];
    const firstType = (r.map && r.map.nodes.find(n => n.key === top.path[0])) || {};
    const firsts = {};
    rows.forEach(x => { if (!firsts[x.ids[0]]) firsts[x.ids[0]] = x; });
    const deaths = d => Object.entries(d || {}).sort((a, b) => b[1] - a[1]).map(([k, v]) => `${ROOM_NAMES[k] || k} ${Math.round(v / res.n * 100)}%`).join(', ') || '–';
    $('#rbody', el).innerHTML = `
      <div class="grid g2">
        <div class="hero" style="min-height:0"><div class="row nowrap" style="gap:18px">
          <img src="/img/room/${firstType.icon || 'monster'}" style="width:72px;height:72px" ${imgFail}>
          <div><div class="dim small" style="letter-spacing:1px;font-weight:700">RECOMMENDED NEXT ROOM</div>
          <h2>${esc(first)}</h2><div class="k">beats the boss in <b class="pos">${pct(top.p_win)}</b> of runs and gets there with about ${fmt(top.hp_boss, 0)} HP</div></div></div></div>
        ${panel('Best path from each next room', 'flag', `<div class="col">${Object.entries(firsts).map(([k, x]) =>
          `<div class="row nowrap"><b style="width:56px">${esc(k)}</b>${vbar(x.p_win * 100, 100, { one: true, text: pct(x.p_win), d: 0 })}<span class="dim small" style="width:150px;text-align:right">reach ${pct(x.p_reach)} · ${fmt(x.hp_boss, 0)} HP</span></div>`).join('')}</div>`)}
      </div>
      <div class="grid g-side mt">
        ${panel('Map', 'map', drawMap(r.map, { paths: rows.slice(0, 3).map((x, i) => ({ keys: x.path, color: PATH_COLORS[i], width: i === this.sel ? 6 : 3, opacity: i === this.sel ? .95 : .45 }))
          .concat(this.sel > 2 ? [{ keys: sel.path, color: '#d98aa8', width: 6 }] : []) }) + mapLegend(), { sub: 'Gold is the best path, cyan the second, violet the third. Click a row below to highlight one.' })}
        <div class="col">
          ${panel(`Path #${this.sel + 1}`, 'route', `<dl class="kv">
            <dt>Boss win</dt><dd><b class="pos">${pct(sel.p_win)}</b></dd><dt>Reach boss</dt><dd>${pct(sel.p_reach)}</dd>
            <dt>HP at boss</dt><dd>${fmt(sel.hp_boss, 0)}</dd><dt>HP after</dt><dd>${fmt(sel.hp_after, 0)}</dd>
            <dt>Gains</dt><dd>${fmt(sel.relics)} relics · ${fmt(sel.cards)} cards · ${fmt(sel.upgrades)} upgrades</dd>
            <dt>Gold at boss</dt><dd>${fmt(sel.gold, 0)}</dd><dt>Potions</dt><dd>${fmt(sel.pots_used)} drunk · ${fmt(sel.pots_boss)} kept for the boss</dd>
            <dt>Deaths</dt><dd>${deaths(sel.deaths)}</dd></dl>
            <div class="small dim mt-s">${esc(sel.ids.join(' › '))}</div>`)}
          ${sel.events && sel.events.length ? panel('Events & blessing on this path', 'sparkles', `<div class="col">${sel.events.filter(e => e.freq >= .05).map(e =>
            `<div><div class="row nowrap"><b>${esc(e.name)}</b><span class="spacer"></span><span class="dim small">met in ${pct(e.freq)} of runs</span></div>
            <div class="row mt-s" style="gap:6px">${e.picks.map(p => `<span class="chip ${p.share > .6 ? 'green' : ''}">${esc(p.title)} ${pct(p.share)}</span>`).join('')}</div></div>`).join('')}
            <a class="btn sm mt-s" href="#/events">${icon('sliders')}Set your own choices</a></div>`) : ''}
          ${panel('Potions', 'flask', `<div class="row">${(res.potions || []).map(p => `<span class="chip">${esc(p)}</span>`).join('') || '<span class="dim">None carried</span>'}</div>`, { sub: `${res.ctx.pot_slots} slots` })}
        </div></div>
      ${panel(`All paths · ${rows.length} shown · ${res.n} runs each`, 'route', `<div style="overflow-x:auto"><table class="t"><thead><tr><th>#</th><th>Boss win</th><th class="r">Reach</th><th class="r">HP@boss</th><th class="r">HP after</th>
        <th class="r">Relics</th><th class="r">Cards</th><th class="r">Upg</th><th class="r">Gold</th><th>Rooms</th><th>Runs died at</th></tr></thead><tbody>
        ${rows.map((x, i) => `<tr class="click ${i === this.sel ? 'on' : ''}" data-row="${i}"><td><b>${i + 1}</b></td><td style="min-width:190px">${vbar(x.p_win * 100, 100, { one: true, text: pct(x.p_win), d: 0 })}</td>
          <td class="r">${pct(x.p_reach)}</td><td class="r">${fmt(x.hp_boss, 0)}</td><td class="r">${fmt(x.hp_after, 0)}</td><td class="r">${fmt(x.relics)}</td><td class="r">${fmt(x.cards)}</td>
          <td class="r">${fmt(x.upgrades)}</td><td class="r">${fmt(x.gold, 0)}</td>
          <td><div class="row nowrap" style="gap:4px">${['elite', 'monster', 'unknown', 'rest_site', 'shop', 'treasure'].filter(k => x.counts[k]).map(k =>
            `<span class="chip" style="padding:1px 7px" title="${ROOM_NAMES[k]}"><img src="/img/room/${k === 'unknown' ? 'event' : k}" style="width:15px;height:15px">${x.counts[k]}</span>`).join('')}</div></td>
          <td class="small dim">${deaths(x.deaths)}</td></tr>`).join('')}</tbody></table></div>`, { cls: 'mt' })}
      <div class="footer-note">Each run fights the encounters your save has lined up, takes card rewards, meets your events in order, heals or upgrades at rest sites
      and uses potions sensibly. The percentages are best for comparing paths with each other, not as exact odds.</div>`;
    $$('[data-row]', el).forEach(tr => tr.onclick = () => { this.sel = +tr.dataset.row; this.draw(el); });
  },
  onRun(el) {
    const r = App.run;
    const sig = r && r.map ? r.map.nodes.filter(n => n.visited).length + ':' + r.act : '';
    if (this.view === 'strategy') return this.render(el);         // re-plans by itself when the run changed
    if (App.settings.autoRoutes !== false && sig !== this.sig && App.results.routes) { this.sig = sig; this.run(el); }
    else this.render(el);
  },
});

/* ================= EVENTS ================= */
definePage({
  id: 'events', title: 'Events & Blessings', group: 'PLAN AHEAD', icon: 'sparkles', sub: 'The events and Ancient blessing coming up in your run, with every option simulated',
  cur: null, offered: null,
  async render(el) {
    const r = App.run;
    if (!r || !r.found) { el.innerHTML = noRun(); return; }
    el.innerHTML = working('Loading events…', 'el');
    const ev = await API.get('events');
    this.ev = ev;
    if (!ev.ready) { el.innerHTML = emptyState('sparkles', 'Events are loading', 'Reading the events from your game…'); return; }
    // a new run, act or Ancient: start from what's saved for THIS act, not what was clicked in the last one
    const key = `${r.seed}|${ev.act}|${ev.ancient ? ev.ancient.id : ''}`;
    if (key !== this.key) {
      const fresh = this.key !== undefined;
      this.key = key;
      this.offered = new Set((ev.ancient && ev.ancient.offered) || []);
      if (fresh) {
        this.cur = null;
        delete App.results.blessings;
        Object.keys(App.results).filter(k => k.startsWith('event:')).forEach(k => delete App.results[k]);
      }
    }
    if (hashQ().get('ev')) this.cur = hashQ().get('ev');
    if (!this.cur) this.cur = ev.ancient && ev.ancient.pending ? 'ANCIENT' : (ev.queue[0] && ev.queue[0].id);
    el.innerHTML = `<div class="grid g-side-l"><div class="col" id="evLeft"></div><div id="evRight"></div></div>`;
    this.drawLeft(el); this.drawRight(el);
  },
  drawLeft(el) {
    const ev = this.ev, a = ev.ancient;
    const anc = a ? panel('Ancient blessing', 'sparkles', `
      <div class="lrow click ${this.cur === 'ANCIENT' ? 'on' : ''}" data-ev="ANCIENT" style="padding:6px">
        <img src="${a.img}" style="width:56px;height:56px;object-fit:contain" ${imgFail}>
        <div class="ln"><b>${esc(a.name)}</b><small>${esc(a.epithet || '')}</small></div>
        ${a.pending ? `<span class="chip gold">Waiting</span>` : `<span class="chip green">Taken</span>`}</div>`, { sub: `Act ${ev.act + 1}` }) : '';
    const q = panel('Upcoming events', 'sparkles', `<div class="small dim" style="margin:-6px 0 10px">In the order the game will give them to you when a ? room turns out to be an event.</div>
      <div class="col" style="gap:4px">${ev.queue.map(e => {
        const ch = e.choice ? (e.options.find(o => o.key === e.choice) || {}).title : null;
        return `<div class="lrow click ${this.cur === e.id ? 'on' : ''}" data-ev="${e.id}"><span class="n">${e.n}</span><img class="ev" src="${e.img}" ${imgFail}>
          <div class="ln"><b>${esc(e.name)}</b><small>${ch ? `<span style="color:var(--violet2)">★ ${esc(ch)}</span>` : 'Auto choice'}</small></div>
          <span class="chip ${e.ok ? 'green' : ''}" style="font-size:11px">${esc(e.when)}</span></div>`;
      }).join('')}</div>
      <div class="mt"><label class="field">Look up any other event<select class="input" id="anyEv"><option value="">Choose an event…</option>${ev.all.map(x => `<option value="${x.id}">${esc(x.name)}</option>`).join('')}</select></label></div>`);
    $('#evLeft', el).innerHTML = anc + q;
    $$('[data-ev]', el).forEach(x => x.onclick = () => { this.cur = x.dataset.ev; this.drawLeft(el); this.drawRight(el); });
    $('#anyEv', el).onchange = e => { if (e.target.value) { this.cur = e.target.value; this.drawLeft(el); this.drawRight(el); } };
  },
  async drawRight(el) {
    const box = $('#evRight', el);
    if (this.cur === 'ANCIENT') return this.drawAncient(box, el);
    const ev = this.ev;
    let e = ev.queue.find(x => x.id === this.cur);
    if (!e) {
      const meta = ev.all.find(x => x.id === this.cur) || { name: this.cur };
      const o = await API.get('event_options?id=' + encodeURIComponent(this.cur));
      e = { id: this.cur, name: meta.name, img: meta.img, options: o.options, choice: (ev.choices.events || {})[this.cur], when: 'Not coming up this act' };
    }
    const res = App.results['event:' + e.id];
    setPageData({ event: e, simulation: res || null }, res ? res.text : '', 'event-' + e.name.toLowerCase().replace(/\W+/g, '-'));
    box.innerHTML = `<div class="hero" style="min-height:150px"><img class="art event" src="${e.img}" ${imgFail}>
        <div class="dim small" style="font-weight:700;letter-spacing:1px">EVENT</div><h2>${esc(e.name)}</h2>
        <div class="k">${esc(e.when === 'now' ? 'Can appear now' : e.when)}</div>
        <div class="row mt"><button class="btn primary" id="simEv" data-auto="${hashQ().get('go') && !res ? 1 : ''}">${icon('play')}${res ? 'Simulate again' : 'Simulate every option'}</button>
        <span class="dim small">with your deck, ${App.run.hp}/${App.run.max_hp} HP and ${App.run.gold} gold</span></div></div>
      <div id="evOpts" class="mt"></div>`;
    const choice = e.choice || null;
    const setChoice = async key => {
      await API.post('choice', { event: e.id, option: key });
      ev.choices.events = ev.choices.events || {}; if (key) ev.choices.events[e.id] = key; else delete ev.choices.events[e.id];
      const qe = ev.queue.find(x => x.id === e.id); if (qe) qe.choice = key;
      e.choice = key;
      toast(key ? 'Saved. Route simulations will pick this option.' : 'Back to the automatic choice', 'ok');
      this.drawLeft(el); this.drawRight(el);
    };
    const radio = key => `<span class="radio ${(choice || null) === key ? 'on' : ''}" data-choose="${key || ''}" title="Use this in the route simulation"></span>`;
    if (!res) {
      $('#evOpts', box).innerHTML = `<div class="col">
        <div class="opt"><div class="oh">${radio(null)}<h4>Auto</h4><span class="dim small" style="margin-left:auto">each simulated run picks what's best at that moment</span></div></div>
        ${e.options.map(o => `<div class="opt"><div class="oh">${radio(o.key)}<h4>${esc(o.title)}</h4></div><p class="otxt">${esc(o.text)}</p></div>`).join('')}</div>`;
    } else {
      const best = res.rows.find(x => !x.locked);
      const mx = Math.max(...res.rows.filter(x => !x.locked).map(x => Math.abs(x.total)), 1);
      $('#evOpts', box).innerHTML = `
        <div class="row" style="margin-bottom:12px"><span class="chip">${icon('coins')}1 gold ≈ ${fmt(res.gold_value, 2)} HP</span><span class="chip">${icon('gem')}random relic ≈ ${fmt(res.relic_ev, 0)}</span>
        <span class="chip">${icon('flask')}potion ≈ ${fmt(res.pot_ev, 1)}</span>${(res.next_relics || []).length ? `<span class="chip violet" title="Your save already decides which relic comes next for each rarity">${icon('gem')}next relics: ${esc(res.next_relics.map(r => r[1]).join(' / '))}</span>` : ''}<span class="chip">${icon('clock')}~${fmt(res.fights, 0)} fights left</span><span class="chip">${icon('skull')}deck loses ${fmt(res.base)} HP/fight</span></div>
        ${res.steps && res.steps.length ? `<div class="panel win" style="margin-bottom:14px">
          <div class="panel-h"><h3>${icon('route')}Two-step choice</h3><span class="sub">the second screen offers 2 of the 3 bonuses at random</span></div>
          <div class="callout good" style="margin-bottom:10px">${icon('crown')}<div><b style="font-size:15px">Step 1: pick ${esc(res.steps[0].title)}</b> (expected ${sgn(res.steps[0].expected, 0)})
            <br>Step 2: of the two bonuses you're offered, take whichever comes first in its list below.</div></div>
          <div class="col">${res.steps.map((st, i) => `<div class="row nowrap"><b style="width:170px">${i + 1}. ${esc(st.title)}</b>
            <span class="chip ${i === 0 ? 'green' : ''}" style="width:110px;justify-content:center">expected ${sgn(st.expected, 0)}</span>
            <div class="row" style="gap:6px">${st.riders.map(([n, v], j) => `<span class="chip ${v > 0 ? 'green' : 'red'}">${j + 1}. ${esc(n)} ${sgn(v, 0)}</span>`).join('')}</div></div>`).join('')}</div>
          <div class="small dim mt-s">If a type isn't offered to you, go down the list.</div></div>` : ''}
        <div class="col">
        <div class="opt"><div class="oh">${radio(null)}<h4>Auto</h4><span class="dim small" style="margin-left:auto">the route simulation decides each time</span></div></div>
        ${res.rows.map(o => this.optCard(o, o === best, radio(o.key), mx)).join('')}</div>
        <div class="footer-note">Values are HP-equivalent points over the rest of the run. Deck changes are tested against this act's enemies; HP, gold, relics and potions are converted at the rates above. Random outcomes are averaged over several tries.</div>`;
    }
    $$('[data-choose]', box).forEach(x => x.onclick = () => setChoice(x.dataset.choose || null));
    $('#simEv', box).onclick = async () => {
      $('#evOpts', box).innerHTML = working(`Simulating ${e.name}`, 'evlog');
      try { App.results['event:' + e.id] = await runJob('event', { event: e.id }, { onLog: logTo('evlog') }); } catch (err) { }
      if (App.page.id === 'events' && this.cur === e.id) this.drawRight(el);
    };
    if ($('#simEv', box).dataset.auto && !this._went) { this._went = true; $('#simEv', box).click(); }
  },
  optCard(o, best, radio, mx) {
    const p = o.parts || {};
    const parts = [['deck', 'Deck', 'layers'], ['hp', 'HP', 'heart'], ['fight', 'Fight', 'sword'], ['gold', 'Gold', 'coins'], ['relic', 'Relics', 'gem'], ['potion', 'Potions', 'flask'], ['est', 'Other', 'sparkles']]
      .filter(([k]) => Math.abs(p[k] || 0) >= 0.5)
      .map(([k, l, ic]) => `<span class="chip ${p[k] > 0 ? 'green' : 'red'}">${icon(ic)}${l} ${sgn(p[k], 0)}${k === 'deck' ? ` <span class="dim">(${sgn(o.per)} HP/fight)</span>` : ''}</span>`).join('');
    return `<div class="opt ${best ? 'best' : ''} ${o.locked ? 'locked' : ''}">${best ? `<span class="chip green crown">${icon('crown')}Best</span>` : ''}
      <div class="oh">${radio}${o.relic ? relicIcon(o.relic, { size: 'sm' }) : ''}<h4>${esc(o.title)}</h4>
      <span class="val ${o.locked ? 'dim' : o.total >= 0 ? 'pos' : 'neg'}">${o.locked ? esc(o.locked) : sgn(o.total, 0)}${!o.locked && o.noise >= 1 ? `<span class="dim" style="font-size:12px;font-weight:600"> ±${fmt(o.noise, 0)}</span>` : ''}</span></div>
      <p class="otxt">${esc(o.text)}</p>
      ${o.locked ? '' : `<div class="mt-s">${vbar(o.total, mx, { text: '' })}</div>`}
      <div class="parts">${parts}</div>
      ${o.did && o.did.length ? `<div class="note">${o.random ? 'Typical result' : 'Does'}: ${esc(o.did.join(' · '))}</div>` : ''}
      ${(o.notes || []).map(n => `<div class="note">${icon('info', '')} ${esc(n)}</div>`).join('')}</div>`;
  },
  drawAncient(box, el) {
    const ev = this.ev, a = ev.ancient;
    const res = App.results.blessings;
    const off = this.offered;
    setPageData({ ancient: a, offered: [...off], simulation: res || null }, res ? res.text : '', 'blessings');
    const chosen = ev.choices.ancient && ev.choices.ancient[String(ev.act)];
    box.innerHTML = `<div class="hero" style="min-height:150px"><img class="art" src="${a.img}" style="height:220px;top:-20px" ${imgFail}>
        <div class="dim small" style="font-weight:700;letter-spacing:1px">ANCIENT · ACT ${ev.act + 1}</div><h2>${esc(a.name)}</h2><div class="k">${esc(a.epithet || '')}</div>
        <div class="row mt">${a.pending ? `<span class="chip gold">${icon('hourglass')}Blessing not taken yet</span>` : `<span class="chip green">${icon('check')}Already taken this act</span>`}</div></div>
      ${panel('Which blessings are you offered?', 'gem', `<p class="small muted" style="margin-top:-6px">Click the 3 relics ${esc(a.name)} shows you, then rank them. The gold ring marks the one route simulations will take.</p>
        <div class="items" id="pool">${a.pool.map(x => relicIcon(x, { pick: true, on: off.has(x.id), chosen: x.id === chosen })).join('')}</div>
        <div class="row mt"><button class="btn primary" id="rankOff" ${off.size ? '' : 'disabled'}>${icon('target')}Rank the ${off.size || ''} offered</button>
        <button class="btn" id="rankAll">${icon('layers')}Rank all ${a.pool.length}</button>
        <div class="spacer"></div><label class="field" style="flex-direction:row;align-items:center">Route simulations take
        <select class="input" id="ancChoice"><option value="">Auto (best of the offered)</option>${a.pool.map(x => `<option value="${x.id}" ${x.id === chosen ? 'selected' : ''}>${esc(x.name)}</option>`).join('')}</select></label></div>`, { cls: 'mt' })}
      <div id="blRes" class="mt"></div>`;
    $$('[data-pick]', box).forEach(x => x.onclick = async () => {
      const id = x.dataset.pick;
      if (off.has(id)) off.delete(id); else { if (off.size >= 3) return toast('Ancients only offer 3 blessings. Unselect one first.', 'info'); off.add(id); }
      await API.post('choice', { offered: [...off] });
      this.drawAncient(box, el);
    });
    $('#ancChoice', box).onchange = async e => { await API.post('choice', { ancient: e.target.value || null }); ev.choices.ancient = ev.choices.ancient || {}; ev.choices.ancient[String(ev.act)] = e.target.value || undefined; toast('Saved for the route simulation', 'ok'); this.drawAncient(box, el); };
    const rank = async ids => {
      $('#blRes', box).innerHTML = working('Simulating the blessings', 'blog');
      try { App.results.blessings = await runJob('blessings', { relics: ids }, { onLog: logTo('blog') }); } catch (err) { }
      if (App.page.id === 'events' && this.cur === 'ANCIENT') this.drawAncient(box, el);
    };
    $('#rankOff', box).onclick = () => rank([...off]);
    $('#rankAll', box).onclick = () => rank(null);
    if (res) {
      const best = res.rows.find(x => !x.locked);
      const mx = Math.max(...res.rows.map(x => Math.abs(x.total)), 1);
      $('#blRes', box).innerHTML = `${best ? `<div class="callout good" style="margin-bottom:12px">${icon('crown')}<div><b style="font-size:15px">Take ${esc(best.title)}</b> (${sgn(best.total, 0)}). ${esc(best.text)}</div></div>` : ''}
        <div class="col">${res.rows.map(o => this.optCard(o, o === best, '', mx)).join('')}</div>
        <div class="footer-note">Values are HP-equivalent points over the rest of the run, on the same scale as events and the shop.</div>`;
    }
  },
  onRun(el) { this.render(el); },
});

/* ================= SHOP ================= */
definePage({
  id: 'shop', title: 'Shop', group: 'PLAN AHEAD', icon: 'bag', sub: 'Add what the merchant is selling and see what’s worth your gold',
  st: null,
  async render(el) {
    const r = App.run;
    if (!r || !r.found) { el.innerHTML = noRun(); return; }
    if (!this.st) this.st = { gold: r.gold, removal: true, removal_cost: r.removal_price, card: Array(7).fill(null), relic: Array(3).fill(null), potion: Array(3).fill(null) };
    const st = this.st;
    el.innerHTML = `
      <div class="panel"><div class="row">
        <label class="field">Your gold<div class="row nowrap" style="gap:6px"><button class="btn icon sm" data-g="-10">${icon('minus')}</button>
          <input class="input num" id="gold" type="number" value="${st.gold}"><button class="btn icon sm" data-g="10">${icon('plus')}</button></div></label>
        <button class="btn sm" id="myGold" style="align-self:flex-end">${icon('coins')}Use my gold (${r.gold})</button>
        <div style="width:1px;height:44px;background:var(--line);margin:0 8px"></div>
        <label class="field">Card removal<div class="row nowrap">${toggle('rem', 'Consider it', st.removal)}<input class="input num" id="remCost" type="number" value="${st.removal_cost}"></div></label>
        <div class="spacer"></div>
        <button class="btn ghost" id="clear">${icon('trash')}Clear</button>
        <button class="btn primary" id="best">${icon('wand')}Best buys</button></div></div>
      <div class="grid g-side mt">
        <div class="col">
          ${panel('Cards', 'layers', `<div class="grid g2" style="gap:10px" id="s-card"></div>`, { sub: 'usually 7: 5 for your character and 2 colorless' })}
          <div class="grid g2">${panel('Relics', 'gem', `<div class="col" style="gap:10px" id="s-relic"></div>`, { sub: 'usually 3' })}
          ${panel('Potions', 'flask', `<div class="col" style="gap:10px" id="s-potion"></div>`, { sub: `usually 3 · ${App.run.potion_slots - App.run.potions.length} free slot(s)` })}</div>
        </div>
        <div id="shopRes"></div></div>`;
    const draw = kind => {
      const box = $('#s-' + kind, el);
      const res = App.results.shop;
      const buy = new Set((res && res.rows || []).filter(x => x.buy).map(x => x.id));
      box.innerHTML = st[kind].map((it, i) => it ? `<div class="slot filled ${buy.has(it.id) ? 'buy' : ''}" style="${rcVar(it.rarity)}" data-tip="${it.id}|${it.upg ? 1 : 0}">
          <img class="${kind === 'card' ? 'c' : 't'}" src="${it.img || ''}" ${imgFail}>
          <div class="sl-main"><div style="font-weight:650;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(it.name)}</div><div class="small" style="color:var(--rc)">${esc(it.rarity)}${buy.has(it.id) ? ' · <b class="pos">BUY</b>' : ''}</div></div>
          ${kind === 'card' ? `<button class="btn sm ghost icon" data-upg="${i}" title="Upgraded">${icon('arrowup')}</button>` : ''}
          <div class="price">${icon('coins')}<input class="input" type="number" data-price="${i}" value="${it.price}"></div>
          <button class="btn sm ghost icon" data-del="${i}">${icon('x')}</button></div>`
        : `<div class="slot"><div class="sl-main"><div class="ps" data-i="${i}"></div></div></div>`).join('');
      $$('.ps', box).forEach(p => picker(p, { kinds: [kind], placeholder: kind === 'card' ? 'Card…' : kind === 'relic' ? 'Relic…' : 'Potion…',
        filter: it => kind === 'card' ? charPool(it) && rewardRarity(it) : kind === 'relic' ? ['Common', 'Uncommon', 'Rare', 'Shop'].includes(it.rarity) : rewardRarity(it),
        onPick: (it, upg) => { const x = upg ? itemFor(it.id + '|1') : { ...it }; x.price = PRICES[kind][it.rarity] || 75; st[kind][+p.dataset.i] = x; draw(kind); const n = $('.ps input', box); n && n.focus(); } }));
      $$('[data-del]', box).forEach(b => b.onclick = () => { st[kind][+b.dataset.del] = null; draw(kind); });
      $$('[data-price]', box).forEach(inp => inp.onchange = () => { st[kind][+inp.dataset.price].price = +inp.value || 0; });
      $$('[data-upg]', box).forEach(b => b.onclick = () => { const i = +b.dataset.upg; const it = st[kind][i]; const n = it.upg ? { ...App.byId[it.id] } : itemFor(it.id + '|1'); n.price = it.price; st[kind][i] = n; draw(kind); });
    };
    ['card', 'relic', 'potion'].forEach(draw);
    this.redraw = () => ['card', 'relic', 'potion'].forEach(draw);
    $$('[data-g]', el).forEach(b => b.onclick = () => { st.gold = Math.max(0, (+$('#gold', el).value || 0) + +b.dataset.g); $('#gold', el).value = st.gold; });
    $('#gold', el).onchange = e => st.gold = +e.target.value || 0;
    $('#myGold', el).onclick = () => { st.gold = App.run.gold; st.removal_cost = App.run.removal_price; $('#gold', el).value = st.gold; $('#remCost', el).value = st.removal_cost; };
    $('#rem', el).onchange = e => st.removal = e.target.checked;
    $('#remCost', el).onchange = e => st.removal_cost = +e.target.value || 0;
    $('#clear', el).onclick = () => { this.st = null; App.results.shop = null; this.render(el); };
    $('#best', el).onclick = () => this.evaluate(el);
    this.drawRes(el);
  },
  async evaluate(el) {
    const st = this.st;
    const items = [];
    ['card', 'relic', 'potion'].forEach(k => st[k].forEach(it => it && items.push({ kind: k, id: it.id, price: it.price, upg: !!it.upg })));
    if (!items.length && !st.removal) return toast('Add some items first', 'info');
    $('#shopRes', el).innerHTML = working('Simulating every item in your deck', 'slog');
    try { await runJob('shop', { items, gold: st.gold, removal: st.removal, removal_cost: st.removal_cost }, { onLog: logTo('slog') }); toast('Best buys ready', 'ok'); } catch (e) { $('#shopRes', el).innerHTML = errorBox(e); return; }
    if (App.page.id === 'shop') { this.redraw(); this.drawRes(el); }
  },
  drawRes(el) {
    const res = App.results.shop, st = this.st;
    setPageData({ shop: st, result: res || null }, res ? res.text : '', 'shop');
    if (!res) {
      $('#shopRes', el).innerHTML = panel('How it works', 'info', `<div class="col small muted">
        <div>1. Type each item the merchant sells into a slot. Prices start at the game's usual amounts; change them if yours differ.</div>
        <div>2. Press <b>Best buys</b>: every item is simulated in your deck at your ascension.</div>
        <div>3. Cards, relics and card removal are worth the HP they save per fight, times the fights you have left. Potions are worth the HP they save in a hard fight.</div>
        <div>4. It checks every combination you can afford (and have potion slots for), then tests the winning bundle as a whole.</div></div>`);
      return;
    }
    const mx = Math.max(...res.rows.map(x => Math.abs(x.value)), 1);
    $('#shopRes', el).innerHTML = `<div class="col">
      ${res.bundle.length ? `<div class="callout good">${icon('bag')}<div><b style="font-size:15px">Buy: ${esc(res.bundle.join(', '))}</b><br>
        ${res.cost} gold, ${res.left} left · your deck goes from <b>${fmt(res.base)}</b> to <b class="pos">${fmt(res.proj)}</b> HP lost per fight</div></div>`
        : `<div class="callout warn">${icon('coins')}<div><b>Keep your gold.</b> Nothing here is worth the price for your deck right now.</div></div>`}
      ${res.free_slots === 0 && res.rows.some(x => x.kind === 'potion') ? `<div class="callout warn">${icon('flask')}<div>Your potion slots are full, so potions were left out of the bundle.</div></div>` : ''}
      ${res.outlook ? panel('Gold outlook', 'coins', `<div class="row" style="gap:8px;margin-bottom:10px">
          <span class="chip ${res.outlook.this_act ? 'green' : 'red'}">${icon('bag')}${res.outlook.this_act} shop${res.outlook.this_act === 1 ? '' : 's'} left this act</span>
          ${res.outlook.unknown ? `<span class="chip">${icon('dice')}${res.outlook.unknown} ? rooms ahead</span>` : ''}
          <span class="chip ${res.outlook.later_acts ? 'violet' : 'red'}">${icon('map')}${res.outlook.later_acts ? res.outlook.later_acts + ' act' + (res.outlook.later_acts > 1 ? 's' : '') + ' to come' : 'last act'}</span>
          <span class="chip gold">${icon('coins')}keep ${res.left} gold ≈ ${fmt(res.left_value, 0)} value</span></div>
        <div class="col small muted">${res.outlook_lines.filter(l => !l.startsWith('Also positive')).map(l => `<div>${esc(l)}</div>`).join('')}</div>
        ${res.spare.length ? `<div class="mt-s"><div class="small dim" style="margin-bottom:6px">Also worth buying, if you'd rather spend than save:</div><div class="row" style="gap:6px">${res.spare.slice(0, 5).map(x =>
          `<span class="chip">${esc(x.name)} · ${x.price}g · <b class="${x.value >= 0 ? 'pos' : 'neg'}">${sgn(x.value, 0)}</b></span>`).join('')}</div></div>` : ''}`,
        { sub: 'what your leftover gold is still worth' }) : ''}
      ${panel('Every item, ranked', 'trophy', `<div class="col">${res.rows.map(x => `<div class="row nowrap" style="${x.buy ? 'background:rgba(143,199,122,.06);border-radius:10px;padding:4px 6px;margin:-4px -6px' : ''}">
        <div style="flex:1;min-width:0">${iconName(x, `${x.price}g · ${esc(x.note.replace(' HP/fight', '/fight'))}`)}</div>
        ${x.buy ? '<span class="chip green" style="padding:1px 7px">BUY</span>' : ''}<div style="width:118px;flex:none">${vbar(x.value, mx, { d: 0 })}</div></div>`).join('')}</div>`,
        { sub: `value over ~${fmt(res.fights, 0)} fights left` })}
      <div class="footer-note">Items affect each other (two block cards help less than twice as much as one), so the bundle is tested as a whole. Differences under about 1 HP per fight are just noise.</div></div>`;
  },
});

/* ================= RUN HISTORY ================= */
const RESULT_CHIP = { win: ['green', 'crown', 'Victory'], loss: ['red', 'skull', 'Died'], abandoned: ['', 'flag', 'Abandoned'] };
const TONE = { good: ['good', 'check'], warn: ['warn', 'alert'], bad: ['bad', 'skull'], info: ['', 'info'] };
const KIND_LABEL = { monster: 'Fight', elite: 'Elite', boss: 'Boss' };
const hTime = s => { s = Math.round(s || 0); const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60; return h ? `${h}:${String(m).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}` : `${m}:${String(s % 60).padStart(2, '0')}`; };
const hDate = t => t ? new Date(t * 1000).toLocaleString(undefined, { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }) : '';
const resultChip = r => { const [c, ic, l] = RESULT_CHIP[r] || RESULT_CHIP.loss; return `<span class="chip ${c}">${icon(ic)}${l}</span>`; };
const pts = v => v == null ? '–' : (v > 0 ? '+' : '') + Math.round(v * 100) + ' pts';

/* a small icon for a card / relic / potion in the timeline: bright when taken, faded when passed over */
function mini(it, o = {}) {
  if (!it) return '';
  const card = (it.id || '').startsWith('CARD.');
  const cls = ['mi', card ? 'c' : 't', o.off ? 'off' : '', o.on ? 'on' : ''].join(' ');
  return `<span class="${cls}" style="${rcVar(it.rarity)}" data-tip="${esc(it.id)}|${it.upg ? 1 : 0}" data-item="${esc(it.id)}|${it.upg ? 1 : 0}">
    <img loading="lazy" src="${it.img || ''}" ${imgFail}><span class="mn ${it.upg ? 'up' : ''}">${esc(it.name)}</span></span>`;
}

definePage({
  id: 'history', title: 'Run History', group: 'LEARN', icon: 'history',
  sub: 'Every run you’ve finished, reviewed floor by floor, and what your wins do differently',
  st: { char: null, asc: null, result: 'all', tab: 'runs', sort: 'taken', min: 3, q: '', kind: 'all' },
  async render(el) {
    const hq = new URLSearchParams(location.hash.split('?')[1] || '');
    const run = hq.get('run');
    if (run) return this.renderRun(el, run);
    const st = this.st;
    if (hq.get('tab')) st.tab = hq.get('tab');
    if (st.char === null) { st.char = (App.run && App.run.found && App.run.char) || 'defect'; st.asc = App.run && App.run.found ? String(App.run.asc) : 'all'; }
    el.innerHTML = working('Reading your run history…', 'hl');
    let d = await API.get(`history?char=${st.char}&asc=${st.asc}&result=${st.result}`);
    if (!d.found) { el.innerHTML = `<div class="panel">${emptyState('spire', 'No finished runs yet', esc(d.message))}</div>`; setPageData(d); return; }
    if (!d.chars.some(c => c.key === st.char)) { st.char = d.chars[0].key; return this.render(el); }
    const ch = d.chars.find(c => c.key === st.char);
    themeFor(st.char);
    if (st.asc !== 'all' && !ch.ascs.includes(+st.asc)) { st.asc = 'all'; return this.render(el); }
    const a = d.agg;
    el.innerHTML = `
      <div class="row">${seg('hc', d.chars.map(c => [c.key, `<img class="segimg" src="/img/charicon/${c.key}" ${imgFail}>${esc(c.name.replace(/^The /, ''))} <span class="dim">${c.runs}</span>`]), st.char)}
        <select class="input" id="hasc"><option value="all">All ascensions</option>${ch.ascs.map(x => `<option value="${x}" ${String(x) === st.asc ? 'selected' : ''}>Ascension ${x}</option>`).join('')}</select>
        <div class="spacer"></div>${seg('htab', [['runs', 'Runs'], ['habits', 'Your habits'], ['cards', 'Cards'], ['relics', 'Relics'], ['fights', 'Fights']], st.tab)}</div>
      <div class="stats mt">
        ${stat('history', 'violet', a.runs, 'Runs' + (a.abandoned ? ` (${a.abandoned} abandoned)` : ''))}
        ${stat('crown', 'gold', a.wins, 'Wins')}
        ${stat('trophy', 'green', pct(a.win_rate), 'Win rate')}
        ${stat('flag', 'cyan', fmt(a.avg_floor, 0), 'Average floor reached')}
        ${stat('flame', 'red', a.streak, 'Best win streak')}
        ${stat('clock', 'blue', fmt(a.hours, 0) + 'h', 'Played')}
      </div>
      <div id="hbody" class="mt"></div>
      <div class="footer-note">Read from the game’s own history files (${esc(d.dirs.join(', '))}); nothing is changed. “Cleared the act” means you beat that act’s boss, or won the run in the last act.</div>`;
    onSeg(el, 'hc', v => { st.char = v; st.asc = 'all'; this.render(el); });
    onSeg(el, 'htab', v => { st.tab = v; this.drawTab(el, d); });
    $('#hasc', el).onchange = e => { st.asc = e.target.value; this.render(el); };
    this.drawTab(el, d);
  },

  drawTab(el, d) {
    const st = this.st, a = d.agg, body = $('#hbody', el);
    setPageData({ filter: { char: st.char, asc: st.asc, result: st.result }, runs: d.runs, stats: a }, '', `history-${st.char}-${st.asc}`);
    if (st.tab === 'runs') {
      const runs = d.runs.filter(r => st.result === 'all' || (st.result === 'win' ? r.win : r.result === 'loss'));
      const ascMax = Math.max(1, ...a.by_asc.map(x => x.runs));
      body.innerHTML = `<div class="grid g-side">
        ${panel(`Runs · ${runs.length}`, 'history', runs.length ? `<table class="t"><thead><tr><th>When</th><th>Result</th><th class="r">Asc</th><th class="r">Floor</th><th>Ended by</th><th class="r">Deck</th><th class="r">Time</th></tr></thead><tbody>
          ${runs.map(r => `<tr class="click" data-run="${esc(r.id)}"><td><div class="row nowrap" style="gap:8px"><img src="/img/charicon/${r.char}" style="width:22px;height:22px" ${imgFail}><span>${hDate(r.start)}</span></div></td>
            <td>${resultChip(r.result)}</td><td class="r num">A${r.asc}</td><td class="r num">${r.floor} <span class="dim small">act ${r.act}</span></td>
            <td>${r.result !== 'loss' ? '<span class="dim">–</span>' : r.killed_by ? `<div class="row nowrap" style="gap:8px">${r.killer_img ? `<img src="${r.killer_img}" style="width:26px;height:26px;object-fit:contain" ${imgFail}>` : ''}<span>${esc(r.killed_by)}</span></div>` : '<span class="dim">–</span>'}</td>
            <td class="r num">${r.deck}</td><td class="r num dim">${hTime(r.seconds)}</td></tr>`).join('')}</tbody></table>`
          : emptyState('search', 'No runs match', 'Try another filter.'),
          { actions: seg('hres', [['all', 'All'], ['win', 'Wins'], ['loss', 'Losses']], st.result) })}
        <div class="col">
          ${panel('Win rate by ascension', 'trophy', a.by_asc.length ? `<div class="col" style="gap:8px">${a.by_asc.map(x => `<div class="row nowrap small"><b style="width:34px">A${x.asc}</b>
            <div class="bar2"><i style="width:${x.runs / ascMax * 100}%"></i><i class="w" style="width:${x.wins / ascMax * 100}%"></i></div>
            <span class="num" style="width:92px;text-align:right">${x.wins}/${x.runs} <span class="dim">${pct(x.win_rate)}</span></span></div>`).join('')}</div>
            <div class="map-legend mt-s"><span><i class="sw" style="background:var(--green)"></i>Wins</span><span><i class="sw" style="background:rgba(217,139,58,.6)"></i>Runs</span></div>` : '<span class="dim">No finished runs.</span>')}
          ${panel('How far you get', 'flag', `<div class="col" style="gap:8px">${a.act_clear.map(x => `<div class="row nowrap small"><b style="width:44px">Act ${x.act}</b>${vbar(x.rate || 0, 1, { one: true, text: pct(x.rate) })}<span class="dim num" style="width:60px;text-align:right">${x.cleared}/${x.entered}</span></div>`).join('')}</div>`,
            { sub: 'how often you clear each act you reach' })}
          ${panel('What ends your runs', 'skull', a.killers.length ? `<div class="col" style="gap:6px">${a.killers.slice(0, 8).map(k => `<div class="row nowrap"><img src="${k.img || ''}" style="width:34px;height:34px;object-fit:contain" ${imgFail}><span>${esc(k.name)}</span><div class="spacer"></div><span class="chip red">${k.deaths}</span></div>`).join('')}</div>` : '<span class="dim">Nothing yet. No losses here.</span>')}
        </div></div>`;
      onSeg(body, 'hres', v => { st.result = v; this.drawTab(el, d); });
      $$('tr[data-run]', body).forEach(tr => tr.onclick = () => { location.hash = '#/history?run=' + tr.dataset.run; });
    } else if (st.tab === 'habits') {
      const H = a.habits;
      const rows = [
        ['take_rate', 'Card rewards you take a card from', v => pct(v), 'Skipping weak rewards keeps the deck focused.'],
        ['smith_share', 'Rest sites spent upgrading (Smith)', v => pct(v), 'Upgrades are permanent; healing is only for the next fights.'],
        ['upgrades_per_10', 'Upgrades per 10 floors', v => fmt(v, 1), 'From any source: rest sites, events, Ancients.'],
        ['cards_per_10', 'Cards added per 10 floors', v => fmt(v, 1), 'Rewards, events and shops together.'],
        ['removals_per_shop', 'Card removals per shop visit', v => fmt(v, 2), ''],
        ['elites_per_act', 'Elites fought per act', v => fmt(v, 1), 'Elites drop relics, one of the main ways a deck gets stronger.'],
      ];
      const n = H.take_rate || {};
      const gap = rows.map(([k, l, f]) => {
        const h = H[k]; if (!h || h.wins == null || h.early == null) return null;
        return { l, f, diff: (h.wins - h.early) / Math.max(Math.abs(h.early), 0.05), h };
      }).filter(Boolean).sort((x, y) => Math.abs(y.diff) - Math.abs(x.diff));
      const learnBox = `<div id="learnBox" class="mt"></div>`;
      body.innerHTML = `${gap.length ? `<div class="callout good mb">${icon('sparkles')}<div><b>What your wins do differently${st.asc !== 'all' ? ` at A${st.asc}` : ''}:</b>
          ${gap.slice(0, 3).map(g => `${esc(g.l.toLowerCase())}: <b>${g.f(g.h.wins)}</b> in wins vs ${g.f(g.h.early)} in runs that died before act 3`).join('; ')}.</div></div>`
          : `<div class="callout mb">${icon('info')}<div>Win a run with this filter to compare what your wins do differently.</div></div>`}
        ${panel('Your habits', 'sliders', `<table class="t"><thead><tr><th></th><th class="r">Wins <span class="dim">(${n.wins_n || 0})</span></th><th class="r">Reached act 3, lost <span class="dim">(${n.deep_n || 0})</span></th><th class="r">Died before act 3 <span class="dim">(${n.early_n || 0})</span></th></tr></thead><tbody>
          ${rows.map(([k, l, f, note]) => { const h = H[k] || {}; return `<tr><td><b>${esc(l)}</b>${note ? `<div class="dim small">${esc(note)}</div>` : ''}</td>
            <td class="r num pos">${h.wins == null ? '–' : f(h.wins)}</td><td class="r num">${h.deep == null ? '–' : f(h.deep)}</td><td class="r num">${h.early == null ? '–' : f(h.early)}</td></tr>`; }).join('')}</tbody></table>`,
          { sub: 'rates, so a short run isn’t judged by its length' })}${learnBox}`;
      API.get('insight?char=' + st.char).then(m => {
        const box = $('#learnBox', body); if (!box) return;
        if (!m.ready) { box.innerHTML = panel('What predicts clearing an act', 'cpu', `<span class="dim">${esc(m.message)}</span>`); return; }
        const mx = Math.max(...m.factors.map(f => Math.abs(f.weight)), 0.01);
        box.innerHTML = panel('What predicts clearing an act, learned from your runs', 'cpu', `
          <div class="callout ${m.useful ? '' : 'warn'} mb">${icon(m.useful ? 'info' : 'alert')}<div>A simple model (logistic regression) trained on ${m.n} moments, one after every floor, from ${m.acts} acts across your ${m.runs} finished runs.
            Tested on runs it hadn't seen, it ranks ${m.auc ? Math.round(m.auc * 100) : '–'}% of pairs correctly (50% would be a coin flip), and its predictions are
            ${m.useful ? `<b>better than always guessing your ${pct(m.clear_rate)} average</b>` : '<b>not yet better than guessing your average</b>, so treat it as a rough hint'}.
            These are patterns in your own play, not proof of cause and effect.</div></div>
          <div class="col" style="gap:8px">${m.factors.map(f => `<div class="row nowrap"><span style="width:250px">${esc(f.name)}</span>
            <div style="flex:1">${vbar(f.weight, mx, { text: (f.weight > 0 ? 'helps ' : 'hurts ') + sgn(f.weight, 2) })}</div>
            <span class="dim small" style="width:150px;text-align:right">typical ${f.name === 'HP %' || f.name === 'How far into the act' ? Math.round(f.typical * 100) + '%' : fmt(f.typical, 1)}</span></div>`).join('')}</div>`,
          { sub: 'how much each factor moves the odds, per typical change' });
      }).catch(() => {});
    } else if (st.tab === 'cards' || st.tab === 'relics') {
      const isCard = st.tab === 'cards';
      const q = st.q.toLowerCase();
      let rows = (isCard ? a.cards : a.relics).filter(r => r.item && (!q || r.item.name.toLowerCase().includes(q)));
      rows = rows.filter(r => st.min <= 1 || r.picked >= st.min);
      const key = { taken: r => -r.picked, best: r => -(r.lift ?? -9), worst: r => (r.lift ?? 9), offered: r => -r.offered }[st.sort];
      rows.sort((x, y) => key(x) - key(y));
      const sk = a.skip;
      body.innerHTML = panel(isCard ? 'Card rewards' : 'Relics', isCard ? 'layers' : 'gem', `
        <div class="callout mb">${icon('info')}<div><b>Cleared</b> = how often the run went on to beat that act’s boss after you took it. <b>vs usual</b> compares that with all your
          ${isCard ? 'card rewards' : 'relic rewards'} in the same act, so a card taken late isn’t flattered just by being in longer runs. With only a few runs these numbers swing a lot, so check the “Taken” column.</div></div>
        <div class="row mb">${seg('hsort', [['taken', 'Most taken'], ['best', 'Best results'], ['worst', 'Worst results'], ['offered', 'Most offered']], st.sort)}
          ${seg('hmin', [['1', 'Any'], ['3', 'Taken 3+'], ['5', '5+']], String(st.min))}<div class="spacer"></div>
          <div class="picker" style="width:240px"><div class="pi">${icon('search')}<input id="hq" placeholder="Filter…" value="${esc(st.q)}"></div></div></div>
        <table class="t"><thead><tr><th>${isCard ? 'Card' : 'Relic'}</th><th class="r">Offered</th><th class="r">Taken</th><th class="r">Take rate</th><th class="r">Cleared</th><th>vs usual</th></tr></thead><tbody>
        ${isCard && sk ? `<tr class="skiprow"><td><div class="icon-name"><span class="skipic">${icon('x')}</span><div><div class="nm">Skipped the reward</div><div class="sb">took nothing</div></div></div></td><td class="r num">${sk.offered}</td><td class="r num">${sk.picked}</td><td class="r num">${pct(sk.pick_rate)}</td><td class="r num">${pct(sk.clear)}</td><td>${vbar((sk.lift || 0) * 100, 50, { text: pts(sk.lift) })}</td></tr>` : ''}
        ${rows.slice(0, 150).map(r => `<tr><td>${iconName(r.item, esc(r.item.rarity || ''))}</td><td class="r num">${r.offered}</td><td class="r num">${r.picked}</td>
          <td class="r num">${pct(r.pick_rate)}</td><td class="r num">${r.clear == null ? '–' : pct(r.clear)}</td><td>${r.lift == null ? '<span class="dim">never taken</span>' : vbar(r.lift * 100, 50, { text: pts(r.lift) })}</td></tr>`).join('')}
        </tbody></table>${rows.length ? '' : emptyState('search', 'Nothing here', 'Try “Any” or another filter.')}`);
      onSeg(body, 'hsort', v => { st.sort = v; this.drawTab(el, d); });
      onSeg(body, 'hmin', v => { st.min = +v; this.drawTab(el, d); });
      const inp = $('#hq', body);
      inp.oninput = e => { st.q = e.target.value; clearTimeout(this._t); this._t = setTimeout(() => { this.drawTab(el, d); const i = $('#hq', el); i.focus(); i.setSelectionRange(i.value.length, i.value.length); }, 180); };
    } else if (st.tab === 'fights') {
      const rows = a.encounters.filter(e => st.kind === 'all' || e.kind === st.kind);
      const mx = Math.max(1, ...rows.map(e => e.avg_dmg));
      body.innerHTML = panel('Fights', 'sword', `<div class="row mb">${seg('hkind', [['all', 'All'], ['boss', 'Bosses'], ['elite', 'Elites'], ['monster', 'Hallway']], st.kind)}
        <span class="dim small">Sorted by average HP lost</span></div>
        <table class="t"><thead><tr><th>Encounter</th><th></th><th class="r">Fought</th><th>Average HP lost</th><th class="r">Worst</th><th class="r">Turns</th><th class="r">Ended runs</th></tr></thead><tbody>
        ${rows.map(e => `<tr><td><div class="row nowrap"><img src="${e.img}" style="width:30px;height:30px;object-fit:contain" ${imgFail}><b>${esc(e.name)}</b></div></td>
          <td><span class="chip ${e.kind === 'boss' ? 'red' : e.kind === 'elite' ? 'gold' : ''}">${KIND_LABEL[e.kind] || e.kind}</span></td><td class="r num">${e.fights}</td>
          <td><div class="row nowrap" style="gap:8px"><div class="bar2"><i class="r" style="width:${e.avg_dmg / mx * 100}%"></i></div><b class="neg num" style="width:34px;text-align:right">${fmt(e.avg_dmg, 0)}</b></div></td><td class="r num">${e.max_dmg}</td><td class="r num">${fmt(e.avg_turns, 1)}</td>
          <td class="r num">${e.deaths ? `<span class="neg">${e.deaths}</span>` : '<span class="dim">0</span>'}</td></tr>`).join('')}</tbody></table>`);
      onSeg(body, 'hkind', v => { st.kind = v; this.drawTab(el, d); });
    }
  },

  async renderRun(el, id) {
    el.innerHTML = working('Reading the run…', 'hl');
    const d = await API.get('history_run?id=' + encodeURIComponent(id));
    const s = d.summary;
    themeFor(s.char);
    const fl = d.floors;
    const upg = d.deck.filter(c => c.upg).length;
    const spent = fl.reduce((t, f) => t + f.gold_spent, 0);
    el.innerHTML = `
      <div class="row mb"><a class="btn sm" href="#/history">${icon('chev', 'flip')}All runs</a><div class="spacer"></div>
        <button class="btn sm" id="cpy">${icon('copy')}Copy review</button></div>
      <div class="hero"><img class="art" src="/img/char/${s.char}" ${imgFail}>
        <div class="row" style="gap:8px">${resultChip(s.result)}<span class="chip violet">${icon('flame')}Ascension ${s.asc}</span>
          <span class="chip">${icon('flag')}Floor ${s.floor} · act ${s.act}</span><span class="chip">${icon('clock')}${hTime(s.seconds)}</span>
          ${d.badges.map(b => `<span class="chip gold">${icon('star')}${esc(b.name)}</span>`).join('')}</div>
        <h2 style="margin-top:12px">${esc(s.character)}${s.win ? ' reached the top' : s.killed_by ? ` · fell to ${esc(s.killed_by)}` : ''}</h2>
        <div class="k">${hDate(s.start)} · seed ${esc(s.seed || '')} · ${esc(s.acts.join(' → '))}</div></div>
      <div class="stats mt">
        ${stat('heart', 'red', `${s.hp}<span class="dim" style="font-size:14px">/${s.max_hp}</span>`, s.win ? 'HP at the end' : 'HP at death')}
        ${stat('layers', 'violet', s.deck, 'Cards in deck')}
        ${stat('arrowup', 'green', upg, 'Upgraded')}
        ${stat('gem', 'cyan', d.relics.length, 'Relics')}
        ${stat('coins', 'gold', spent, 'Gold spent')}
        ${stat('sword', 'blue', fl.filter(f => f.kind === 'elite').length, 'Elites')}
      </div>
      ${panel('Health over the run', 'heart', this.hpChart(fl), { cls: 'mt', sub: 'HP after each floor. The dashed line is max HP; hover a floor for details.' })}
      <div class="grid g-side mt">
        <div class="col">${panel('Review', 'sparkles', `<div class="col" style="gap:10px">${d.review.map(r => {
            const [c, ic] = TONE[r.tone] || TONE.info;
            return `<div class="callout ${c}">${icon(ic)}<div><b>${esc(r.title)}</b><br>${esc(r.text)}</div></div>`; }).join('')}</div>`,
            { sub: d.peers > 1 ? `compared with your other ${s.character.replace(/^The /, '')} runs at A${Math.max(0, s.asc - 2)}–${s.asc + 2} (${d.peers - 1})` : '' })}
          ${panel('Floor by floor', 'map', this.timeline(fl))}</div>
        <div class="col">
          ${panel('By act', 'flag', `<table class="t compact"><thead><tr><th>Act</th><th class="r">HP lost</th><th class="r">Healed</th><th class="r">Elites</th><th class="r">Cards</th><th class="r">Upg.</th><th class="r">Gold</th></tr></thead><tbody>
            ${d.acts.map(a => `<tr><td><b>${a.act}</b> <span class="dim small">${esc(s.acts[a.act - 1] || '')}</span></td><td class="r num neg">${a.dmg}</td><td class="r num pos">${a.heal}</td><td class="r num">${a.elites}</td><td class="r num">${a.cards_added}</td><td class="r num">${a.upgrades}</td><td class="r num goldc">${a.gold_spent}</td></tr>`).join('')}</tbody></table>`)}
          ${panel(`Relics · ${d.relics.length}`, 'gem', `<div class="items">${d.relics.map(r => relicIcon(r, { size: 'sm' })).join('')}</div>`)}
          ${panel(`Final deck · ${d.deck.length}`, 'layers', `<div class="col" style="gap:4px">${Object.values(d.deck.reduce((m, c) => { const k = c.id + c.upg + (c.ench || ''); (m[k] = m[k] || { c, n: 0 }).n++; return m; }, {}))
            .sort((x, y) => (x.c.type || '').localeCompare(y.c.type || '') || x.c.name.localeCompare(y.c.name))
            .map(({ c, n }) => `<div class="row nowrap">${iconName(c, esc(`${c.type || ''}${c.ench ? ' · ' + c.ench : ''} · floor ${c.floor ?? '?'}`))}<div class="spacer"></div>${n > 1 ? `<span class="chip">×${n}</span>` : ''}</div>`).join('')}</div>`)}
        </div></div>`;
    $('#cpy', el).onclick = () => copyText(d.text);
    setPageData(d, d.text, 'run-' + s.id);
  },

  hpChart(fl) {
    if (!fl.length) return '';
    const W = 1100, H = 210, L = 38, R = 12, T = 14, B = 44;
    const n = fl.length, top = Math.max(...fl.map(f => f.max_hp)) * 1.05;
    const x = i => L + (n === 1 ? 0 : i * (W - L - R) / (n - 1));
    const y = v => T + (1 - v / top) * (H - T - B);
    const hp = fl.map((f, i) => `${x(i)},${y(f.hp)}`).join(' ');
    const mx = fl.map((f, i) => `${x(i)},${y(f.max_hp)}`).join(' ');
    const area = `${x(0)},${y(0)} ${hp} ${x(n - 1)},${y(0)}`;
    let grid = '';
    for (let v = 0; v <= top; v += top > 120 ? 40 : 20) grid += `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="rgba(140,200,205,.08)"/><text x="${L - 6}" y="${y(v) + 4}" text-anchor="end" class="ax">${v}</text>`;
    let acts = '';
    fl.forEach((f, i) => { if (i && f.act !== fl[i - 1].act) acts += `<line x1="${(x(i) + x(i - 1)) / 2}" x2="${(x(i) + x(i - 1)) / 2}" y1="${T}" y2="${H - B}" stroke="rgba(240,183,101,.35)" stroke-dasharray="4 4"/><text x="${(x(i) + x(i - 1)) / 2 + 6}" y="${T + 12}" class="ax">Act ${f.act}</text>`; });
    const marks = fl.map((f, i) => {
      const low = f.max_hp && f.hp / f.max_hp <= 0.15;
      const big = f.dmg >= 25;
      const dot = f.kind === 'boss' || f.kind === 'elite' || low || i === n - 1;
      const col = f.hp <= 0 ? '#e06a5c' : low ? '#e9c25b' : f.kind === 'boss' ? '#e06a5c' : f.kind === 'elite' ? '#e9c25b' : '#f0b765';
      const tip = `Floor ${f.floor} · ${f.title}\nHP ${f.hp}/${f.max_hp}${f.dmg ? ` (−${f.dmg})` : ''}${f.heal ? ` (+${f.heal})` : ''}`;
      return `<g class="hpf"><rect x="${x(i) - (W - L - R) / n / 2}" y="${T}" width="${(W - L - R) / n}" height="${H - T}" fill="transparent"><title>${esc(tip)}</title></rect>
        ${dot ? `<circle cx="${x(i)}" cy="${y(f.hp)}" r="${f.kind === 'boss' ? 5 : 4}" fill="${col}" stroke="#0c1519" stroke-width="2" pointer-events="none"/>` : ''}
        ${big ? `<text x="${x(i)}" y="${y(f.hp) + 16}" text-anchor="middle" class="ax neg" pointer-events="none">−${f.dmg}</text>` : ''}
        <image href="${f.icon}" x="${x(i) - 9}" y="${H - B + 10}" width="18" height="18" pointer-events="none"/></g>`;
    }).join('');
    return `<svg class="hpchart" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
      <defs><linearGradient id="hpg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#e06a5c" stop-opacity=".35"/><stop offset="1" stop-color="#e06a5c" stop-opacity="0"/></linearGradient></defs>
      ${grid}${acts}<polygon points="${area}" fill="url(#hpg)"/><polyline points="${mx}" fill="none" stroke="rgba(240,183,101,.55)" stroke-width="1.5" stroke-dasharray="5 4"/>
      <polyline points="${hp}" fill="none" stroke="#e06a5c" stroke-width="2.4" stroke-linejoin="round"/>${marks}</svg>`;
  },

  timeline(fl) {
    let out = '', act = 0;
    for (const f of fl) {
      if (f.act !== act) { act = f.act; out += `<div class="tl-act">Act ${act}</div>`; }
      const bits = [];
      if (f.ancient.length) bits.push(`<div class="tl-d"><span class="lab">Blessing</span>${f.ancient.map(a => a.img ? mini({ ...a, kind: 'relic' }, { on: a.picked, off: !a.picked }) : `<span class="chip ${a.picked ? 'violet' : ''}">${esc(a.name)}</span>`).join('')}</div>`);
      if (f.cards.length) bits.push(`<div class="tl-d"><span class="lab">${f.cards.some(c => c.picked) ? 'Card' : f.type === 'unknown' ? 'Offered' : 'Skipped'}</span>${f.cards.map(c => mini(c, { on: c.picked, off: !c.picked })).join('')}</div>`);
      if (f.stock.length) bits.push(`<div class="tl-d"><span class="lab">For sale</span>${f.stock.map(c => mini(c, { on: c.picked, off: !c.picked })).join('')}</div>`);
      const rel = f.relics.filter(r => r.picked || f.type === 'shop');
      if (rel.length) bits.push(`<div class="tl-d"><span class="lab">${f.type === 'shop' ? 'Relics' : 'Relic'}</span>${rel.map(r => mini(r, { on: r.picked, off: !r.picked })).join('')}</div>`);
      if (f.potions.length) bits.push(`<div class="tl-d"><span class="lab">Potion</span>${f.potions.map(r => mini(r, { on: r.picked, off: !r.picked })).join('')}</div>`);
      if (f.choices.length) bits.push(`<div class="tl-d"><span class="lab">Chose</span>${f.choices.map(c => `<span class="chip violet">${esc(c)}</span>`).join(`<span class="dim">→</span>`)}</div>`);
      if (f.rest.length) bits.push(`<div class="tl-d"><span class="lab">Rest</span>${f.rest.map(c => `<span class="chip ${c === 'Smith' ? 'green' : c === 'Heal' ? 'red' : ''}">${icon(c === 'Smith' ? 'arrowup' : c === 'Heal' ? 'heart' : 'star')}${esc(c)}</span>`).join('')}</div>`);
      const ch = [];
      f.upgraded.forEach(c => ch.push(`<span class="chip green">${icon('arrowup')}${esc(c.name)}</span>`));
      f.gained.forEach(c => ch.push(`<span class="chip">${icon('plus')}${esc(c.name)}</span>`));
      f.removed.forEach(c => ch.push(`<span class="chip red">${icon('scissors')}${esc(c.name)}</span>`));
      f.transformed.forEach(t => ch.push(`<span class="chip violet">${icon('refresh')}${esc(t.from.name)} → ${esc(t.to.name)}</span>`));
      f.enchanted.forEach(t => ch.push(`<span class="chip cyan">${icon('sparkles')}${esc(t.card.name)}: ${esc(t.ench)}</span>`));
      f.stolen_back.forEach(c => ch.push(`<span class="chip dim">${esc(c.name)} stolen &amp; won back</span>`));
      f.relics_lost.forEach(c => ch.push(`<span class="chip red">${icon('minus')}${esc(c.name)}</span>`));
      f.potion_used.forEach(c => ch.push(`<span class="chip gold" title="Potion used">${icon('flask')}Drank ${esc(c.name)}</span>`));
      f.bought_potions.forEach(c => ch.push(`<span class="chip">${icon('bag')}${esc(c.name)}</span>`));
      if (f.gold_spent) ch.push(`<span class="chip gold">${icon('coins')}−${f.gold_spent} gold</span>`);
      if (ch.length) bits.push(`<div class="tl-d">${ch.join('')}</div>`);
      const hpP = f.max_hp ? Math.max(0, f.hp / f.max_hp * 100) : 0;
      const mons = [...new Set(f.monsters)];
      const sub = [mons.length && f.kind !== 'boss' && !(mons.length === 1 && mons[0] === f.title) ? esc(mons.join(', ')) : '', f.turns ? `${f.turns} turns` : ''].filter(Boolean).join(' · ');
      out += `<div class="tl-row k-${f.kind}"><div class="tl-n">${f.floor}</div><img class="tl-i" src="${f.icon}" ${imgFail}>
        <div class="tl-m"><div class="row nowrap" style="gap:8px"><b>${esc(f.title)}</b>${sub ? `<span class="dim small">${sub}</span>` : ''}<div class="spacer"></div>
          ${f.dmg ? `<span class="neg num small">−${f.dmg}</span>` : ''}${f.heal && f.floor > 1 ? `<span class="pos num small">+${f.heal}</span>` : ''}${f.max_hp_change ? `<span class="chip violet" style="padding:0 6px">${f.max_hp_change > 0 ? '+' : ''}${f.max_hp_change} max</span>` : ''}
          <span class="num small" style="width:62px;text-align:right">${f.hp}/${f.max_hp}</span></div>
          <div class="hpbar thin"><i style="width:${hpP}%"></i></div>${bits.join('')}</div></div>`;
    }
    return `<div class="timeline">${out}</div>`;
  },
});

/* ================= TIER LISTS ================= */
definePage({
  id: 'tiers', title: 'Tier Lists', group: 'LEARN', icon: 'trophy', sub: 'Tier lists for every character and ascension, from our simulations and MetaBot win rates',
  sec: null, q: '', asc: null, char: null,
  async render(el) {
    if (hashQ().get('asc')) this.asc = +hashQ().get('asc');
    if (hashQ().get('char')) this.char = hashQ().get('char');
    if (this.asc === null) this.asc = App.run && App.run.found ? App.run.asc : 0;
    if (this.char === null) this.char = (App.run && App.run.found && App.run.char) || 'defect';
    el.innerHTML = working('Loading tier lists…', 'tl');
    themeFor(this.char);
    const t = await API.get(`tiers?asc=${this.asc}&char=${this.char}`);
    App.tiers[this.asc] = t;
    if (!this.sec || (t.sections && !t.sections[this.sec])) this.sec = this.char;
    const CN = c => c[0].toUpperCase() + c.slice(1);
    const ascSel = `<select class="input" id="asc">${Array.from({ length: 11 }, (_, i) => `<option value="${i}" ${i === this.asc ? 'selected' : ''}>Ascension ${i}</option>`).join('')}</select>`;
    const charSel = `<select class="input" id="tchar">${(t.characters || ['defect']).map(c => `<option value="${c}" ${c === this.char ? 'selected' : ''}>${CN(c)}</option>`).join('')}</select>`;
    const ctrl = `<div class="row">${charSel}${ascSel}
      <button class="btn" id="anal">${icon('cpu')}Run full analysis</button><button class="btn ghost" id="mb">${icon('refresh')}Refresh MetaBot</button>
      <div class="spacer"></div>${t.missing ? '' : `<span class="dim small">${t.stale ? '<span class="goldc">The simulator or game has changed since. Run it again for fresh numbers · </span>' : ''}Analysis from ${new Date(t.time * 1000).toLocaleString()} · ${Math.round(t.secs / 60)} min</span>`}</div>`;
    if (t.missing) {
      el.innerHTML = ctrl + `<div class="panel mt">${emptyState('spire', `No ${CN(this.char)} analysis for ascension ${this.asc} yet`, `The full analysis tests every ${CN(this.char)} card and colorless card, every upgrade, about 400 card pairs, every potion and about 170 combat relics against each act's enemies, and searches for the best deck. Then it blends the results with MetaBot win rates. It takes around 10 minutes.`, `<button class="btn primary" id="anal2">${icon('cpu')}Run it now</button>`)}</div>`;
    } else {
      const secs = [[this.char, CN(this.char)], ['colorless', 'Colorless'], ['relics', 'Relics'], ['potions', 'Potions']]
        .concat((t.characters || []).filter(c => c !== this.char).map(c => [c, CN(c) + ' <span class="dim">(MetaBot)</span>']));
      el.innerHTML = ctrl + `<div class="row mt">${seg('sec', secs.filter(([k]) => t.sections[k]), this.sec)}<div class="spacer"></div>
        <div class="picker" style="width:260px"><div class="pi">${icon('search')}<input id="tq" placeholder="Filter by name or text…" value="${esc(this.q)}"></div></div></div>
        <div class="grid g-side mt"><div id="tierRows"></div><div class="col" id="tierSide"></div></div>
        <div class="footer-note">Tiers are 70% our simulation and 30% MetaBot win rates (counted less for rarely picked items). Non-combat relics and the other characters' tabs here use MetaBot only; pick a character in the menu above for its own simulated list.
        ~ marks cards the simulator only partly models. Win and pick rates come from <a href="https://metabot.gg/en/slay-the-spire-2" target="_blank">MetaBot.GG</a> (${t.metabot_count} entries).</div>`;
      onSeg(el, 'sec', v => { this.sec = v; this.drawRows(el, t); });
      $('#tq', el).oninput = e => { this.q = e.target.value; this.drawRows(el, t); };
      this.drawRows(el, t);
      $('#tierSide', el).innerHTML = panel('Best synergies', 'sparkles', `<div class="col">${t.synergy.slice(0, 12).map(s =>
        `<div class="row nowrap">${iconName(s.a)}<span class="dim">+</span>${iconName(s.b)}<div class="spacer"></div><span class="chip green">${sgn(s.syn)}</span></div>`).join('')}</div>`, { sub: 'extra HP/fight together' }) +
        panel('Best deck from the starter', 'wand', `<div class="col">${t.best_deck.history.map((h, i) => `<div class="row nowrap"><span class="lrow" style="padding:0"><span class="n">${i}</span></span>
        ${h.card ? iconName(h.card, esc(h.step)) : `<b>${esc(h.step)}</b>`}<div class="spacer"></div><span class="dim small">${fmt(h.hp)} HP/fight</span></div>`).join('')}</div>`);
    }
    setPageData(t.missing ? t : { char: this.char, asc: t.asc, time: t.time, sections: t.sections, synergy: t.synergy, best_deck: t.best_deck }, t.report || '', `tiers-${this.char}-a${this.asc}`);
    $('#asc', el).onchange = e => { this.asc = +e.target.value; this.render(el); };
    $('#tchar', el).onchange = e => { this.char = e.target.value; this.sec = this.char; this.render(el); };
    const anal = async () => {
      if (!confirm(`Run the full ${CN(this.char)} analysis for ascension ${this.asc}? It takes about 10 minutes and uses all CPU cores (the app stays usable).`)) return;
      toast('Full analysis started. You can keep using the app.', 'info');
      try { await runJob('analysis', { asc: this.asc, char: this.char }); toast('Analysis finished', 'ok'); } catch (e) { }
      if (App.page.id === 'tiers') this.render(el);
    };
    $('#anal', el).onclick = anal;
    if ($('#anal2', el)) $('#anal2', el).onclick = anal;
    $('#mb', el).onclick = async () => { toast('Refreshing MetaBot stats in the background. This takes a few minutes.', 'info'); try { const r = await runJob('metabot', {}); toast(`MetaBot: ${r.count} entries`, 'ok'); } catch (e) { } };
  },
  drawRows(el, t) {
    const q = this.q.toLowerCase();
    const items = (t.sections[this.sec] || []).filter(x => !q || x.name.toLowerCase().includes(q) || (x.text || '').toLowerCase().includes(q));
    const tiers = ['S', 'A', 'B', 'C', 'D', 'F'];
    $('#tierRows', el).innerHTML = tiers.map(tr => {
      const xs = items.filter(x => x.tier === tr);
      if (!xs.length) return '';
      return `<div class="tier-row t${tr}"><div class="tl">${tr}</div><div class="ti">${xs.map(x => {
        const card = x.kind === 'card';
        return `<div class="tile" style="${rcVar(x.rarity)}" data-tip="${x.id}|0" data-item="${x.id}|0"><div class="tm ${card ? '' : 'icon'}">
          <img loading="lazy" src="${x.img || ''}" ${imgFail}>${x.cover && x.cover !== 'full' ? `<span class="warn">~</span>` : ''}</div><div class="tn">${esc(x.name)}</div></div>`;
      }).join('')}</div></div>`;
    }).join('') || `<div class="panel">${emptyState('search', 'Nothing matches', 'Try another name.')}</div>`;
  },
});

/* ================= GAME UPDATES ================= */
const PATCH_ST = { check: ['red', 'alert', 'May be off'], not_modelled: ['gold', 'info', 'Not modelled'],
                   auto: ['green', 'check', 'Picked up'], info: ['', 'info', 'Not simulated'], removed: ['', 'x', 'Removed'] };
definePage({
  id: 'patch', title: 'Game Updates', group: 'LEARN', icon: 'flag', sub: 'What the last Slay the Spire 2 update changed, and what the simulator picked up by itself',
  st: { show: 'all', kind: 'all' },
  async render(el) {
    el.innerHTML = working('Comparing game versions…', 'pl');
    const d = await API.get('patch');
    setPageData(d, '', 'game-update');
    if (!d.found) {
      el.innerHTML = `<div class="panel">${emptyState('spire', 'No game update seen yet',
        'When Slay the Spire 2 updates, Spire Companion rebuilds its card data from your game and lists here everything that changed: new numbers it picks up by itself, and anything the simulator may not follow yet.')}</div>`;
      return;
    }
    if (!d.seen) { API.post('patch/seen', {}).catch(() => {}); if (App.status && App.status.patch) App.status.patch.seen = true; }
    const st = this.st, c = d.counts;
    el.innerHTML = `
      <div class="stats">
        ${stat('alert', 'red', c.check, 'May be simulated wrongly')}${stat('info', 'gold', c.not_modelled, 'New, not modelled')}
        ${stat('check', 'green', c.auto, 'Picked up automatically')}${stat('layers', 'blue', c.info + c.removed, 'Other changes')}
      </div>
      <div class="row mt">${seg('pshow', [['all', 'Everything'], ['off', 'May be off'], ['auto', 'Picked up']], st.show)}
        ${seg('pkind', [['all', 'All'], ['cards', 'Cards'], ['relics', 'Relics'], ['potions', 'Potions']], st.kind)}
        <div class="spacer"></div><span class="dim small">${d.from ? esc(d.from) + ' → ' : ''}${esc(d.to)} · ${new Date(d.time * 1000).toLocaleDateString()}</span></div>
      <div id="prows" class="col mt"></div>
      <div class="footer-note">Spire Companion reads every number from your installed game, so new numbers are used straight away. What it can't
        know by itself is a card or relic that now <i>does</i> something different: those are marked “patched” across the app until a
        Spire Companion update covers them.</div>`;
    const draw = () => {
      const rows = d.rows.filter(r => (st.kind === 'all' || r.kind === st.kind) &&
        (st.show === 'all' || (st.show === 'off' ? ['check', 'not_modelled'].includes(r.status) : r.status === 'auto')));
      $('#prows', el).innerHTML = rows.map(r => {
        const [col, ic, lab] = PATCH_ST[r.status];
        const txt = r.text.map(p => p.op === 'same' ? esc(p.t) : `<span class="${p.op === 'add' ? 'ins' : 'del'}">${esc(p.t)}</span>`).join('');
        return `<div class="opt patchrow"><div class="oh">${r.item && r.item.img ? iconName(r.item, esc(r.kind.slice(0, -1))) : `<b>${esc(r.name)}</b>`}
          <div class="spacer"></div>${r.change === 'new' ? '<span class="chip violet">New</span>' : ''}<span class="chip ${col}">${icon(ic)}${lab}</span></div>
          ${txt ? `<p class="otxt">${txt}</p>` : ''}
          ${r.numbers.length ? `<div class="parts">${r.numbers.map(n => `<span class="chip">${esc(n)}</span>`).join('')}</div>` : ''}
          <div class="note">${esc(r.why)}</div></div>`;
      }).join('') || `<div class="panel">${emptyState('search', 'Nothing here', 'Try another filter.')}</div>`;
    };
    onSeg(el, 'pshow', v => { st.show = v; draw(); });
    onSeg(el, 'pkind', v => { st.kind = v; draw(); });
    draw();
  },
});

/* ================= MAP READER ================= */
definePage({
  id: 'mapreader', title: 'Map Reader', group: 'LEARN', icon: 'image', sub: 'Turn a screenshot of any act map into text and JSON',
  async render(el) {
    const res = App.results.map;
    el.innerHTML = `<div class="drop" id="drop">${icon('upload')}<h3 style="margin:10px 0 4px;color:var(--text)">Drop a map screenshot here</h3>
      <div>or click to choose a file, or press <kbd style="margin:0">Ctrl V</kbd> to paste one</div><input type="file" id="file" accept="image/*" hidden></div>
      <div id="mres" class="mt"></div>`;
    const drop = $('#drop', el), file = $('#file', el);
    const go = async (blob, name) => {
      const data = await new Promise(r => { const fr = new FileReader(); fr.onload = () => r(fr.result); fr.readAsDataURL(blob); });
      $('#mres', el).innerHTML = working('Reading the map', 'mlog');
      try { await runJob('map', { image: data, name }); } catch (e) { $('#mres', el).innerHTML = errorBox(e); return; }
      if (App.page.id === 'mapreader') this.drawRes(el);
    };
    drop.onclick = () => file.click();
    file.onchange = () => file.files[0] && go(file.files[0], file.files[0].name);
    drop.ondragover = e => { e.preventDefault(); drop.classList.add('over'); };
    drop.ondragleave = () => drop.classList.remove('over');
    drop.ondrop = e => { e.preventDefault(); drop.classList.remove('over'); const f = e.dataTransfer.files[0]; f && go(f, f.name); };
    this.onPaste = e => { if (App.page.id !== 'mapreader') return; const it = [...(e.clipboardData || {}).items || []].find(i => i.type.startsWith('image/')); if (it) go(it.getAsFile(), 'pasted screenshot'); };
    if (!this.pasteBound) { document.addEventListener('paste', e => this.onPaste && this.onPaste(e)); this.pasteBound = true; }
    if (res) this.drawRes(el); else setPageData(null);
  },
  drawRes(el) {
    const res = App.results.map;
    setPageData(res.map, res.text, 'map');
    $('#mres', el).innerHTML = `<div class="grid g2">${panel('What was read', 'image', `<img src="${res.debug}" style="width:100%;border-radius:10px">`, { sub: res.summary })}
      ${panel('As text', 'book', `<pre class="code" style="max-height:640px">${esc(res.text)}</pre>`, { actions: `<button class="btn sm" id="cpy">${icon('copy')}Copy</button>` })}</div>`;
    $('#cpy', el).onclick = () => copyText(res.text);
  },
});

/* tier data for chips elsewhere (card picker, detail popups) */
document.addEventListener('run-updated', async () => {
  const a = App.run && App.run.found ? App.run.asc : null;
  if (a !== null && !App.tiers[a]) { try { App.tiers[a] = await API.get('tiers?asc=' + a); } catch (e) { } }
});

/* ================= SETTINGS ================= */
definePage({
  id: 'settings', title: 'Settings', group: 'APP', icon: 'sliders', sub: 'Search depth, precision, CPU use, folders and automation',
  async render(el) {
    el.innerHTML = working('Loading settings…', 'stl');
    const d = await API.get('settings');
    this.d = d;
    const st = d.settings;
    const dep = d.depths.find(x => x.depth === st.depth) || d.depths[3];
    const bench = d.benchmark;
    const bRow = x => bench && bench.rows.find(r => r.depth === x);
    const depthTicks = d.depths.map(x => `<div class="dtick ${x.depth === st.depth ? 'on' : ''}" data-depth="${x.depth}"><b>${x.depth}</b><span>${esc(x.name)}</span></div>`).join('');
    const pathRow = (key, label, found, hint) => `<div class="pathrow">
        <div class="row nowrap" style="gap:8px"><b style="width:120px">${label}</b>
          <input class="input" id="p_${key}" placeholder="Automatic" value="${esc(st[key] || '')}" style="flex:1;min-width:0">
          <button class="btn sm" data-browse="${key}">${icon('search')}Browse</button>
          <button class="btn sm ghost" data-clear="${key}" title="Back to automatic">${icon('x')}</button></div>
        <div class="small mt-s ${found ? 'pos' : 'neg'}" style="padding-left:128px">${found ? icon('check') + ' ' + esc(found) : icon('alert') + ' ' + esc(hint)}</div></div>`;
    el.innerHTML = `
      <div class="grid g-side">
        <div class="col">
          ${panel('Engine depth', 'cpu', `
            <p class="muted small" style="margin-top:-4px">How far ahead the combat bot thinks in every simulated fight. Higher depths play more like a strong player but take longer. Every tool in the app uses this setting.</p>
            <div class="dticks">${depthTicks}</div>
            <input type="range" min="1" max="7" step="1" value="${st.depth}" id="depth" class="slider">
            <div class="depthcard mt-s"><div class="row nowrap" style="gap:12px"><div class="dnum">${st.depth}</div>
              <div style="min-width:0"><div style="font:800 18px var(--font-d)">${esc(dep.name)}</div><div class="small muted">${esc(dep.text)}</div></div><div class="spacer"></div>
              ${bRow(st.depth) ? `<div class="col" style="gap:4px;align-items:flex-end"><span class="chip ${bRow(st.depth).vs_depth1 < -0.005 ? 'green' : ''}">${sgn(bRow(st.depth).vs_depth1 * 100, 1)}% HP lost vs depth 1</span>
                <span class="chip">${bRow(st.depth).speed_vs_depth1 ? fmt(1 / bRow(st.depth).speed_vs_depth1, 1) + '× time' : ''}</span></div>` : ''}</div></div>`,
            { sub: 'default: 4, Strategic' })}
          ${panel('Precision', 'target', `
            <p class="muted small" style="margin-top:-4px">How many fights each option gets. More fights mean less noise: 4× the fights halves the ± range.</p>
            ${seg('prec', d.precisions.map(p => [String(p.value), `${p.name} <span class="dim">×${p.value}</span>`]), String(st.precision))}
            <div class="mt">${toggle('screen', 'Screen first: take a quick look at every option, then use full precision only on the front-runners (shop and card picks). About twice as fast.', st.screening)}</div>`)}
          ${panel('CPU', 'cpu', `
            <div class="row nowrap" style="gap:12px"><b style="width:120px">Worker threads</b>
              <input type="range" min="0" max="${d.cpus}" step="1" value="${st.threads}" id="threads" class="slider" style="flex:1">
              <span class="chip" id="thrLbl" style="width:120px;justify-content:center">${st.threads ? st.threads + ' of ' + d.cpus : 'Auto (' + d.threads_auto + ')'}</span></div>
            <p class="small dim">Auto uses every core but one, so the game stays smooth. Lower it if the game stutters while a simulation runs.</p>
            ${d.frozen ? '' : `<div class="row nowrap mt" style="gap:12px"><b style="width:120px">Python engine</b>
              ${seg('eng', [['cpython', 'CPython'], ['pypy', 'PyPy' + (d.pypy_installed ? '' : ' (not installed)')]], st.engine)}
              <span class="small dim">PyPy runs route simulations about twice as fast once it warms up. The results are the same.</span></div>`}
            ${d.engine_note ? `<div class="callout warn mt-s">${icon('alert')}<div>PyPy stopped during this session (${esc(d.engine_note)}), so simulations are running on CPython until you restart the app.</div></div>` : ''}`)}
          ${panel('Folders', 'map', `
            <p class="muted small" style="margin-top:-4px">Found automatically on Windows, Linux, Steam Deck/Proton and macOS. Set them here if your saves or the game live somewhere else.</p>
            ${pathRow('save_dir', 'Saves', d.paths.save ? `Current run: ${d.paths.save}` + (d.paths.runs ? ` · ${d.paths.runs} finished runs` : '') : '', 'No current_run.save found. Start a run, or choose your SlayTheSpire2 save folder.')}
            ${pathRow('game_dir', 'Game', d.paths.game, 'Slay the Spire 2 not found. Choose its install folder (the one with SlayTheSpire2.pck).')}`)}
        </div>
        <div class="col">
          ${panel('Benchmark', 'zap', `
            <p class="muted small" style="margin-top:-4px">Plays the same fights at every depth with ${bench ? esc(bench.deck) : 'your current deck'}, so you can see how much HP each depth loses and how fast it runs on this PC.</p>
            <button class="btn primary" id="bench">${icon('play')}${bench ? 'Run again' : 'Run benchmark'}</button>
            <div id="benchOut" class="mt">${bench ? this.benchTable(bench, st.depth) : ''}</div>`)}
          ${panel('Automation', 'refresh', `<div class="col" style="gap:10px">
            ${toggle('aStrat', 'Plan the route strategy automatically when I move (Overview + Routes)', App.settings.autoStrategy !== false)}
            ${toggle('aRoutes', 'Re-run “Every path” when I move on the map', App.settings.autoRoutes !== false)}</div>`)}
          <div id="modPanel">${this.modPanel(d)}</div>
          <div id="updPanel">${this.updatePanel(d)}</div>
          ${panel('About', 'info', `<div class="small muted">Spire Companion ${esc(d.version || '')} · running on ${esc(d.engine)}${d.engine_note ? ' (PyPy stopped)' : ''} · ${d.cpus} CPU cores.<br>Your settings and caches are kept in <code>${esc(d.data_dir || 'data')}</code>.</div>`)}
        </div>
      </div>`;
    const save = async (patch, msg) => {
      const r = await API.post('settings', patch);
      this.d = r; App.results = {}; App._strat = null;
      if (msg) toast(msg, 'ok');
      return r;
    };
    const depth = $('#depth', el);
    depth.oninput = () => { $$('.dtick', el).forEach(t => t.classList.toggle('on', +t.dataset.depth === +depth.value)); };
    depth.onchange = async () => { await save({ depth: +depth.value }, `Depth ${depth.value} · ${d.depths[depth.value - 1].name}`); this.render(el); };
    $$('.dtick', el).forEach(t => t.onclick = async () => { await save({ depth: +t.dataset.depth }, `Depth ${t.dataset.depth}`); this.render(el); });
    onSeg(el, 'prec', v => save({ precision: +v }, `Precision ×${v}`));
    $('#screen', el).onchange = e => save({ screening: e.target.checked }, e.target.checked ? 'Screening on' : 'Screening off');
    const thr = $('#threads', el);
    thr.oninput = () => { $('#thrLbl', el).textContent = +thr.value ? `${thr.value} of ${d.cpus}` : `Auto (${d.threads_auto})`; };
    thr.onchange = () => save({ threads: +thr.value }, 'Worker threads saved');
    onSeg(el, 'eng', v => { if (v === 'pypy' && !d.pypy_installed) return toast('PyPy is not installed (data/pypy)', 'err'); save({ engine: v }, `Engine: ${v}`); });
    $$('[data-browse]', el).forEach(b => b.onclick = async () => {
      toast('Choose the folder in the window that just opened', 'info');
      const r = await API.post('browse', { title: b.dataset.browse === 'save_dir' ? 'Your Slay the Spire 2 save folder' : 'Your Slay the Spire 2 install folder' });
      if (r.path) { await save({ [b.dataset.browse]: r.path }, 'Folder saved'); this.render(el); }
    });
    $$('[data-clear]', el).forEach(b => b.onclick = async () => { await save({ [b.dataset.clear]: '' }, 'Back to automatic'); this.render(el); });
    ['save_dir', 'game_dir'].forEach(k => { const i = $('#p_' + k, el); i.onchange = async () => { await save({ [k]: i.value }, 'Folder saved'); this.render(el); }; });
    $('#aStrat', el).onchange = e => { App.settings.autoStrategy = e.target.checked; App.save(); };
    $('#aRoutes', el).onchange = e => { App.settings.autoRoutes = e.target.checked; App.save(); };
    $('#bench', el).onclick = async () => {
      $('#benchOut', el).innerHTML = working('Playing the same fights at every depth', 'blog2');
      try { const r = await runJob('benchmark', {}, { onLog: logTo('blog2') }); $('#benchOut', el).innerHTML = this.benchTable(r, this.d.settings.depth); }
      catch (e) { $('#benchOut', el).innerHTML = errorBox(e); }
    };
    this.bindUpdates(el);
    this.bindMod(el);
    if (hashQ().get('sec') === 'updates') setTimeout(() => { const u = $('#updates', el); u && u.scrollIntoView({ behavior: 'smooth', block: 'center' }); }, 50);
    setPageData(d, '', 'settings');
  },
  modPanel(d) {
    const m = d.mod || {}, L = d.link || {};
    const mins = L.last ? Math.max(0, Math.round((Date.now() / 1000 - L.last) / 60)) : null;
    let state;
    if (!m.game_found) state = `<span class="neg">${icon('alert')} Slay the Spire 2 wasn't found. Set its folder under Folders.</span>`;
    else if (!m.installed && !m.available) state = `<span class="dim">This copy of the app doesn't include the mod${d.frozen ? '' : ' (build it with <code>python tools/build_mod.py</code>)'}.</span>`;
    else if (!m.installed) state = `<span class="dim">Not installed.</span>`;
    else if (L.connected) state = `<span class="pos">${icon('check')} Installed (v${esc(m.installed)}) and working: the game last asked for advice ${mins ? mins + ' min ago' : 'just now'}.</span>`;
    else state = `<span>${icon('check')} Installed (v${esc(m.installed)}). Start the game (or restart it if it's running) and accept its mods warning the first time.</span>`;
    const btn = m.available && (!m.installed || m.update)
      ? `<button class="btn primary" id="modInstall">${icon('download')}${m.update ? `Update the mod to v${esc(m.available)}` : 'Install the mod'}</button>` : '';
    const rm = m.installed ? `<button class="btn ghost" id="modRemove">${icon('trash')}Remove it</button>` : '';
    return panel('In-game advice', 'sparkles', `<div class="col" style="gap:10px">
      <p class="muted small" style="margin:0">A small mod for the game's own mod loader that puts Spire Companion's advice on the game's own screens:
        what each card reward is worth to your deck, what to buy in a shop, the best option in events and Ancient blessings,
        which option to take at rest sites, which room to take next on the map, and each card's tier, fit and upgrade or remove advice in your deck view. It only reads the game, changes nothing, and doesn't affect co-op.
        Spire Companion has to be running.</p>
      <div class="small">${state}</div>${btn || rm ? `<div class="row" style="gap:8px">${btn}${rm}</div>` : ''}
      <div id="modOut"></div>
      <p class="small dim" style="margin:0">While any mod is loaded the game keeps separate “modded” saves (it copies your saves over the first time);
        Spire Companion reads whichever you played last. Remove the mod to go back.</p></div>`, { id: 'mod' });
  },
  bindMod(el) {
    const redraw = async () => { this.d = await API.get('settings'); $('#modPanel', el).innerHTML = this.modPanel(this.d); this.bindMod(el); };
    const act = (id, ep, ok) => { const b = $(id, el); if (b) b.onclick = async () => {
      b.disabled = true;
      try { await API.post(ep, {}); toast(ok, 'ok'); await redraw(); }
      catch (e) { $('#modOut', el).innerHTML = errorBox(e); b.disabled = false; }
    }; };
    act('#modInstall', 'mod/install', 'Mod installed: restart the game to load it');
    act('#modRemove', 'mod/remove', 'Mod removed: restart the game');
  },
  updatePanel(d) {
    const u = d.update, st = d.settings;
    let status;
    if (!d.update_repo && (!u || u.error)) status = `<span class="dim">This copy has no release page set, so it doesn't check for updates.</span>`;
    else if (!u) status = `<span class="dim">${st.check_updates ? 'Checking shortly after start-up.' : 'Not checked yet.'}</span>`;
    else if (u.error) status = `<span class="neg">${icon('alert')} Couldn't check: ${esc(u.error)}</span>`;
    else if (!u.available) status = `<span class="pos">${icon('check')} You're on the latest version.</span>`;
    else status = `<div class="callout good">${icon('sparkles')}<div><b>Version ${esc(u.version)} is available</b>${u.prerelease ? ' (beta)' : ''}.
        ${u.url ? `<a href="${esc(u.url)}" target="_blank" rel="noopener">What's new</a>` : ''}
        ${u.can_install ? '' : `<br><span class="small">${esc(u.reason || '')}</span>`}</div></div>`;
    const install = u && u.available && u.can_install
      ? `<button class="btn primary" id="updInstall">${icon('arrowup')}Install ${esc(u.version)} and restart</button>`
      : u && u.available && u.url ? `<a class="btn primary" href="${esc(u.url)}" target="_blank" rel="noopener">${icon('arrowup')}Open the download page</a>` : '';
    return panel('Updates', 'refresh', `<div class="col" style="gap:10px">
      <div class="row nowrap small"><span class="muted">This is version <b>${esc(d.version)}</b></span><div class="spacer"></div>
        ${d.update_repo ? `<button class="btn sm" id="updCheck">${icon('refresh')}Check now</button>` : ''}</div>
      ${toggle('updAuto', 'Check for updates when the app starts', st.check_updates)}
      <div class="small">${status}</div>${install ? `<div>${install}</div>` : ''}
      <div id="updOut"></div>
      <p class="small dim" style="margin:0">One request to GitHub, a few seconds after start-up. An update is only installed when you press
        Install, and only if its signature matches the release key built into this app. Your settings and caches are kept.</p></div>`,
      { id: 'updates' });
  },
  bindUpdates(el) {
    const redraw = async () => { this.d = await API.get('settings'); $('#updPanel', el).innerHTML = this.updatePanel(this.d); this.bindUpdates(el); };
    const auto = $('#updAuto', el);
    if (auto) auto.onchange = async e => { await API.post('settings', { check_updates: e.target.checked }); toast(e.target.checked ? 'Update checks on' : 'Update checks off', 'ok'); };
    const chk = $('#updCheck', el);
    if (chk) chk.onclick = async () => { chk.disabled = true; await API.post('update/check', {}); await redraw(); };
    const ins = $('#updInstall', el);
    if (ins) ins.onclick = async () => {
      const v = this.d.update.version;
      if (!confirm(`Install Spire Companion ${v}? The app downloads it, checks its signature, then closes and reopens on the new version.`)) return;
      $('#updOut', el).innerHTML = working(`Downloading ${v}`, 'ulog');
      try { await runJob('update', {}, { onLog: logTo('ulog') }); } catch (e) { $('#updOut', el).innerHTML = errorBox(e); return; }
      document.body.insertAdjacentHTML('beforeend', `<div class="restarting"><div>${spireArt()}<h2>Updating to ${esc(v)}</h2>
        <p>Spire Companion is closing and will reopen on the new version in a few seconds.</p></div></div>`);
    };
  },
  benchTable(b, cur) {
    const mx = Math.max(...b.rows.map(r => Math.abs(r.vs_depth1)), 0.01);
    return `<table class="t compact"><thead><tr><th>Depth</th><th class="r">HP lost/fight</th><th>Strength</th><th class="r">Fights/s</th></tr></thead><tbody>
      ${b.rows.map(r => `<tr class="${r.depth === cur ? 'on' : ''}"><td><b>${r.depth}</b> <span class="dim small">${esc(r.name)}</span></td><td class="r num">${fmt(r.hp_lost, 2)}</td>
        <td style="min-width:110px">${vbar(-r.vs_depth1 * 100, mx * 100, { text: sgn(r.vs_depth1 * 100, 1) + '%' })}</td><td class="r num">${fmt(r.fights_per_sec, 0)}</td></tr>`).join('')}</tbody></table>
      <div class="small dim mt-s">${b.fights} fights per depth · ${fmt(b.secs, 0)} s · fights/s is per CPU core.</div>`;
  },
});


/* Draft Room: one read of the whole draft, filtered and drawn on the phone.
   Every pick, retention and trade is previewed and decided by the server. */
(() => {
'use strict';
const tg = window.Telegram?.WebApp;
const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const ROLES = [['BAT','Batsman','Batters'],['BOWL','Bowler','Bowlers'],['AR','All-rounder','All-rounders'],['WK','Wicket Keeper','Keepers']];
const code = role => (ROLES.find(r => r[1] === role) || ROLES[0])[0];
const money = v => v == null ? 'No price' : '₹' + (Number(v) / 100).toLocaleString('en-IN', {maximumFractionDigits:2}) + ' Cr';
const FRESH = {q:'', role:'', status:'pool', min:'', max:'', cost:'', prev:'', version:'', star:false, afford:false, sort:'rating'};
let D = null, tab = 'home', filters = {...FRESH}, more = false, shown = 40, teamId = null, teamView = '', csrf = '';
let deal = {mine:null, theirs:null, other:null}, compareId = null, sheet = null, confirming = null, busy = false, timer = null, reads = 0, skew = 0, focusBack = null;
let season = Number(new URLSearchParams(location.search).get('season') || (tg?.initDataUnsafe?.start_param || '').match(/^draft_(\d+)/)?.[1] || 0) || null;

/* ── data ── */
const player = id => D.byId.get(Number(id));
const team = id => D.teams.find(t => t.id === Number(id));
const mine = () => D.teams.find(t => t.mine);
const starred = p => D.starred.includes(p.pid);
const squad = id => D.players.filter(p => p.team === id).sort((a, b) => b.rating - a.rating || a.name.localeCompare(b.name));
const former = id => D.players.filter(p => p.prev === id && p.status !== 'out').sort((a, b) => b.rating - a.rating || a.name.localeCompare(b.name));
const live = () => D.season.status === 'live';
const band = p => D.preseason.bands.find(b => b[0] <= p.rating && p.rating <= b[1]);
const kept = (id, b) => D.players.filter(p => p.team === id && p.retained && (!b || b[0] <= p.rating && p.rating <= b[1])).length;
const full = p => { const b = band(p); return !b || kept(p.prev, b) >= b[2]; };
const canKeep = p => D.preseason.open && p.status === 'pool' && p.keep != null && !!team(p.prev)?.mine && !full(p);

async function call(path, body) {
  const headers = {'Content-Type':'application/json'};
  if (tg?.initData) headers.Authorization = 'tma ' + tg.initData;
  else if (csrf) headers['X-CSRF-Token'] = csrf;
  const stop = new AbortController(), wait = setTimeout(() => stop.abort(), 45000);
  try {
    const r = await fetch(path, {method:'POST', credentials:'same-origin', headers, signal:stop.signal, body:JSON.stringify({season_id:season, ...body})});
    const data = await r.json().catch(() => null);
    return data && typeof data === 'object' ? data : {ok:false, message:'The draft server is not answering. Try again in a moment.'};
  } catch (_) { return {ok:false, offline:true, message:'No connection to the draft server. Check your internet and try again.'}; }
  finally { clearTimeout(wait); }
}

async function load(force) {
  const asked = season, turn = ++reads;
  const r = await call('/api/draft-room', D && !force ? {version:D.version} : {});
  if (turn !== reads || asked !== season) return; // A newer read is on its way.
  clearTimeout(timer); timer = setTimeout(load, document.hidden ? 30000 : r.ok ? 6000 : 15000);
  if (r.now) skew = Date.parse(r.now) - Date.now();
  if (r.unchanged) return;
  if (!r.ok) { if (!D || r.error === 'forbidden' || r.error === 'login') fail(r.message); return; }
  if (!r.season) { D = null; fail(r.message); return; }
  const first = !D || D.season.id !== r.season.id;
  D = r; D.byId = new Map(D.players.map(p => [p.id, p])); season = D.season.id;
  if (first) { teamId = null; teamView = ''; deal = {mine:null, theirs:null, other:null}; if (tab === 'home' && !live() && D.preseason.open && mine()) tab = 'team'; }
  for (const side of ['mine','theirs']) if (deal[side] && !tradeable(player(deal[side]))) deal[side] = null;
  draw(false, !first);
}
const tradeable = p => !!p && p.status === 'pool' && p.prev != null;

function fail(text) {
  $('tabs').hidden = true; $('top').innerHTML = '';
  $('view').innerHTML = `<div class="empty"><h2>Draft Room</h2><p>${esc(text)}</p><p><br><button class="btn main" data-do="reload">Try again</button></p></div>`;
}
function toast(text, bad) {
  const n = $('toast'); n.textContent = text; n.className = bad ? 'bad' : ''; n.hidden = false;
  tg?.HapticFeedback?.notificationOccurred?.(bad ? 'error' : 'success');
  clearTimeout(toast.t); toast.t = setTimeout(() => n.hidden = true, bad ? 6000 : 3500);
}

/* ── small pieces ── */
const initials = name => (name.match(/\b[\p{L}\d]/gu) || ['?']).slice(0, 3).join('').toUpperCase();
const crest = t => !t ? '' : `<span class="crest" ${/^#[0-9a-f]{6}$/i.test(t.colour) ? `style="--tone:${t.colour}"` : ''}>${/^(https:\/\/|\/static\/)/.test(t.logo) ? `<img src="${esc(t.logo)}" alt="" loading="lazy" data-fall="${esc(t.short || initials(t.name))}">` : `<span>${esc((t.short || initials(t.name)).slice(0, 4))}</span>`}</span>`;
const tone = t => t && /^#[0-9a-f]{6}$/i.test(t.colour) ? `style="--tone:${t.colour}"` : '';
const shot = (p, cls = '') => p.photo && p.pid ? `<img class="${cls}" src="/draft-room/face/${p.pid}" alt="" loading="lazy" data-gone>` : '';
const face = p => `<span class="face r-${code(p.role)}">${esc(initials(p.name).slice(0, 2))}${shot(p)}</span>`;
const pressed = on => `aria-pressed="${!!on}"`;
const icon = {
  home:'<path d="M4 20V9l8-5 8 5v11M9 20v-6h6v6"/>', players:'<circle cx="11" cy="11" r="6"/><path d="m16 16 5 5"/>',
  team:'<path d="M12 3 5 6v5c0 5 3 8 7 10 4-2 7-5 7-10V6z"/>', teams:'<circle cx="8" cy="9" r="3"/><circle cx="17" cy="10" r="2.4"/><path d="M2.5 20c0-4 2-6 5.500-6s5.500 2 5.500 6M16 15c3.500 0 5.500 1.600 5.500 5"/>',
  trade:'<path d="M4 8h15l-4-4M20 16H5l4 4"/>'};
const price = p => p.status === 'signed' ? (p.paid ? money(p.paid) : 'Free') : money(p.price);
function line(p, note, side) {
  return `<li><button class="row r-${code(p.role)}" data-do="player" data-id="${p.id}">${face(p)}<span class="grow"><b>${esc(p.name)}${starred(p) ? ' <span class="star" aria-label="On your shortlist">★</span>' : ''}</b><span class="small muted">${esc(note || p.role + ' · ' + p.version)}</span></span><span class="ovr">${p.rating}</span><span class="price">${side || price(p)}</span></button></li>`;
}
const left = () => D.state.deadline ? Math.max(0, Math.ceil((Date.parse(D.state.deadline) - Date.now() - skew) / 1000)) : null;
const mmss = s => s >= 3600 ? Math.floor(s / 3600) + 'h ' + String(Math.floor(s % 3600 / 60)).padStart(2, '0') + 'm' : Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');

/* ── frame ── */
function draw(top, quiet) {
  const pre = D.preseason, wait = pre.offers.filter(o => o.can_accept).length;
  const words = {setup:'Not started', live:'Live', paused:'Paused', completed:'Finished', cancelled:'Cancelled'};
  $('top').innerHTML = `<img src="/static/images/draft_room/season.webp" alt="CMU Season 7"><div>${D.seasons.length > 1 ? `<select aria-label="Draft season" data-in="season">${D.seasons.map(s => `<option value="${s.id}" ${s.id === season ? 'selected' : ''}>${esc(s.name)}</option>`).join('')}</select>` : `<h1>${esc(D.season.name)}</h1>`}</div><span class="state ${live() ? 'live' : pre.open ? 'open' : ''}">${pre.open ? 'Trades open' : esc(words[D.season.status] || D.season.status)}</span>`;
  const list = [['home','Draft'],['players','Players'],['team','My team'],['teams','Teams'],['trade','Trade']];
  $('tabs').hidden = false;
  $('tabs').innerHTML = list.map(([k, label]) => `<button data-do="tab" data-tab="${k}" ${tab === k ? 'aria-current="page"' : ''}><svg viewBox="0 0 24 24" aria-hidden="true">${icon[k]}</svg>${label}${k === 'trade' && wait ? `<b aria-label="${wait} trade offers for you">${wait}</b>` : ''}</button>`).join('');
  // A refresh must not close the keyboard or move somebody's filters.
  if (quiet && tab === 'players' && $('found')) { fill(); return; }
  if (quiet && $('view').contains(document.activeElement) && document.activeElement.matches('input,select')) return;
  $('view').innerHTML = {home, players, team:myTeam, teams, trade}[tab]();
  if (tab === 'players') fill();
  if (top) { scrollTo(0, 0); $('view').focus({preventScroll:true}); }
}
const blank = (title, text, action = '') => `<div class="empty"><h2>${esc(title)}</h2><p>${esc(text)}</p>${action ? '<p><br>' + action + '</p>' : ''}</div>`;

/* ── Draft ── */
function home() {
  const t = team(D.clock_team), st = D.state, pre = D.preseason, me = mine(), s = left();
  let hero;
  if (pre.open) hero = `<div class="clock"><div class="clock-in">${crest(me || D.teams[0])}<div><p class="muted">Before the draft</p><h2>Trade &amp; Retain is open</h2><p class="small">Swap or keep players from last season’s squads. The rest go into the draft.</p></div></div>${me ? `<div class="btns"><button class="btn main" data-do="tab" data-tab="team">See my previous squad</button><button class="btn" data-do="tab" data-tab="trade">Make a trade</button></div>` : ''}</div>`;
  else if (['live','paused'].includes(D.season.status) && t) hero = `<div class="clock ${t.mine ? 'mine' : ''}" ${tone(t)}><div class="clock-in">${crest(t)}<div><p class="muted">${t.mine ? 'Your turn to pick' : live() ? 'On the clock' : 'Draft paused'}</p><h2>${esc(t.name)}</h2>${s == null ? '<p class="small muted">No time limit</p>' : `<span class="num time" data-clock>${mmss(s)}</span>`}</div></div>${st.can_pick ? `<div class="btns"><button class="btn main" data-do="pickable">Choose a player</button><button class="btn" data-do="skip">Skip turn</button></div>` : ''}</div>`;
  else hero = `<div class="clock"><div class="clock-in">${crest(me || D.teams[0])}<div><h2>${D.season.status === 'completed' ? 'The draft is finished' : 'The draft has not started'}</h2><p class="small muted">${D.season.status === 'completed' ? 'All final squads are in Teams.' : 'Study the pool and shortlist players now.'}</p></div></div></div>`;
  const pool = D.players.filter(p => p.status === 'pool'), stars = pool.filter(starred);
  let round = null;
  const queue = D.upcoming.map(u => { const x = team(u.team), head = u.round !== round ? `<li class="turn">Round<b class="num">${u.round}</b></li>` : ''; round = u.round; return head + `<li class="${x?.mine ? 'mine' : ''}">${crest(x)}<span>${x?.mine ? 'You' : 'Pick ' + u.no}</span></li>`; }).join('');
  const next = me ? D.upcoming.findIndex(u => u.team === me.id) : -1;
  const top = Math.max(1, ...D.teams.map(x => x.opening));
  return hero
    + (queue ? `<section class="block"><div class="head-row"><h2>Coming up</h2><span class="muted small">${next > 0 ? next + (next === 1 ? ' turn' : ' turns') + ' until yours' : ''}${D.skipped ? ` · ${D.skipped} skipped` : ''}</span></div><ol class="queue">${queue}</ol></section>` : '')
    + (stars.length ? `<section class="block"><div class="head-row"><h2>My shortlist</h2><button class="link" data-do="stars">See all ${stars.length}</button></div><ul class="rows">${stars.sort((a, b) => b.rating - a.rating).slice(0, 5).map(p => line(p)).join('')}</ul></section>` : '')
    + (D.picks.length ? `<section class="block"><h2>Latest signings</h2><ul class="rows">${D.picks.slice(-8).reverse().map(k => { const p = player(k.lot); return p ? line(p, 'Pick ' + k.no + ' · ' + (team(k.team)?.name || ''), money(k.price)) : ''; }).join('')}</ul></section>` : '')
    + `<section class="block"><div class="head-row"><h2>Purse left</h2><span class="small muted">${pool.length} players available</span></div><ul class="purses">${[...D.teams].sort((a, b) => b.purse - a.purse).map(x => `<li class="${x.mine ? 'mine' : ''}" ${tone(x)}><button data-do="team" data-id="${x.id}">${crest(x)}<b>${esc(x.name)}</b><span class="num">${money(x.purse)}</span><span class="bar"><i style="width:${Math.max(0, x.purse / top * 100)}%"></i></span></button></li>`).join('')}</ul></section>`;
}

/* ── Players ── */
function matches(p) {
  const f = filters, me = mine(), q = f.q.trim().toLowerCase();
  return (!q || `${p.name} ${p.version} ${p.country} #${p.id}`.toLowerCase().includes(q)) && (!f.role || code(p.role) === f.role)
    && (f.status === 'all' ? p.status !== 'out' : f.status === 'kept' ? p.retained : p.status === f.status)
    && (!f.min || p.rating >= +f.min) && (!f.max || p.rating <= +f.max) && (!f.cost || (p.price ?? Infinity) <= f.cost * 100)
    && (!f.prev || (f.prev === 'new' ? p.prev == null : p.prev === +f.prev)) && (!f.version || p.version === f.version)
    && (!f.star || starred(p)) && (!f.afford || !me || (p.price ?? Infinity) <= me.purse);
}
const SORTS = {rating:['Best rated', (a, b) => b.rating - a.rating], cheap:['Lowest price', (a, b) => (a.price ?? 1e9) - (b.price ?? 1e9)], dear:['Highest price', (a, b) => (b.price ?? 0) - (a.price ?? 0)],
  bat:['Best batting', (a, b) => b.bat - a.bat], bowl:['Best bowling', (a, b) => b.bowl - a.bowl], name:['Name A–Z', () => 0]};
function card(p) {
  const t = team(p.status === 'signed' ? p.team : p.prev);
  return `<button class="card r-${code(p.role)} ${p.status === 'signed' ? 'gone' : ''}" data-do="player" data-id="${p.id}"><span class="art"><span class="big">${p.rating}</span><span class="role">${code(p.role)}</span>${p.photo ? shot(p, 'shot') : `<span class="ini" aria-hidden="true">${esc(initials(p.name).slice(0, 2))}</span>`}${crest(t)}</span><span class="txt"><b>${esc(p.name)}</b><span class="tag">${esc(p.country)} · ${esc(p.version)}</span><span class="tag">${t ? (p.status === 'signed' ? 'Signed: ' : 'Was: ') + esc(t.name) : 'New to the draft'}</span><span class="foot"><span class="cost">${price(p)}</span>${starred(p) ? '<span class="star" aria-label="On your shortlist">★</span>' : ''}</span></span></button>`;
}
function players() {
  const f = filters, chip = (label, key, value, on) => `<button class="chip" data-do="chip" data-key="${key}" data-value="${value}" ${pressed(on)}>${label}</button>`;
  const select = (label, key, rows) => `<label class="field">${label}<select data-in="filter" data-key="${key}">${rows.map(([v, text]) => `<option value="${esc(v)}" ${String(f[key]) === String(v) ? 'selected' : ''}>${esc(text)}</option>`).join('')}</select></label>`;
  const number = (key, label, place) => `<input type="number" inputmode="numeric" min="0" data-in="filter" data-key="${key}" value="${esc(f[key])}" placeholder="${place}" aria-label="${label}">`;
  const extra = ['min','max','cost','prev','version'].filter(k => f[k]).length;
  const versions = [...new Set(D.players.map(p => p.version))].sort();
  return `<div class="search"><input type="search" data-in="q" value="${esc(f.q)}" placeholder="Player, version or country" aria-label="Search players"><button class="btn" data-do="more" aria-expanded="${more}">Filters${extra ? ' · ' + extra : ''}</button></div>
  <div class="chips">${chip('All roles','role','',!f.role)}${ROLES.map(r => chip(r[2],'role',r[0],f.role === r[0])).join('')}</div>
  <div class="chips" style="margin-top:6px">${chip('Available','status','pool',f.status === 'pool')}${chip('Signed','status','signed',f.status === 'signed')}${chip('Retained','status','kept',f.status === 'kept')}${chip('Everyone','status','all',f.status === 'all')}${mine() ? chip('★ Shortlist','star','x',f.star) + chip('Fits my purse','afford','x',f.afford) : ''}</div>
  ${more ? `<div class="filters"><div class="field pair">Rating<div>${number('min','Lowest rating','From')}${number('max','Highest rating','To')}</div></div><label class="field">Highest price (Cr)${number('cost','Highest price in crore','Any')}</label>${select('Last season','prev',[['','Any team'],['new','New to the draft'],...D.teams.map(t => [t.id, t.name])])}${select('Version','version',[['','Any version'],...versions.map(v => [v, v])])}</div>` : ''}
  <div class="found"><span id="found" aria-live="polite"></span><span class="search" style="margin:0"><select data-in="filter" data-key="sort" aria-label="Sort players">${Object.entries(SORTS).map(([k, v]) => `<option value="${k}" ${f.sort === k ? 'selected' : ''}>${v[0]}</option>`).join('')}</select></span></div><div id="list"></div>`;
}
function fill() {
  const rows = D.players.filter(matches).sort((a, b) => SORTS[filters.sort][1](a, b) || b.rating - a.rating || a.name.localeCompare(b.name));
  $('found').textContent = rows.length + (rows.length === 1 ? ' player' : ' players');
  $('list').innerHTML = rows.length ? `<div class="grid">${rows.slice(0, shown).map(card).join('')}</div>${rows.length > shown ? `<p style="margin-top:14px" class="btns"><button class="btn" data-do="grow">Show more</button></p>` : ''}`
    : blank('No players match', 'Try fewer filters or another name.', '<button class="btn" data-do="clear">Clear filters</button>');
}

/* ── Teams ── */
function bestXI(list) {
  // The strongest eleven with a keeper, four batters, two all-rounders and four bowlers where the squad has them.
  const want = {WK:1, BAT:4, AR:2, BOWL:4}, picked = {WK:[], BAT:[], AR:[], BOWL:[]}, rest = [];
  for (const p of list) (picked[code(p.role)].length < want[code(p.role)] ? picked[code(p.role)] : rest).push(p);
  let open = 11 - Object.values(picked).flat().length;
  for (const p of rest) if (open-- > 0) picked[code(p.role)].push(p); else break;
  return picked;
}
function ground(list) {
  const xi = bestXI(list), lanes = [['BAT', 62], ['WK', 128], ['AR', 194], ['BOWL', 266]], color = {BAT:'#ffc65c', BOWL:'#7af3fd', AR:'#ff86b9', WK:'#5ce6a8'};
  let out = '';
  for (const [key, y] of lanes) {
    const need = {WK:1, BAT:4, AR:2, BOWL:4}[key], spots = [...xi[key]]; while (spots.length < need) spots.push(null);
    const gap = Math.min(92, 330 / spots.length), first = 180 - gap * (spots.length - 1) / 2;
    spots.forEach((p, i) => { const x = first + i * gap;
      if (!p) { out += `<g transform="translate(${x} ${y})"><path d="M-9-17H9L17 0 9 17H-9L-17 0Z" fill="none" stroke="#5a75b8" stroke-width="1.500" stroke-dasharray="4 4"/><text class="n z" y="32">${key}</text></g>`; return; }
      const word = p.name.split(' ').pop(), room = Math.floor(gap / 7.2);
      out += `<g transform="translate(${x} ${y})" data-do="player" data-id="${p.id}"><path d="M-10-19H10L19 0 10 19H-10L-19 0Z" fill="${color[key]}"/><text y="7" font-size="20" style="fill:#020320">${p.rating}</text><text class="n" y="33">${esc(word.length > room ? word.slice(0, room - 1) + '…' : word)}</text></g>`; });
  }
  return `<svg class="field-map" viewBox="0 0 360 318" role="img" aria-label="Strongest eleven from the signed squad"><ellipse cx="180" cy="159" rx="178" ry="157" fill="#0b2550"/><ellipse cx="180" cy="159" rx="176" ry="155" fill="none" stroke="#7af3fd" stroke-width="2"/><ellipse cx="180" cy="159" rx="112" ry="94" fill="none" stroke="#3a5798" stroke-dasharray="5 6"/><path d="M164 88h32v142h-32z" fill="#17386f"/>${out}</svg>`;
}
function needs(list) {
  const st = D.state, rows = ROLES.map(([k, name]) => { const have = list.filter(p => p.role === name).length, min = st.minimums?.[name] || 0, max = st.maximums?.[name];
    return `<li class="r-${k}"><b class="${have < min ? 'short' : ''}">${have}${min ? '/' + min : ''}</b><span class="small">${k}</span>${max != null ? `<span class="small muted"> max ${max}</span>` : ''}</li>`; }).join('');
  const rules = (st.rating_rules || []).map(r => { const have = list.filter(p => p.rating <= r.max_rating).length; return `<p class="small ${have < r.min_players ? '' : 'muted'}">Rated ${r.max_rating} or lower: ${have} of ${r.min_players} needed</p>`; }).join('');
  return `<ul class="need">${rows}</ul>${rules}`;
}
function teamPage(t) {
  const list = squad(t.id), prev = former(t.id), pre = D.preseason, view = teamView || (pre.open || !list.length && prev.length ? 'prev' : 'squad');
  const spent = list.reduce((n, p) => n + (p.paid || 0), 0);
  let body;
  if (view === 'squad') body = list.length ? `<section class="block"><div class="head-row"><h2>Strongest eleven</h2></div>${ground(list)}</section><section class="block stack"><h2>Squad balance</h2>${needs(list)}</section><section class="block"><h2>Signed players</h2><ul class="rows">${list.map(p => line(p, p.role + (p.retained ? ' · Retained' : ' · Drafted'))).join('')}</ul></section>`
    : `<section class="block">${ground([])}${blank('No signed players yet', pre.open ? 'Retained players appear here first.' : 'Signings appear here as the draft goes on.')}</section>`;
  else {
    const bands = pre.enabled ? `<section class="block stack"><h2>Players kept</h2><ul class="need bands">${pre.bands.map(([lo, hi, max]) => { const n = kept(t.id, [lo, hi]); return `<li class="${n >= max ? 'full' : ''}"><b>${n}/${max}</b><span class="small">${lo ? lo + '–' + hi : hi + ' or lower'}</span>${hi <= 85 ? '<span class="small muted"> free</span>' : ''}</li>`; }).join('')}</ul></section>` : '';
    const worth = prev.filter(p => p.status === 'pool').reduce((n, p) => n + (p.price || 0), 0);
    body = bands + `<section class="block"><div class="head-row"><h2>Previous squad</h2><span class="small muted">${prev.length} players · ${money(worth)}</span></div>${prev.length ? `<ul class="rows">${prev.map(p => line(p, p.status === 'signed' ? (p.retained && p.team === t.id ? 'Retained' : 'Signed by ' + (team(p.team)?.name || 'another team')) : p.role + (pre.open ? canKeep(p) ? ' · Keep or trade' : ' · Trade only' : ' · In the draft pool'), p.status === 'pool' ? money(p.price) + (p.keep === 0 && canKeep(p) ? '<small>free to keep</small>' : '') : price(p))).join('')}</ul>` : blank('No previous squad', 'No last-season players are linked to this franchise.')}</section>`;
  }
  return `<div class="team-head" ${tone(t)}>${crest(t)}<div><h2>${esc(t.name)}</h2><p class="small">${esc(t.owner ? 'Owner: ' + t.owner : t.mine ? 'Your franchise' : '')}</p></div></div>
  <dl class="facts"><div><dt>Purse left</dt><dd>${money(t.purse)}</dd></div><div><dt>Spent</dt><dd>${money(spent)}</dd></div><div><dt>Squad</dt><dd>${t.size}/${D.state.max_squad_size}</dd></div></dl><div class="bar" ${tone(t)} role="img" aria-label="${money(t.purse)} of ${money(t.opening)} left"><i style="width:${Math.max(0, Math.min(100, t.purse / (t.opening || 1) * 100))}%"></i></div>
  <div class="seg" style="margin-top:18px"><button data-do="view" data-view="squad" ${pressed(view === 'squad')}>Squad</button><button data-do="view" data-view="prev" ${pressed(view === 'prev')}>Previous squad</button></div>${body}`;
}
function myTeam() { const t = mine(); return t ? teamPage(t) : blank('No franchise is linked to you', 'Owners and co-owners see their squad, purse and previous players here. Ask the organiser to add your Telegram account.', '<button class="btn" data-do="tab" data-tab="teams">See all teams</button>'); }
function teams() {
  const t = team(teamId);
  if (t) return `<div class="head-row"><button class="link" data-do="all-teams">← All teams</button>${D.preseason.open && mine() && !t.mine ? `<button class="btn" data-do="trade-with" data-id="${t.id}">Trade with them</button>` : ''}</div>${teamPage(t)}`;
  return `<h2 style="margin:12px 0 6px">Teams</h2><ul class="rows">${D.teams.map(x => `<li><button class="row" data-do="team" data-id="${x.id}">${crest(x)}<span class="grow"><b>${esc(x.name)}</b><span class="small muted">${x.mine ? '<span class="star">Your team</span> · ' : ''}${x.size}/${D.state.max_squad_size} signed · ${x.retained} retained</span></span><span class="price">${money(x.purse)}<small>left</small></span></button></li>`).join('')}</ul>`;
}

/* ── Trade ── */
function trade() {
  const pre = D.preseason, me = mine();
  if (!pre.open) return blank('Trades are closed', !pre.enabled ? 'The organiser has not opened Trade & Retain for this draft.' : D.state.published ? 'Trade & Retain is over. Trades of signed players happen in the Telegram group.' : 'Trade & Retain is over. Unsigned players are in the draft pool.');
  const offerCard = o => { const p = player(o.out), q = player(o.inc), a = team(o.a), b = team(o.b); if (!p || !q) return '';
    const flip = b?.mine, who = (x, t, word) => `<div><span class="small muted">${word || esc(t?.name) + ' give'}</span><b>${esc(x.name)}</b><span class="small">${x.rating} ${code(x.role)} · ${money(x.price)}</span>${word ? `<span class="small muted">${esc(t?.name)}</span>` : ''}</div>`;
    const give = flip ? who(q, b, 'You give') : who(p, a, a?.mine && 'You give'), get = flip ? who(p, a, 'You get') : who(q, b, a?.mine && 'You get');
    return `<li class="offer ${o.can_accept ? 'in' : ''}"><div class="swap">${give}<span aria-hidden="true">⇄</span>${get}</div><div class="btns">${o.can_accept ? `<button class="btn main" data-do="answer" data-token="${esc(o.token)}" data-yes="1">Accept trade</button>` : ''}${o.can_cancel ? `<button class="btn warn" data-do="answer" data-token="${esc(o.token)}">${team(o.b)?.mine ? 'Decline' : 'Withdraw offer'}</button>` : ''}</div></li>`; };
  const incoming = pre.offers.filter(o => team(o.b)?.mine), sent = pre.offers.filter(o => !team(o.b)?.mine);
  const group = (title, rows) => rows.length ? `<section class="block"><h2 style="margin-bottom:12px">${title}</h2><ul class="stack">${rows.map(offerCard).join('')}</ul></section>` : '';
  if (!me) return group('Trade offers', pre.offers) || blank('Only owners can trade', 'Owners and co-owners swap players from their previous squads here.');
  const a = player(deal.mine), b = player(deal.theirs), slot = (p, side, text) => p ? `<button class="slot full" data-do="choose" data-side="${side}">${face(p)}<b>${esc(p.name)}</b><span class="small">${p.rating} ${code(p.role)} · ${money(p.price)}</span><span class="small muted">${esc(team(p.prev)?.name)}</span></button>` : `<button class="slot" data-do="choose" data-side="${side}"><span class="num" style="font-size:34px" aria-hidden="true">+</span>${text}</button>`;
  const gap = a && b ? (b.price || 0) - (a.price || 0) : 0;
  return group('Offers for you', incoming)
    + `<section class="block" style="margin-top:14px"><h2>New trade</h2><p class="muted small" style="margin:5px 0 14px">One player for one player, from last season’s squads. Prices stay with the players and no trade cash moves.</p><div class="deal">${slot(a, 'mine', 'Choose your player')}${slot(b, 'theirs', 'Choose their player')}</div>
    ${a && b ? `<p class="scale" style="margin-top:12px">${gap ? `You get the ${gap > 0 ? 'higher' : 'lower'}-priced player, by <b class="num">${money(Math.abs(gap))}</b>.` : 'Both players have the same price.'} Rating: ${a.rating} for ${b.rating}.</p>` : ''}
    <p class="btns" style="margin-top:12px"><button class="btn main" data-do="offer" ${a && b ? '' : 'disabled'}>Send offer</button></p></section>` + group('Waiting for an answer', sent);
}

/* ── sheets ── */
function show(title, html, opener) {
  if ($('sheet').hidden) focusBack = document.activeElement;
  sheet = opener || null; $('toast').hidden = true;
  $('sheet-body').innerHTML = `<div class="head-row"><h2 id="sheet-title">${esc(title)}</h2><button class="close" data-do="close" aria-label="Close">×</button></div>${html}`;
  $('sheet').hidden = false; document.body.style.overflow = 'hidden';
  const box = $('sheet').querySelector('.sheet-card'); box.scrollTop = 0; box.focus({preventScroll:true});
  tg?.BackButton?.show?.();
}
function hide() { $('sheet').hidden = true; document.body.style.overflow = ''; sheet = confirming = null; tg?.BackButton?.hide?.(); if (focusBack?.isConnected) focusBack.focus({preventScroll:true}); }
function openPlayer(id) {
  const p = player(id); if (!p) return;
  const t = team(p.status === 'signed' ? p.team : p.prev), q = p.quote, me = mine();
  const meter = (label, v) => `<div class="meter r-${code(p.role)}"><span class="small">${label}</span><span class="bar"><i style="width:${Math.min(100, v || 0)}%"></i></span><b>${v ?? 0}</b></div>`;
  const form = (label, n, score, lakh) => `<tr><td>${label}<br><span class="small muted">${n ? `${n} ${n === 1 ? 'match' : 'matches'}, form ${Math.round(score)}/100` : 'No matches'}</span></td><td>${lakh ? (lakh > 0 ? '+' : '−') + money(Math.abs(lakh)) : 'No change'}</td></tr>`;
  const near = D.players.filter(x => x.id !== p.id && x.status === 'pool' && x.role === p.role && Math.abs(x.rating - p.rating) <= 2).sort((a, b) => Math.abs(a.rating - p.rating) - Math.abs(b.rating - p.rating) || (a.price ?? 0) - (b.price ?? 0)).slice(0, 4);
  const act = [];
  if (D.state.can_pick && p.status === 'pool') act.push(`<button class="btn main" data-do="pick" data-id="${p.id}">Pick for ${money(p.price)}</button>`);
  if (canKeep(p)) act.push(`<button class="btn main" data-do="retain" data-id="${p.id}">${p.keep ? 'Retain for ' + money(p.keep) : 'Retain for free'}</button>`);
  if (D.preseason.open && p.retained && team(p.team)?.mine) act.push(`<button class="btn warn" data-do="release" data-id="${p.id}">Release and refund</button>`);
  if (D.preseason.open && me && tradeable(p)) act.push(`<button class="btn" data-do="deal" data-id="${p.id}">${team(p.prev)?.mine ? 'Offer in a trade' : 'Ask for in a trade'}</button>`);
  if (me && p.pid) act.push(`<button class="btn" data-do="star" data-id="${p.id}" ${pressed(starred(p))}>${starred(p) ? '★ Shortlisted' : '☆ Shortlist'}</button>`);
  act.push(`<button class="btn" data-do="compare" data-id="${p.id}">${compareId && compareId !== p.id && player(compareId) ? 'Compare with ' + esc(player(compareId).name.split(' ').pop()) : 'Compare'}</button>`);
  const limit = D.preseason.open && team(p.prev)?.mine && p.status === 'pool' && full(p) ? `<p class="scale small" style="margin-bottom:12px">${band(p) ? `You already kept ${band(p)[2]} ${band(p)[2] === 1 ? 'player' : 'players'} in this rating group.` : `Players rated ${p.rating} cannot be retained.`} They can be traded or drafted.</p>` : '';
  show(p.name, `<div class="profile">${face(p)}<div><p><span class="ovr r-${code(p.role)}">${p.rating}</span> <b>${esc(p.role)}</b></p><p class="small muted" style="margin-top:8px">${esc(p.country)} · ${esc(p.version)} · Pool #${p.id}</p><p class="small muted">${esc(p.hand)}-hand bat · ${esc(p.bowl_style)}</p><p class="small" style="margin-top:6px">${t ? (p.status === 'signed' ? (p.retained ? 'Retained by ' : 'Signed by ') : 'Previous squad: ') + esc(t.name) : 'New to the draft'}</p></div></div>${limit}<div class="btns">${act.join('')}</div>
  <section class="block">${meter('Batting', p.bat)}${meter('Bowling', p.bowl)}</section>
  <section class="block"><h3 style="margin-bottom:8px">Price</h3><table class="sum">${q ? `<tr><td>Base price for a ${p.rating} rating</td><td>${money(q.base_lakh)}</td></tr>${form('Last season', q.recent_matches, q.recent_score, q.recent_lakh)}${form('All CMU seasons', q.overall_matches, q.overall_score, q.overall_lakh)}` : ''}<tr><td>Draft price</td><td>${money(p.price)}</td></tr></table></section>
  ${near.length ? `<section class="block"><h3>Similar players available</h3><ul class="rows">${near.map(x => line(x)).join('')}</ul></section>` : ''}`, () => openPlayer(id));
}
function compare(id) {
  if (!compareId || compareId === id || !player(compareId)) { compareId = id; hide(); toast('Now open another player and tap Compare.'); return; }
  const a = player(compareId), b = player(id); compareId = null;
  const row = (label, x, y, text = v => v, low) => `<tr><td class="${x !== y && (x > y) !== !!low ? 'win' : ''}">${text(x)}</td><td>${label}</td><td class="${x !== y && (y > x) !== !!low ? 'win' : ''}">${text(y)}</td></tr>`;
  show('Compare', `<table class="vs"><thead><tr><th>${esc(a.name)}</th><td></td><th>${esc(b.name)}</th></tr></thead><tbody>${row('Rating', a.rating, b.rating)}${row('Batting', a.bat, b.bat)}${row('Bowling', a.bowl, b.bowl)}${row('Price', a.price, b.price, money, true)}${a.quote && b.quote ? row('Last season form', Math.round(a.quote.recent_score), Math.round(b.quote.recent_score)) + row('All-season form', Math.round(a.quote.overall_score), Math.round(b.quote.overall_score)) : ''}<tr><td>${code(a.role)}</td><td>Role</td><td>${code(b.role)}</td></tr></tbody></table><div class="btns" style="margin-top:18px"><button class="btn" data-do="player" data-id="${a.id}">Open ${esc(a.name.split(' ').pop())}</button><button class="btn" data-do="player" data-id="${b.id}">Open ${esc(b.name.split(' ').pop())}</button></div>`);
}
function choose(side, from) {
  const me = mine(), other = side === 'mine' ? me : team(from || deal.other);
  if (!other) { show('Which team?', `<ul class="rows">${D.teams.filter(t => !t.mine).map(t => `<li><button class="row" data-do="choose" data-side="theirs" data-from="${t.id}">${crest(t)}<span class="grow"><b>${esc(t.name)}</b><span class="small muted">${former(t.id).filter(tradeable).length} players can be traded</span></span></button></li>`).join('')}</ul>`); return; }
  if (side === 'theirs') deal.other = other.id;
  const list = former(other.id).filter(tradeable);
  show(side === 'mine' ? 'Your player to send' : other.name, `${side === 'theirs' ? '<button class="link" data-do="choose-team">← Another team</button>' : ''}${list.length ? `<ul class="rows">${list.map(p => line(p).replace('data-do="player"', `data-do="take" data-side="${side}"`)).join('')}</ul>` : blank('No players to trade', 'Everyone here has been retained or withdrawn.')}`);
}

/* ── actions ── */
async function act(body, after) {
  if (busy) return;
  busy = true; document.body.setAttribute('aria-busy', 'true');
  const r = await call('/api/draft-room/action', body);
  busy = false; document.body.removeAttribute('aria-busy');
  if (!r.ok) { toast(r.message || 'That did not work. Refresh and try again.', true); load(true); return; }
  if (r.confirmation) {
    confirming = r.confirmation;
    show('Check and confirm', `<div class="html">${r.confirmation.html.replace(/\s*(<\/?blockquote[^>]*>)\s*/g, '$1').replace(/\n{3,}/g, '\n\n')}</div><div class="btns"><button class="btn main" data-do="confirm">Confirm</button><button class="btn" data-do="refuse">Cancel</button></div>`);
    return;
  }
  hide(); after?.(); await load(true); toast(r.message || 'Saved.');
}
const ANSWER = {pick:'draft_pick_answer', skip:'draft_skip_answer', preseason:'draft_preseason_answer'};
const go = name => { tab = name; if (name !== 'teams') teamId = null; teamView = ''; hide(); draw(true); };
const DO = {
  reload:() => load(true), close:() => confirming ? DO.refuse() : hide(),
  tab:d => go(d.tab), view:d => { teamView = d.view; draw(); },
  team:d => { teamId = Number(d.id); tab = 'teams'; teamView = ''; hide(); draw(true); }, 'all-teams':() => { teamId = null; draw(true); },
  player:d => openPlayer(Number(d.id)), compare:d => compare(Number(d.id)),
  chip:d => { filters[d.key] = ['star','afford'].includes(d.key) ? !filters[d.key] : d.value; shown = 40; draw(); },
  more:() => { more = !more; draw(); }, grow:() => { shown += 60; fill(); }, clear:() => { filters = {...FRESH}; shown = 40; draw(); },
  stars:() => { filters = {...FRESH, star:true}; go('players'); }, pickable:() => { filters = {...FRESH, afford:true}; go('players'); },
  pick:d => act({action:'draft_pick', player:'#' + d.id}), skip:() => act({action:'draft_skip'}),
  retain:d => act({action:'draft_preseason_preview', operation:'retain', lot_id:d.id, team_id:player(d.id).prev}),
  release:d => act({action:'draft_preseason_preview', operation:'release', lot_id:d.id, team_id:player(d.id).team}),
  confirm:() => act({action:ANSWER[confirming.type], token:confirming.token, accept:true}),
  refuse:() => { const c = confirming; hide(); if (c && ANSWER[c.type]) call('/api/draft-room/action', {action:ANSWER[c.type], token:c.token, accept:false}); },
  star:async d => { const p = player(d.id), on = !starred(p), again = sheet;
    D.starred = on ? [...D.starred, p.pid] : D.starred.filter(x => x !== p.pid); again?.(); draw(false, true);
    const r = await call('/api/draft-room/action', {action:'star', lot_id:p.id, on}); if (!r.ok) { toast(r.message, true); load(true); } },
  deal:d => { const p = player(d.id); if (team(p.prev)?.mine) deal.mine = p.id; else { deal.theirs = p.id; deal.other = p.prev; } go('trade'); },
  'trade-with':d => { deal.other = Number(d.id); deal.theirs = null; go('trade'); choose('theirs'); },
  choose:d => choose(d.side, d.from), 'choose-team':() => { deal.other = deal.theirs = null; choose('theirs'); },
  take:d => { deal[d.side] = Number(d.id); hide(); draw(); },
  offer:() => { const a = player(deal.mine), b = player(deal.theirs); act({action:'draft_preseason_offer', team_id:a.prev, other_id:b.prev, out_id:a.id, in_id:b.id}, () => { deal = {mine:null, theirs:null, other:null}; }); },
  answer:d => { const o = D.preseason.offers.find(x => x.token === d.token); if (!o) return;
    if (!d.yes) return act({action:'draft_preseason_trade_answer', token:o.token, accept:false});
    show('Accept this trade?', `<p class="scale" style="margin:8px 0 16px">You give <b>${esc(player(o.inc)?.name)}</b> and get <b>${esc(player(o.out)?.name)}</b>. This cannot be undone.</p><div class="btns"><button class="btn main" data-do="agree" data-token="${esc(o.token)}">Accept trade</button><button class="btn" data-do="close">Back</button></div>`); },
  agree:d => act({action:'draft_preseason_trade_answer', token:d.token, accept:true}),
};
document.addEventListener('click', e => { const n = e.target.closest('[data-do]'); if (!n || n.disabled || (busy && n.dataset.do !== 'reload')) return; tg?.HapticFeedback?.selectionChanged?.(); DO[n.dataset.do]?.(n.dataset); });
document.addEventListener('input', e => { if (e.target.dataset.in === 'q') { filters.q = e.target.value; shown = 40; fill(); } else if (e.target.dataset.in === 'filter' && e.target.type === 'number') { filters[e.target.dataset.key] = e.target.value; shown = 40; fill(); } });
document.addEventListener('change', e => { const n = e.target; if (n.dataset.in === 'season') { season = Number(n.value); D = null; tab = 'home'; filters = {...FRESH}; load(true); } else if (n.dataset.in === 'filter' && n.tagName === 'SELECT') { filters[n.dataset.key] = n.value; shown = 40; fill(); } });
document.addEventListener('keydown', e => { if ($('sheet').hidden) return; if (e.key === 'Escape') DO.close();
  if (e.key === 'Tab') { const all = [...$('sheet').querySelectorAll('button:not(:disabled)')], a = all[0], z = all.at(-1); if (e.shiftKey && document.activeElement === a) { e.preventDefault(); z.focus(); } else if (!e.shiftKey && document.activeElement === z) { e.preventDefault(); a.focus(); } } });
document.addEventListener('error', e => { const n = e.target; if (n.tagName !== 'IMG') return; if (n.dataset.fall) { const s = document.createElement('span'); s.textContent = n.dataset.fall.slice(0, 4); n.replaceWith(s); } else if ('gone' in n.dataset) n.remove(); }, true);
document.addEventListener('visibilitychange', () => { if (!document.hidden) load(); });
setInterval(() => { const n = document.querySelector('[data-clock]'); if (n && D?.state.deadline) { const s = left(); n.textContent = s ? mmss(s) : 'Time is up'; if (!live()) n.textContent = 'Paused'; } }, 1000);

(async () => {
  try { tg?.ready(); tg?.expand(); tg?.setHeaderColor?.('#020320'); tg?.setBackgroundColor?.('#020320'); tg?.BackButton?.onClick?.(() => DO.close()); } catch (_) { /* Older Telegram apps lack some of these. */ }
  if (!tg?.initData) try { const r = await fetch('/api/franchise/auth/session', {credentials:'same-origin'}); if (r.ok) csrf = (await r.json()).csrf_token || ''; } catch (_) { /* Only the website has browser sign-in. */ }
  load(true);
})();
})();

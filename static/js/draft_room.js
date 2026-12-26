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
const NO_OFFER = () => ({other:null, give:[], get:[], cash:'', pays:0, note:'', answer:null});
let offer = NO_OFFER();
let deal = {mine:null, theirs:null, other:null}, compareId = null, sheet = null, confirming = null, busy = false, timer = null, reads = 0, skew = 0, focusBack = null;
let queueState = '';
let S = null, statsAt = 0, board = 'r', statSeason = '', statShow = 'all', statQ = '', ranks = 25, plan = new Set();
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
// Places in a rating group; the same sum as ``places`` in services/franchise_draft_preseason.py.
// An empty paid place may hold a lower-rated player, so a group shares the places of every group above it.
const placesIn = (b, count) => { const paid = D.preseason.bands.filter(x => x[1] > 85), i = paid.indexOf(b), sum = (n, f) => paid.slice(0, n).reduce((all, x) => all + f(x), 0);
  if (!D.preseason.spare_top || i < 0) return b[2];
  return Math.max(0, Math.min(...paid.slice(i).map((_, j) => sum(i + j + 1, x => x[2]) - sum(i + j + 1, count) + count(b)))); };
/* Every place with the player in it: their own group's first, then the nearest empty one above. */
function placeStrip(list) {
  const spots = D.preseason.bands.flatMap(b => Array.from({length:b[2]}, () => ({b, p:null})));
  [...list].sort((a, b) => b.rating - a.rating).forEach(p => { const spot = spots.find(s => !s.p && s.b === band(p)) || spots.filter(s => !s.p && s.b[1] > 85 && s.b[0] > p.rating).pop(); if (spot) spot.p = p; });
  return `<ol class="places">${spots.map(({b, p}) => { const free = b[1] <= 85, name = free ? 'Free' : wide(b); return `<li class="${p ? p.status === 'signed' ? 'kept' : 'plan' : ''}${p && b[0] > p.rating ? ' moved' : ''}" aria-label="${free ? 'Free place' : name + ' place'}: ${p ? esc(p.name) + ', ' + p.rating + (p.status === 'signed' ? '' : ', in your plan') : 'empty'}"><b class="num">${p ? p.rating : '–'}</b><span>${name}</span></li>`; }).join('')}</ol>`;
}
const wide = ([lo, hi]) => lo ? `${lo}–${hi}` : `${hi} or lower`;
const full = p => { const b = band(p), count = x => kept(p.prev, x); return !b || count(b) >= placesIn(b, count); };
const planned = b => [...plan].map(player).filter(p => p && (!b || b[0] <= p.rating && p.rating <= b[1]));
const roomFor = p => { const count = b => kept(p.prev, b) + planned(b).length; return canKeep(p) && !plan.has(p.id) && count(band(p)) < placesIn(band(p), count); };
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
  if (queueState) r.queue = D.queue; // A change of the pick list is still being saved.
  D = r; D.byId = new Map(D.players.map(p => [p.id, p])); season = D.season.id;
  if (first) { teamId = null; teamView = ''; plan.clear(); S = null; statSeason = ''; deal = {mine:null, theirs:null, other:null}; offer = NO_OFFER(); if (tab === 'home' && !live() && D.preseason.open && mine()) tab = 'team'; }
  for (const id of plan) if (!player(id) || !canKeep(player(id))) plan.delete(id);
  if (!S) loadStats();
  const mineNow = mine()?.id;
  offer.give = offer.give.filter(id => player(id)?.team === mineNow && canMove(player(id))); offer.get = offer.get.filter(id => player(id)?.team === offer.other && canMove(player(id)));
  if (offer.answer && !D.trades?.offers.some(o => o.id === offer.answer.id && o.version === offer.answer.version)) offer.answer = null;
  for (const side of ['mine','theirs']) if (deal[side] && !tradeable(player(deal[side]))) deal[side] = null;
  draw(false, !first);
}

/* ── league statistics: Stats HQ's figures, read once for each visit ── */
async function loadStats(scope) {
  const asked = season, turn = ++statsAt; S = {wait:true};
  const r = await call('/api/draft-room/stats', scope ? {scope} : {});
  if (turn !== statsAt || asked !== season) return;
  S = r.ok ? r : {failed:r.message || 'The statistics could not be loaded.'};
  if (r.ok) { S.at = new Map(S.seasons.map(s => [s.ref, s])); S.lotOf = new Map(Object.entries(S.lots).map(([lot, who]) => [who, Number(lot)])); if (!S.at.has(statSeason)) statSeason = ''; }
  if (D) { draw(false, true); if (sheet && !confirming) sheet(); }
}
const figures = row => { const f = {}; S.fields.forEach((k, i) => f[k] = row[i]);
  f.avg = f.out ? f.r / f.out : null; f.sr = f.b ? f.r * 100 / f.b : null; f.econ = f.bb ? f.rc * 6 / f.bb : null; f.bavg = f.w ? f.rc / f.w : null;
  const [w, runs] = (f.bf || '').split('/'); f.best = f.bf && +w ? w * 1000 - runs : null; return f; };
const statsOf = p => S?.players ? S.players[S.lots[p.id]] : null;
const inSeason = (who, ref) => { const line = who?.seasons.find(x => x[0] === ref); return line ? {team:line[1], ...figures(line.slice(2))} : null; };
const latest = () => S?.seasons?.find(s => s.done && s.stats) || S?.seasons?.find(s => s.stats);
const lastOf = p => latest() ? inSeason(statsOf(p), latest().ref) : null;
const tagOf = s => s.no ? 'S' + s.no : s.name;
const plain = (v, digits = 2) => v == null ? '–' : Number(v).toLocaleString('en-IN', {maximumFractionDigits:digits});
const fixed = (v, digits = 2) => v == null ? '–' : v.toFixed(digits);
const best = f => f.hs == null ? '–' : f.hs + (f.hsn ? '*' : '');
function brief(p) {
  const f = lastOf(p); if (!f) return '';
  const bat = f.r ? `${f.r} runs` : '', bowl = f.w ? `${f.w} ${f.w === 1 ? 'wicket' : 'wickets'}` : '';
  const both = p.role === 'Bowler' ? [bowl, bat] : p.role === 'All-rounder' ? [bat, bowl] : [bat, f.sr && f.r ? 'SR ' + plain(f.sr, 0) : bowl];
  return `${esc(tagOf(latest()))}: ${both.filter(Boolean).join(' · ') || `${f.m} ${f.m === 1 ? 'match' : 'matches'}`}`;
}
// A signed player moves once in each window.
const canMove = p => !!D.trades?.open && p?.status === 'signed' && !D.trades.moved.includes(p.id);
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
  stats:'<path d="M5 20v-7M12 20V5M19 20v-11"/>',
  trade:'<path d="M4 8h15l-4-4M20 16H5l4 4"/>'};
const price = p => p.status === 'signed' ? (p.paid ? money(p.paid) : 'Free') : money(p.price);
function line(p, note, side) {
  return `<li><button class="row r-${code(p.role)}" data-do="player" data-id="${p.id}">${face(p)}<span class="grow"><b>${esc(p.name)}${starred(p) ? ' <span class="star" aria-label="On your shortlist">★</span>' : ''}</b><span class="small muted">${esc(note || p.role + ' · ' + p.version)}</span></span><span class="ovr">${p.rating}</span><span class="price">${side || price(p)}</span></button></li>`;
}
const left = () => D.state.deadline ? Math.max(0, Math.ceil((Date.parse(D.state.deadline) - Date.now() - skew) / 1000)) : null;
const mmss = s => s >= 3600 ? Math.floor(s / 3600) + 'h ' + String(Math.floor(s % 3600 / 60)).padStart(2, '0') + 'm' : Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');

const toClose = () => D.preseason.closes_at ? Math.max(0, Math.ceil((Date.parse(D.preseason.closes_at) - Date.now() - skew) / 1000)) : null;
const closeText = s => !s ? 'Closing now' : s >= 86400 ? Math.floor(s / 86400) + 'd ' + Math.floor(s % 86400 / 3600) + 'h' : mmss(s);
const toStart = () => D?.state.starts_at ? Math.max(0, Math.ceil((Date.parse(D.state.starts_at) - Date.now() - skew) / 1000)) : null;
const startText = s => s ? mmss(s) : 'Starting now';
const closeDay = () => new Date(D.preseason.closes_at).toLocaleString('en-IN', {weekday:'short', day:'numeric', month:'short', hour:'numeric', minute:'2-digit', hour12:true}).replace(/ (am|pm)/, x => x.toUpperCase());
const closeLine = () => D.preseason.closes_at ? `<p class="closes ${toClose() < 21600 ? 'soon' : ''}"><span>Closes in <b class="num" data-closes>${closeText(toClose())}</b></span><span class="small">${esc(closeDay())}</span></p>` : '';

/* ── frame ── */
function draw(top, quiet) {
  const pre = D.preseason, wait = pre.offers.filter(o => o.can_accept).length + (D.trades?.offers.filter(o => o.can_answer || o.can_approve).length || 0);
  const words = {setup:'Not started', live:'Live', paused:'Paused', completed:'Finished', cancelled:'Cancelled'};
  $('top').innerHTML = `<img src="/static/images/draft_room/season.webp" alt="CMU Season 7"><div>${D.seasons.length > 1 ? `<select aria-label="Draft season" data-in="season">${D.seasons.map(s => `<option value="${s.id}" ${s.id === season ? 'selected' : ''}>${esc(s.name)}</option>`).join('')}</select>` : `<h1>${esc(D.season.name)}</h1>`}</div><span class="state ${live() ? 'live' : pre.open ? 'open' : ''}">${pre.open ? 'Trades open' : esc(words[D.season.status] || D.season.status)}</span>`;
  const list = [['home','Draft'],['players','Players'],['team','My team'],['teams','Teams'],['trade','Trade'],['stats','Stats']];
  $('tabs').hidden = false;
  $('tabs').innerHTML = list.map(([k, label]) => `<button data-do="tab" data-tab="${k}" ${tab === k ? 'aria-current="page"' : ''}><svg viewBox="0 0 24 24" aria-hidden="true">${icon[k]}</svg>${label}${k === 'trade' && wait ? `<b aria-label="${wait} trade offers for you">${wait}</b>` : ''}</button>`).join('');
  // A refresh must not close the keyboard or move somebody's filters.
  if (quiet && tab === 'players' && $('found')) { fill(); return; }
  if (quiet && tab === 'stats' && $('ranks')) { rank(); return; }
  if (quiet && $('view').contains(document.activeElement) && document.activeElement.matches('input,select')) return;
  $('view').innerHTML = {home, players, team:myTeam, teams, trade, stats}[tab]();
  if (tab === 'players') fill();
  if (tab === 'stats' && $('ranks')) rank();
  if (top) { scrollTo(0, 0); $('view').focus({preventScroll:true}); }
}
const blank = (title, text, action = '') => `<div class="empty"><h2>${esc(title)}</h2><p>${esc(text)}</p>${action ? '<p><br>' + action + '</p>' : ''}</div>`;

/* ── Pick list: private, ranked, signed from when the time runs out ── */
const picks = () => D.queue.map(player).filter(p => p && p.status === 'pool');
const canPay = p => p.price != null && p.price <= (mine()?.purse ?? 0);
async function saveQueue(ids) {
  D.queue = ids; sheet?.(); draw(false, true);
  if (queueState) { queueState = 'again'; return; }
  let r;
  do { queueState = 'saving'; r = await call('/api/draft-room/action', {action:'queue', lot_ids:D.queue}); } while (r.ok && queueState === 'again');
  queueState = '';
  if (!r.ok) { toast(r.message || 'Your pick list was not saved.', true); load(true); }
}
function pickList() {
  if (!mine() || ['completed','cancelled'].includes(D.season.status)) return '';
  const list = picks(), more = D.players.filter(p => p.status === 'pool' && starred(p) && !D.queue.includes(p.id)), st = D.state;
  const use = !st.seconds ? 'There is no pick timer now, so nothing is signed from this list by itself.' : ['skip','auto'].includes(st.policy) ? 'If your time runs out, the bot signs the first player here you can still take. Only you see it.' : 'When time runs out in this draft it pauses, so nothing is signed from this list by itself.';
  return `<section class="block"><div class="head-row"><h2>My pick list</h2>${more.length ? `<button class="link" data-do="queue-stars">Add my shortlist</button>` : ''}</div><p class="small muted" style="margin:4px 0 8px">${use}</p>
    ${list.length ? `<ol class="rows">${list.map((p, i) => `<li class="keep-row pick-row"><span class="place num">${i + 1}</span><button class="row r-${code(p.role)}" data-do="player" data-id="${p.id}"><span class="ovr">${p.rating}</span><span class="grow"><b>${esc(p.name)}</b><span class="small muted">${code(p.role)} · ${money(p.price)}${canPay(p) ? '' : ' · more than your purse'}</span></span></button><button class="mini" data-do="queue-up" data-id="${p.id}" aria-label="Move ${esc(p.name)} up" ${i ? '' : 'disabled'}>↑</button><button class="mini" data-do="queue" data-id="${p.id}" aria-label="Remove ${esc(p.name)} from the pick list">×</button></li>`).join('')}</ol>` : '<p class="btns"><button class="btn" data-do="pickable">Choose players</button></p>'}</section>`;
}

/* ── Draft ── */
function home() {
  const t = team(D.clock_team), st = D.state, pre = D.preseason, me = mine(), s = left(), first = picks().find(canPay);
  let hero;
  if (pre.open) hero = `<div class="clock"><div class="clock-in">${crest(me || D.teams[0])}<div><p class="muted">Before the draft</p><h2>Trade &amp; Retain is open</h2>${pre.closes_at ? `<p>Closes in <span class="num time" data-closes>${closeText(toClose())}</span></p><p class="small">${esc(closeDay())}</p>` : '<p class="small">Swap or keep players from last season’s squads. The rest go into the draft.</p>'}${me && !me.retained ? '<p class="nudge">You have not retained anyone yet.</p>' : ''}</div></div>${me ? `<div class="btns"><button class="btn main" data-do="tab" data-tab="team">Choose who to retain</button><button class="btn" data-do="tab" data-tab="trade">Make a trade</button></div>` : ''}</div>`;
  else if (['live','paused'].includes(D.season.status) && t) hero = `<div class="clock ${t.mine ? 'mine' : ''}" ${tone(t)}><div class="clock-in">${crest(t)}<div><p class="muted">${t.mine ? 'Your turn to pick' : live() ? 'On the clock' : 'Draft paused'}</p><h2>${esc(t.name)}</h2>${s == null ? '<p class="small muted">No time limit</p>' : `<span class="num time" data-clock>${mmss(s)}</span>`}</div></div>${st.can_pick ? `<div class="btns">${first ? `<button class="btn main" data-do="pick" data-id="${first.id}">Pick ${esc(first.name)}</button>` : ''}<button class="btn ${first ? '' : 'main'}" data-do="pickable">${first ? 'Someone else' : 'Choose a player'}</button><button class="btn" data-do="skip">Skip turn</button></div>` : ''}</div>`;
  else if (st.starts_at) hero = `<div class="clock"><div class="clock-in">${crest(me || D.teams[0])}<div><p class="muted">The draft starts in</p><span class="num time" data-starts>${startText(toStart())}</span><p class="small">${D.upcoming.find(u => u.team === me?.id) ? `You have pick ${D.upcoming.find(u => u.team === me.id).no}. ` : ''}${me ? 'Look at the pool and fill your pick list now.' : 'Trade &amp; Retain is closed.'}</p></div></div><div class="btns"><button class="btn main" data-do="tab" data-tab="players">See the player pool</button></div></div>`;
  else hero = `<div class="clock"><div class="clock-in">${crest(me || D.teams[0])}<div><h2>${D.season.status === 'completed' ? 'The draft is finished' : 'The draft has not started'}</h2><p class="small muted">${D.season.status === 'completed' ? 'All final squads are in Teams.' : 'Study the pool and shortlist players now.'}</p></div></div></div>`;
  const pool = D.players.filter(p => p.status === 'pool'), stars = pool.filter(starred);
  let round = null;
  const queue = D.upcoming.map(u => { const x = team(u.team), head = u.round !== round ? `<li class="turn">Round<b class="num">${u.round}</b></li>` : ''; round = u.round; return head + `<li class="${x?.mine ? 'mine' : ''}">${crest(x)}<span>${x?.mine ? 'You' : 'Pick ' + u.no}</span></li>`; }).join('');
  const next = me ? D.upcoming.findIndex(u => u.team === me.id) : -1;
  const top = Math.max(1, ...D.teams.map(x => x.opening));
  const bell = D.alerts && !D.alerts.on && !['completed','cancelled'].includes(D.season.status) ? `<section class="block bell"><div><h2>Get turn alerts</h2><p class="small muted">Open the draft bot and press Start once. It then tells you in private when you’re next, when it’s your turn and when 2 minutes are left.</p></div>${/^https:\/\/t\.me\//.test(D.alerts.link || '') ? `<button class="btn" data-do="bot">Open the bot</button>` : ''}</section>` : '';
  const done = me && ['live','paused'].includes(D.season.status) && me.done ? `<section class="block bell"><div><h2>${me.left ? 'Your draft is finished' : 'Your squad is complete'}</h2><p class="small muted">You have no more turns in this draft.</p></div>${me.left ? '<button class="btn" data-do="return">Come back</button>' : ''}</section>` : '';
  const leave = me?.may_leave ? `<section class="block bell"><div><h2>Happy with your squad?</h2><p class="small muted">Your ${me.size} players meet every squad rule. You can stop here and skip the rest of your turns.</p></div><button class="btn" data-do="done">I’m done</button></section>` : '';
  return hero + (done || bell) + leave
    + (queue ? `<section class="block"><div class="head-row"><h2>Coming up</h2><span class="muted small">${next > 0 ? next + (next === 1 ? ' turn' : ' turns') + ' until yours' : ''}${D.skipped ? ` · ${D.skipped} skipped` : ''}</span></div><ol class="queue">${queue}</ol></section>` : '')
    + (done ? '' : pickList())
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
  bat:['Best batting', (a, b) => b.bat - a.bat], bowl:['Best bowling', (a, b) => b.bowl - a.bowl], name:['Name A–Z', () => 0],
  runs:['Most runs last season', (a, b) => (lastOf(b)?.r || 0) - (lastOf(a)?.r || 0)], wkts:['Most wickets last season', (a, b) => (lastOf(b)?.w || 0) - (lastOf(a)?.w || 0)]};
function card(p) {
  const t = team(p.status === 'signed' ? p.team : p.prev);
  return `<button class="card r-${code(p.role)} ${p.status === 'signed' ? 'gone' : ''}" data-do="player" data-id="${p.id}"><span class="art"><span class="big">${p.rating}</span><span class="role">${code(p.role)}</span>${p.photo ? shot(p, 'shot') : `<span class="ini" aria-hidden="true">${esc(initials(p.name).slice(0, 2))}</span>`}${crest(t)}</span><span class="txt"><b>${esc(p.name)}</b><span class="tag">${esc(p.country)} · ${esc(p.version)}</span><span class="tag">${t ? (p.status === 'signed' ? 'Signed: ' : 'Was: ') + esc(t.name) : 'New to the draft'}</span>${brief(p) ? `<span class="tag form">${brief(p)}</span>` : ''}<span class="foot"><span class="cost">${price(p)}</span>${starred(p) ? '<span class="star" aria-label="On your shortlist">★</span>' : ''}</span></span></button>`;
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
  const list = squad(t.id), prev = former(t.id), pre = D.preseason, planning = pre.open && t.id === mine()?.id, view = teamView === 'keep' && !planning ? 'prev' : teamView || (planning ? 'keep' : pre.open || !list.length && prev.length ? 'prev' : 'squad');
  const spent = list.reduce((n, p) => n + (p.paid || 0), 0);
  let body;
  if (view === 'keep') body = keeper(t);
  else if (view === 'squad') body = list.length ? `<section class="block"><div class="head-row"><h2>Strongest eleven</h2></div>${ground(list)}</section><section class="block stack"><h2>Squad balance</h2>${needs(list)}</section><section class="block"><h2>Signed players</h2><ul class="rows">${list.map(p => line(p, p.role + (p.retained ? ' · Retained' : ' · Drafted'))).join('')}</ul></section>`
    : `<section class="block">${ground([])}${blank('No signed players yet', pre.open ? 'Retained players appear here first.' : 'Signings appear here as the draft goes on.')}</section>`;
  else {
    const bands = pre.enabled ? `<section class="block stack"><h2>Players kept</h2>${placeStrip(D.players.filter(p => p.team === t.id && p.retained))}</section>` : '';
    const worth = prev.filter(p => p.status === 'pool').reduce((n, p) => n + (p.price || 0), 0);
    body = bands + `<section class="block"><div class="head-row"><h2>Previous squad</h2><span class="small muted">${prev.length} players · ${money(worth)}</span></div>${prev.length ? `<ul class="rows">${prev.map(p => line(p, p.status === 'signed' ? (p.retained && p.team === t.id ? 'Retained' : 'Signed by ' + (team(p.team)?.name || 'another team')) : p.role + (pre.open ? canKeep(p) ? ' · Keep or trade' : ' · Trade only' : ' · In the draft pool'), p.status === 'pool' ? money(p.price) + (p.keep === 0 && canKeep(p) ? '<small>free to keep</small>' : '') : price(p))).join('')}</ul>` : blank('No previous squad', 'No last-season players are linked to this franchise.')}</section>`;
  }
  return `<div class="team-head" ${tone(t)}>${crest(t)}<div><h2>${esc(t.name)}</h2><p class="small">${esc(t.owner ? 'Owner: ' + t.owner : t.mine ? 'Your franchise' : '')}</p></div></div>
  ${view === 'keep' ? '' : `<dl class="facts"><div><dt>Purse left</dt><dd>${money(t.purse)}</dd></div><div><dt>Spent</dt><dd>${money(spent)}</dd></div><div><dt>Squad</dt><dd>${t.size}/${D.state.max_squad_size}</dd></div></dl><div class="bar" ${tone(t)} role="img" aria-label="${money(t.purse)} of ${money(t.opening)} left"><i style="width:${Math.max(0, Math.min(100, t.purse / (t.opening || 1) * 100))}%"></i></div>`}
  <div class="seg" style="margin-top:18px">${planning ? `<button data-do="view" data-view="keep" ${pressed(view === 'keep')}>Retain</button>` : ''}<button data-do="view" data-view="squad" ${pressed(view === 'squad')}>Squad</button><button data-do="view" data-view="prev" ${pressed(view === 'prev')}>Previous squad</button></div>${body}`;
}
/* ── Retain: fill the slots each rating group allows, then confirm them together ── */
function keeper(t) {
  const bands = D.preseason.bands, chosen = planned(), cost = chosen.reduce((n, p) => n + p.keep, 0), after = t.purse - cost;
  const limit = bands.reduce((n, b) => n + b[2], 0), places = Math.max(0, D.state.max_squad_size - t.size - chosen.length);
  const signed = D.players.filter(p => p.team === t.id && p.retained).sort((a, b) => b.rating - a.rating);
  const row = (p, button, note) => `<li class="keep-row"><button class="row r-${code(p.role)}" data-do="player" data-id="${p.id}">${face(p)}<span class="grow"><b>${esc(p.name)}</b><span class="small muted"><span class="num">${note}</span> · ${brief(p) || esc(p.role)}</span></span><span class="ovr">${p.rating}</span></button>${button}</li>`;
  const group = (b, i) => { const [lo, hi] = b, max = placesIn(b, x => kept(t.id, x) + planned(x).length), inBand = p => lo <= p.rating && p.rating <= hi, have = signed.filter(inBand), want = chosen.filter(inBand).sort((x, y) => y.rating - x.rating);
    const left = former(t.id).filter(p => p.status === 'pool' && inBand(p) && !plan.has(p.id)), open = Math.max(0, max - have.length - want.length);
    if (!have.length && !want.length && !left.length) return `<section class="block keep none"><div class="head-row"><h3>${lo ? `Rated ${lo}–${hi}` : `Rated ${hi} or lower`}</h3><span class="small muted">Nobody in your previous squad</span></div></section>`;
    return `<section class="block keep"><div class="head-row"><h2>${lo ? `Rated ${lo}–${hi}` : `Rated ${hi} or lower`}</h2><span class="small muted">${open ? `${hi <= 85 ? 'Free · ' : ''}room for ${open}` : 'No place left'}</span></div><ul class="rows">
      ${have.map(p => row(p, `<button class="link warn" data-do="release" data-id="${p.id}" aria-label="Release ${esc(p.name)}">Release</button>`, p.paid ? money(p.paid) : 'Free')).join('')}
      ${want.map(p => row(p, `<button class="link" data-do="unplan" data-id="${p.id}" aria-label="Take ${esc(p.name)} out of the plan">Remove</button>`, p.keep ? money(p.keep) : 'Free')).join('')}
      ${open ? `<li>${left.length ? `<button class="slot-row" data-do="keep-from" data-band="${i}"><span class="num" aria-hidden="true">+</span><span><b>Choose ${open === 1 ? 'a player' : `up to ${open} players`}</b><span class="small muted">${left.length} in your previous squad</span></span></button>` : '<p class="small muted" style="padding:12px 0">Nobody left from your previous squad in this group.</p>'}</li>` : ''}</ul></section>`; };
  const waiting = D.preseason.offers.filter(o => plan.has(o.out) || plan.has(o.inc)).length;
  return `${closeLine()}<div class="plan-sum"><dl class="facts"><div><dt>Retaining</dt><dd>${signed.length + chosen.length}/${limit}</dd></div><div><dt>Cost</dt><dd>${money(cost + signed.reduce((n, p) => n + (p.paid || 0), 0))}</dd></div><div><dt>Purse after</dt><dd class="${after < 0 ? 'short' : ''}">${money(after)}</dd></div></dl><div class="bar" ${tone(t)} role="img" aria-label="${money(after)} of ${money(t.opening)} left"><i style="width:${Math.max(0, Math.min(100, after / (t.opening || 1) * 100))}%"></i></div>
    <p class="small muted" style="margin-top:12px">${places ? `That leaves ${money(Math.floor(Math.max(0, after) / places))} for each of the other ${places} places in your squad.` : 'Your squad would be full.'}</p>
    ${placeStrip([...signed, ...chosen])}${D.preseason.spare_top ? '<p class="small muted" style="margin-top:8px">An empty paid place can hold a lower-rated player.</p>' : ''}</div>
    ${bands.map(group).join('')}
    <details class="block rules"><summary>Retention rules</summary><ul class="small"><li>Only players from your previous squad, including any you traded for.</li>${bands.map(([lo, hi, max]) => `<li>Rated ${lo ? lo + '–' + hi : hi + ' or lower'}: ${max} ${max === 1 ? 'place' : 'places'}${hi <= 85 ? ', free of charge' : ', at the draft price'}.</li>`).join('')}${D.preseason.spare_top ? '<li>An empty paid place can hold a lower-rated player, never a higher-rated one.</li>' : ''}<li>Retained players use your purse and a place in your squad.</li><li>You can release a retained player for a full refund until Trade &amp; Retain closes.</li></ul></details>
    ${chosen.length ? `<div class="plan-bar"><div><b class="num">${money(cost)}</b><span class="small">${chosen.length} ${chosen.length === 1 ? 'player' : 'players'} in your plan${waiting ? ` · ${waiting} waiting ${waiting === 1 ? 'trade offer' : 'trade offers'} will be withdrawn` : ''}</span></div><button class="btn main" data-do="keep-all" ${after < 0 ? 'disabled' : ''}>${after < 0 ? 'Over your purse' : 'Review and retain'}</button></div>` : ''}`;
}
function keepFrom(i) {
  const b = D.preseason.bands[i], t = mine(), list = former(t.id).filter(p => p.status === 'pool' && b[0] <= p.rating && p.rating <= b[1] && !plan.has(p.id));
  if (!list.some(roomFor)) { hide(); draw(); return; }
  const left = t.purse - planned().reduce((n, p) => n + p.keep, 0);
  show(b[0] ? `Rated ${b[0]}–${b[1]}` : `Rated ${b[1]} or lower`, `<p class="small muted" style="margin:4px 0 8px">${money(left)} left in your plan.</p><ul class="rows">${list.map(p => `<li><button class="row r-${code(p.role)}" data-do="plan" data-id="${p.id}" data-band="${i}" ${p.keep > left ? 'disabled' : ''}>${face(p)}<span class="grow"><b>${esc(p.name)}</b><span class="small muted">${p.keep > left ? 'More than your plan has left' : code(p.role) + (brief(p) ? ' · ' + brief(p) : '')}</span></span><span class="ovr">${p.rating}</span><span class="price">${p.keep ? money(p.keep) : 'Free'}</span></button></li>`).join('')}</ul>`, () => keepFrom(i));
}
function myTeam() { const t = mine(); return t ? teamPage(t) : blank('No franchise is linked to you', 'Owners and co-owners see their squad, purse and previous players here. Ask the organiser to add your Telegram account.', '<button class="btn" data-do="tab" data-tab="teams">See all teams</button>'); }
function teams() {
  const t = team(teamId);
  if (t) return `<div class="head-row"><button class="link" data-do="all-teams">← All teams</button>${(D.preseason.open || D.trades?.open) && mine() && !t.mine ? `<button class="btn" data-do="trade-with" data-id="${t.id}">Trade with them</button>` : ''}</div>${teamPage(t)}`;
  return `<h2 style="margin:12px 0 6px">Teams</h2><ul class="rows">${D.teams.map(x => `<li><button class="row" data-do="team" data-id="${x.id}">${crest(x)}<span class="grow"><b>${esc(x.name)}</b><span class="small muted">${x.mine ? '<span class="star">Your team</span> · ' : ''}${x.size}/${D.state.max_squad_size} signed · ${x.retained} retained</span></span><span class="price">${money(x.purse)}<small>left</small></span></button></li>`).join('')}</ul>`;
}

/* ── Trade ── */
function trade() {
  const pre = D.preseason, me = mine();
  if (D.trades) return signedTrades();
  if (!pre.open) return blank('Trades are closed', !pre.enabled ? 'The organiser has not opened Trade & Retain for this draft.' : 'Trade & Retain is over. Teams can trade the players they sign once the draft starts.');
  const offerCard = o => { const p = player(o.out), q = player(o.inc), a = team(o.a), b = team(o.b); if (!p || !q) return '';
    const flip = b?.mine, who = (x, t, word) => `<div><span class="small muted">${word || esc(t?.name) + ' give'}</span><b>${esc(x.name)}</b><span class="small">${x.rating} ${code(x.role)} · ${money(x.price)}</span>${word ? `<span class="small muted">${esc(t?.name)}</span>` : ''}</div>`;
    const give = flip ? who(q, b, 'You give') : who(p, a, a?.mine && 'You give'), get = flip ? who(p, a, 'You get') : who(q, b, a?.mine && 'You get');
    return `<li class="offer ${o.can_accept ? 'in' : ''}"><div class="swap">${give}<span aria-hidden="true">⇄</span>${get}</div><div class="btns">${o.can_accept ? `<button class="btn main" data-do="answer" data-token="${esc(o.token)}" data-yes="1">Accept trade</button>` : ''}${o.can_cancel ? `<button class="btn warn" data-do="answer" data-token="${esc(o.token)}">${team(o.b)?.mine ? 'Decline' : 'Withdraw offer'}</button>` : ''}</div></li>`; };
  const incoming = pre.offers.filter(o => team(o.b)?.mine), sent = pre.offers.filter(o => !team(o.b)?.mine);
  const group = (title, rows) => rows.length ? `<section class="block"><h2 style="margin-bottom:12px">${title}</h2><ul class="stack">${rows.map(offerCard).join('')}</ul></section>` : '';
  if (!me) return group('Trade offers', pre.offers) || blank('Only owners can trade', 'Owners and co-owners swap players from their previous squads here.');
  const a = player(deal.mine), b = player(deal.theirs), slot = (p, side, text) => p ? `<button class="slot full" data-do="choose" data-side="${side}">${face(p)}<b>${esc(p.name)}</b><span class="small">${p.rating} ${code(p.role)} · ${money(p.price)}</span><span class="small muted">${esc(team(p.prev)?.name)}</span></button>` : `<button class="slot" data-do="choose" data-side="${side}"><span class="num" style="font-size:34px" aria-hidden="true">+</span>${text}</button>`;
  const gap = a && b ? (b.price || 0) - (a.price || 0) : 0;
  return closeLine() + group('Offers for you', incoming)
    + `<section class="block" style="margin-top:14px"><h2>New trade</h2><p class="muted small" style="margin:5px 0 14px">One player for one player, from last season’s squads. Prices stay with the players and no trade cash moves.</p><div class="deal">${slot(a, 'mine', 'Choose your player')}${slot(b, 'theirs', 'Choose their player')}</div>
    ${a && b ? `<p class="scale" style="margin-top:12px">${gap ? `You get the ${gap > 0 ? 'higher' : 'lower'}-priced player, by <b class="num">${money(Math.abs(gap))}</b>.` : 'Both players have the same price.'} Rating: ${a.rating} for ${b.rating}.</p>` : ''}
    <p class="btns" style="margin-top:12px"><button class="btn main" data-do="offer" ${a && b ? '' : 'disabled'}>Send offer</button></p></section>` + group('Waiting for an answer', sent);
}

/* Signed players, from the first turn on: several a side, cash either way, a Draft Admin's approval. */
const lotsOf = ids => ids.map(player).filter(Boolean);
const worth = ids => lotsOf(ids).reduce((sum, p) => sum + (p.paid || 0), 0);
const lakhs = () => offer.pays ? offer.pays * Math.round((Number(offer.cash) || 0) * 100) : 0;
const signed = v => (v > 0 ? '+' : v < 0 ? '−' : '') + money(Math.abs(v));
// An offer as this person reads it: their own side first.
function asMine(o) {
  const flip = !!team(o.b)?.mine && !team(o.a)?.mine, me = team(flip ? o.b : o.a), them = team(flip ? o.a : o.b);
  return {me, them, own:!!me?.mine, give:flip ? o.get : o.give, get:flip ? o.give : o.get, pay:flip ? -o.cash : o.cash};
}
const after = v => worth(v.give) - worth(v.get) - v.pay;
const pack = (title, ids) => `<div><span class="small muted">${title}</span>${lotsOf(ids).map(p => `<b>${esc(p.name)}</b><span class="small">${p.rating} ${code(p.role)} · ${price(p)}</span>`).join('') || '<b>No player</b>'}</div>`;
function terms(v) {
  const cash = v.pay ? `<p class="small">${v.own ? (v.pay > 0 ? 'You pay' : 'They pay') : esc((v.pay > 0 ? v.me : v.them)?.name) + ' pay'} <b class="num">${money(Math.abs(v.pay))}</b> cash on top.</p>` : '';
  const purse = (t, change, word) => `<tr><td>${word}</td><td>${money(t.purse)} → ${money(t.purse + change)}</td></tr>`;
  return `<div class="swap">${pack(v.own ? 'You give' : esc(v.me?.name) + ' give', v.give)}<span aria-hidden="true">⇄</span>${pack(v.own ? 'You get' : esc(v.them?.name) + ' give', v.get)}</div>${cash}
    <table class="sum purse">${purse(v.me, after(v), v.own ? 'Your purse' : esc(v.me.name))}${purse(v.them, -after(v), esc(v.them.name))}</table>`;
}
function signedTrades() {
  const T = D.trades, me = mine();
  const card = o => { const v = asMine(o); if (!v.me || !v.them) return '';
    const b = (what, label, cls = '') => `<button class="btn ${cls}" data-do="${what}" data-id="${o.id}">${label}</button>`;
    return `<li class="offer ${o.can_answer || o.can_approve ? 'in' : ''}"><div class="head-row"><h3>${v.own ? esc(v.them.name) : `${esc(v.me.name)} and ${esc(v.them.name)}`}</h3><span class="small muted">${o.counter ? 'Counter ' : ''}#${o.id}</span></div>${terms(v)}${o.note ? `<p class="small">“${esc(o.note)}”</p>` : ''}
      <div class="btns">${o.can_answer ? b('t-accept', 'Accept', 'main') + b('t-counter', 'Counter') + b('t-reject', 'Reject', 'warn') : ''}${o.can_cancel ? b('t-cancel', 'Withdraw offer', 'warn') : ''}${o.can_approve ? b('t-approve', 'Approve', 'main') + b('t-veto', 'Veto', 'warn') : ''}</div>${o.status === 'pending_admin' && !o.can_approve ? '<p class="small muted">Both teams agreed. A Draft Admin decides next.</p>' : ''}</li>`; };
  const group = (title, rows) => rows.length ? `<section class="block"><h2 style="margin-bottom:12px">${title}</h2><ul class="stack">${rows.map(card).join('')}</ul></section>` : '';
  const agreed = T.offers.filter(o => o.status === 'pending_admin'), open = T.offers.filter(o => o.status !== 'pending_admin');
  const block = T.block.map(x => [player(x.lot), x.note]).filter(([p]) => p);
  const names = list => esc(list.join(', ') || 'no player');
  const logRow = t => { const v = {a:team(t.a), b:team(t.b)}; if (!v.a || !v.b) return '';
    return `<li class="done-trade ${t.undone ? 'undone' : ''}"><div class="grow"><b>${esc(v.a.name)}</b> <span class="small">gave ${names(t.give)}</span><br><b>${esc(v.b.name)}</b> <span class="small">gave ${names(t.get)}</span>${t.cash ? `<br><span class="small muted">${esc((t.cash > 0 ? v.a : v.b).name)} paid ${money(Math.abs(t.cash))} cash</span>` : ''}${t.undone ? '<br><span class="small muted">Undone</span>' : ''}</div>${t.can_undo ? `<button class="btn warn" data-do="t-undo" data-id="${t.id}">Undo</button>` : ''}</li>`; };
  return (T.open ? '' : `<p class="scale" style="margin-top:14px">${esc(T.closed)}</p>`)
    + group('For you to approve', agreed.filter(o => o.can_approve)) + group('Offers for you', open.filter(o => o.can_answer))
    + (T.open && me ? builder(me) : '') + group('Waiting for an answer', open.filter(o => !o.can_answer)) + group('Waiting for approval', agreed.filter(o => !o.can_approve))
    + `<section class="block"><h2>Trade block</h2>${block.length ? `<ul class="rows">${block.map(([p, note]) => line(p, [team(p.team)?.name, note].filter(Boolean).join(': '))).join('')}</ul>` : `<p class="muted" style="margin-top:8px">${me ? 'Nobody is listed. Open one of your players to put them up for offers.' : 'No team has put a player up for offers.'}</p>`}</section>`
    + `<section class="block"><h2>Completed trades</h2>${T.log.length ? `<ul class="rows">${T.log.map(logRow).join('')}</ul>` : '<p class="muted" style="margin-top:8px">No trades yet.</p>'}</section>`;
}
function builder(me) {
  const T = D.trades, them = team(offer.other);
  const side = (key, title, ids) => `<button class="slot pack ${ids.length ? 'full' : ''}" data-do="t-choose" data-side="${key}" ${key === 'get' && !them ? 'disabled' : ''}><span class="small muted">${title}</span>${lotsOf(ids).map(p => `<span class="one"><b>${esc(p.name)}</b><span class="small">${p.rating} ${code(p.role)} · ${price(p)}</span></span>`).join('')}<span class="add">${ids.length ? 'Change' : '+ Choose players'}</span></button>`;
  const pay = [[0, 'No cash'], [1, 'You pay'], [-1, 'They pay']];
  return `<section class="block" id="build"><div class="head-row" style="margin-bottom:12px"><h2>${offer.answer ? `Counter trade #${offer.answer.id}` : 'New trade'}</h2>${offer.answer || offer.give.length || offer.get.length ? '<button class="link" data-do="t-clear">Clear</button>' : ''}</div>
    <label class="field">Trade with<select data-in="t-other" ${offer.answer ? 'disabled' : ''}><option value="">Choose a team</option>${D.teams.filter(t => !t.mine).map(t => `<option value="${t.id}" ${t.id === offer.other ? 'selected' : ''}>${esc(t.name)}</option>`).join('')}</select></label>
    <div class="deal" style="margin-top:12px">${side('give', 'You give', offer.give)}${side('get', 'You get', offer.get)}</div>
    ${T.cash ? `<div class="seg" style="margin-top:12px" role="group" aria-label="Cash on top">${pay.map(([v, label]) => `<button data-do="t-pays" data-value="${v}" ${pressed(offer.pays === v)}>${label}</button>`).join('')}</div>${offer.pays ? `<label class="field" style="margin-top:10px">Cash in Cr${T.max_cash ? `, at most ${T.max_cash / 100}` : ''}<input type="number" inputmode="decimal" min="0" step="0.05" data-in="t-cash" value="${esc(offer.cash)}"></label>` : ''}` : ''}
    <label class="field" style="margin-top:12px">Message, if you like<input data-in="t-note" maxlength="200" value="${esc(offer.note)}"></label>
    <div id="t-sum">${sums(me, them)}</div></section>`;
}
function sums(me, them) {
  if (!them || !(offer.give.length || offer.get.length)) return `<p class="small muted" style="margin-top:12px">Contract prices move with the players: you get back what you paid for a player you give, and pay the price of a player you get. A team may give nobody. Up to ${D.trades.players} players from each.</p><p class="btns" style="margin-top:12px"><button class="btn main" disabled>Send offer</button></p>`;
  const change = after({give:offer.give, get:offer.get, pay:lakhs()}), size = offer.get.length - offer.give.length, max = D.state.max_squad_size;
  const row = (t, move, places, word) => `<tr><td>${word}<br><span class="small muted">Squad ${t.size} → ${t.size + places} of ${max}</span></td><td class="${t.purse + move < 0 || t.size + places > max ? 'bad' : ''}">${money(t.purse + move)}<br><span class="small">${move ? signed(move) : 'No change'}</span></td></tr>`;
  return `<table class="sum purse" style="margin-top:12px">${row(me, change, size, 'Your purse after')}${row(them, -change, -size, esc(them.name))}</table>
    ${D.trades.approval ? '<p class="small muted" style="margin-top:8px">When they accept, a Draft Admin approves the trade.</p>' : ''}<p class="btns" style="margin-top:12px"><button class="btn main" data-do="t-send">${offer.answer ? 'Send counter-offer' : 'Send offer'}</button></p>`;
}
function choosePack(side) {
  const t = side === 'give' ? mine() : team(offer.other), limit = D.trades.players, at = $('sheet').hidden ? 0 : document.querySelector('.sheet-card').scrollTop;
  const list = squad(t.id), row = p => { const on = offer[side].includes(p.id), can = canMove(p);
    return `<li><button class="row r-${code(p.role)}" data-do="t-take" data-side="${side}" data-id="${p.id}" ${pressed(on)} ${can ? '' : 'disabled'}><span class="tick" aria-hidden="true">${on ? '✓' : ''}</span>${face(p)}<span class="grow"><b>${esc(p.name)}</b><span class="small muted">${can ? esc(p.role) : 'Already traded in this window'}</span></span><span class="ovr">${p.rating}</span><span class="price">${price(p)}</span></button></li>`; };
  show(side === 'give' ? 'You give' : `From ${t.name}`, list.length ? `<p class="small muted">Choose up to ${limit}. The price is what the player cost and moves with them.</p><ul class="rows">${list.map(row).join('')}</ul><p class="btns done-bar"><button class="btn main" data-do="close">Done${offer[side].length ? `, ${offer[side].length} chosen` : ''}</button></p>` : blank('No signed players', 'This squad is still empty.'));
  document.querySelector('.sheet-card').scrollTop = at;
}
const theOffer = d => D.trades?.offers.find(o => o.id === Number(d.id));
const asking = (title, text, action, d, label, cls = 'main', extra = '') => show(title, `${text}${extra}<div class="btns" style="margin-top:16px"><button class="btn ${cls}" data-do="${action}" data-id="${d.id}">${label}</button><button class="btn" data-do="close">Back</button></div>`);

/* ── Stats ── */
const BOARDS = [['r','Runs',f => f.r, f => `SR ${fixed(f.sr, 1)} · HS ${best(f)}`], ['w','Wickets',f => f.w, f => `Econ ${fixed(f.econ)} · best ${f.bf || '–'}`], ['s6','Sixes',f => f.s6, f => `${plain(f.s4)} fours`], ['s4','Fours',f => f.s4, f => `${plain(f.s6)} sixes`],
  ['avg','Batting average',f => f.avg, f => `${f.r} runs`, 'bat'], ['sr','Strike rate',f => f.sr, f => `${f.r} runs`, 'bat'], ['econ','Economy',f => f.econ, f => `${f.w} wickets`, 'bowl', true], ['bavg','Bowling average',f => f.bavg, f => `${f.w} wickets`, 'bowl', true],
  ['hs','Highest score',f => f.hs, f => `${f.r} runs`], ['best','Best bowling',f => f.best, f => `${f.w} wickets`], ['f50','Fifties',f => f.f50, f => `${plain(f.f100)} hundreds`], ['f100','Hundreds',f => f.f100, f => `${plain(f.f50)} fifties`],
  ['potm','Match awards',f => f.potm, f => `${f.r} runs · ${f.w} wickets`], ['m','Matches',f => f.m, f => `${f.r} runs · ${f.w} wickets`]];
const named = name => D.teams.find(t => t.name.trim().toLowerCase() === String(name || '').trim().toLowerCase());
const chip = (label, action, value, on) => `<button class="chip" data-do="${action}" data-value="${esc(value)}" ${pressed(on)}>${esc(label)}</button>`;
function honours(s) {
  const prize = (label, x, unit) => x ? `<li><span class="small muted">${label}</span><b>${esc(x.player || x.team)}</b><span class="small">${[x.player && x.team && esc(x.team), x.value && esc(x.value) + (/^\d+$/.test(x.value) ? unit : '')].filter(Boolean).join(' · ')}</span></li>` : '';
  const who = s.champion?.team, t = named(who);
  return `<div class="clock" ${tone(t)}><div class="clock-in">${t ? crest(t) : `<span class="crest"><span>${esc(who ? initials(who) : tagOf(s).slice(0, 4))}</span></span>`}<div><p class="muted">${who ? (s.no ? `Season ${s.no}` : esc(s.name)) + ' champions' : esc(s.stage || '')}</p><h2>${esc(who || (s.no ? `Season ${s.no}` : s.name))}</h2>${s.runner_up?.team ? `<p class="small">Beat ${esc(s.runner_up.team)} in the final</p>` : ''}</div></div></div>
    <ul class="prizes">${prize('Most runs', s.orange_cap, ' runs') + prize('Most wickets', s.purple_cap, ' wickets') + prize('Player of the season', s.mvp, ' points')}</ul>`;
}
function stats() {
  if (!S || S.wait) return '<p class="loading" role="status">Loading the statistics…</p>';
  if (S.failed) return blank('Stats did not load', S.failed, '<button class="btn" data-do="stats-again">Try again</button>');
  if (!S.players.length && !S.seasons.length) return blank('No league stats yet', 'Finished seasons appear here with every player’s figures.');
  const s = S.at.get(statSeason), me = mine();
  const past = S.seasons.filter(x => x.champion?.team || x.stats);
  const all = `<section class="block" style="margin-top:14px"><h2>Season by season</h2><ul class="rows">${past.map(x => { const t = named(x.champion?.team); return `<li><button class="row" data-do="stat-season" data-value="${esc(x.ref)}">${t ? crest(t) : `<span class="crest"><span>${esc(tagOf(x).slice(0, 4))}</span></span>`}<span class="grow"><b>${esc(x.champion?.team || x.stage || x.name)}</b><span class="small muted">${x.champion?.team ? 'Champions, ' : ''}${esc(x.no ? 'Season ' + x.no : x.name)}</span></span><span class="price">${x.stats ? plain(x.runs) + '<small>runs</small>' : ''}</span><span class="price">${x.stats ? plain(x.wickets) + '<small>wickets</small>' : ''}</span></button></li>`; }).join('')}</ul></section>`;
  return `${S.scopes.length > 1 ? `<label class="field" style="margin:10px 0">Competition<select data-in="scope">${S.scopes.map(x => `<option value="${esc(x.key)}" ${x.key === S.scope ? 'selected' : ''}>${esc(x.label)}</option>`).join('')}</select></label>` : `<h2 style="margin:12px 0">${esc(S.label)}</h2>`}
  <div class="chips">${chip('All seasons', 'stat-season', '', !s)}${S.seasons.map(x => chip(x.no ? 'Season ' + x.no : x.name, 'stat-season', x.ref, s === x)).join('')}</div>
  ${s ? honours(s) : all}
  ${!s || s.stats ? `<section class="block"><h2>${s ? 'Best of the season' : 'Best of all seasons'}</h2><div class="chips" style="margin-top:12px">${BOARDS.map(b => chip(b[1], 'board', b[0], b[0] === board)).join('')}</div>
    <div class="search" style="margin:12px 0 4px"><input type="search" data-in="stat-q" value="${esc(statQ)}" placeholder="Player or team" aria-label="Search the statistics"><select data-in="stat-show" aria-label="Which players">${[['all','Everyone'],['pool','Still available'],...(me ? [['prev','My previous squad']] : [])].map(([v, x]) => `<option value="${v}" ${statShow === v ? 'selected' : ''}>${x}</option>`).join('')}</select></div><div id="ranks"></div></section>`
    : blank('No figures yet', 'Player figures appear after the first match of this season.')}`;
}
function rank() {
  const s = S.at.get(statSeason), [, label, value, note, needs, low] = BOARDS.find(b => b[0] === board), me = mine(), q = statQ.trim().toLowerCase();
  // A rate needs a fair sample: the tournament's own minimum, or 100 balls over all seasons.
  const least = needs ? (s ? s[needs === 'bat' ? 'min_bat' : 'min_bowl'] : 100) : 0;
  const rows = S.players.map((who, i) => ({who, i, f:s ? inSeason(who, s.ref) : figures(who.total)})).filter(x => x.f && (value(x.f) || low && x.f.bb && value(x.f) === 0) && (!needs || x.f[needs === 'bat' ? 'b' : 'bb'] >= least))
    .sort((a, b) => (low ? 1 : -1) * (value(a.f) - value(b.f)) || a.f.m - b.f.m || a.who.name.localeCompare(b.who.name));
  let place = 0, last = null; rows.forEach((x, i) => { const v = value(x.f); if (v !== last) { place = i + 1; last = v; } x.place = place; });
  const shownRows = rows.filter(x => { const p = player(S.lotOf.get(x.i)), team = x.f.team || x.who.team; return (!q || `${x.who.name} ${team}`.toLowerCase().includes(q)) && (statShow === 'all' || p && (statShow === 'pool' ? p.status === 'pool' : p.prev === me?.id && p.status !== 'out')); });
  $('ranks').innerHTML = (shownRows.length ? `<ol class="rows">${shownRows.slice(0, ranks).map(x => { const p = player(S.lotOf.get(x.i)), v = value(x.f);
    const picture = `<span class="face ${p ? 'r-' + code(p.role) : ''}">${esc(initials(x.who.name).slice(0, 2))}${x.who.pid ? shot({photo:1, pid:x.who.pid}) : ''}</span>`;
    return `<li><button class="row" data-do="who" data-id="${x.i}"><span class="place num">${x.place}</span>${picture}<span class="grow"><b>${esc(x.who.name)}</b><span class="small muted">${esc(x.f.team || x.who.team)} · ${x.f.m} ${x.f.m === 1 ? 'match' : 'matches'}</span>${p ? `<span class="small in-draft">${p.status === 'signed' ? 'Signed by ' + esc(team(p.team)?.name) : p.status === 'pool' ? 'In the draft, ' + money(p.price) : ''}</span>` : ''}</span><span class="price">${board === 'hs' ? best(x.f) : board === 'best' ? x.f.bf : ['avg','econ','bavg'].includes(board) ? fixed(v) : board === 'sr' ? fixed(v, 1) : plain(v)}<small>${note(x.f)}</small></span></button></li>`; }).join('')}</ol>` : blank('Nobody to show', q || statShow !== 'all' ? 'Try another name or show everyone.' : `Nobody has ${label.toLowerCase()} here yet.`))
    + (shownRows.length > ranks ? '<p class="btns" style="margin-top:14px"><button class="btn" data-do="more-ranks">Show more</button></p>' : '') + (needs ? `<p class="small muted" style="margin-top:12px">At least ${least} balls ${needs === 'bat' ? 'faced' : 'bowled'}.</p>` : '');
}
/** One player's seasons: a small column chart for runs and one for wickets, then every figure. */
function seasonBlock(who, p) {
  if (!who) return S?.players?.length && p ? '<section class="block"><h3>Season by season</h3><p class="small muted" style="margin-top:6px">No matches in this competition yet.</p></section>' : '';
  const lines = who.seasons.map(x => ({s:S.at.get(x[0]), team:x[1], f:figures(x.slice(2))})), total = figures(who.total);
  const span = [...S.seasons].reverse().filter(s => s.stats).slice(-8);
  const chart = (label, key, color) => { const at = ref => lines.find(x => x.s.ref === ref)?.f[key], top = Math.max(1, ...span.map(s => at(s.ref) || 0));
    return total[key] && span.length > 1 ? `<figure class="trend" style="--bar:var(${color})"><figcaption class="small muted">${label}</figcaption><ol>${span.map(s => { const v = at(s.ref); return `<li title="${esc(s.no ? 'Season ' + s.no : s.name)}: ${v == null ? 'did not play' : v + ' ' + label.toLowerCase()}"><b>${v ?? '–'}</b><i style="height:${v ? Math.max(3, v / top * 72) : 0}px"></i><span>${esc(tagOf(s).slice(0, 6))}</span></li>`; }).join('')}</ol></figure>` : ''; };
  const charts = chart('Runs', 'r', '--bat') + chart('Wickets', 'w', '--bowl');
  const row = (name, f, team) => `<tr><th scope="row">${name}${team ? `<span>${esc(team)}</span>` : ''}</th><td>${f.m}</td><td>${f.bi ? f.r : '–'}</td><td>${f.bi ? best(f) : '–'}</td><td>${fixed(f.avg, 1)}</td><td>${fixed(f.sr, 0)}</td><td>${f.wi ? f.w : '–'}</td><td>${f.bf || '–'}</td><td>${fixed(f.econ, 1)}</td></tr>`;
  return `<section class="block"><h3>Season by season</h3>${charts ? `<div class="trends">${charts}</div>` : ''}<div class="wide" tabindex="0" role="region" aria-label="Figures for each season"><table class="years"><thead><tr><th scope="col">Season</th><th scope="col">Mat</th><th scope="col">Runs</th><th scope="col">HS</th><th scope="col">Avg</th><th scope="col">SR</th><th scope="col">Wkt</th><th scope="col">Best</th><th scope="col">Econ</th></tr></thead><tbody>${lines.map(x => row(esc(x.s.no ? 'Season ' + x.s.no : x.s.name), x.f, x.team)).join('')}</tbody>${lines.length > 1 ? `<tfoot>${row('All', total)}</tfoot>` : ''}</table></div>
    <p class="small muted" style="margin-top:8px">${[['f50','fifty','fifties'],['f100','hundred','hundreds'],['s6','six','sixes'],['w3','three-wicket haul','three-wicket hauls'],['potm','match award','match awards']].filter(x => total[x[0]]).map(x => `${total[x[0]]} ${total[x[0]] === 1 ? x[1] : x[2]}`).join(' · ')}</p></section>`;
}
function openWho(i) {
  const who = S?.players?.[i], lot = S?.lotOf?.get(i); if (!who) return;
  if (lot && player(lot)?.status !== 'out') { openPlayer(lot); return; }
  show(who.name, `<div class="profile"><span class="face">${esc(initials(who.name).slice(0, 2))}${who.pid ? shot({photo:1, pid:who.pid}) : ''}</span><div><p><b>${esc(who.team)}</b></p><p class="small muted" style="margin-top:6px">Not in this draft</p></div></div>${seasonBlock(who)}`, () => openWho(i));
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
  if (plan.has(p.id)) act.push(`<button class="btn" data-do="unplan" data-id="${p.id}">Remove from my plan</button>`);
  else if (canKeep(p)) act.push(`<button class="btn main" data-do="retain" data-id="${p.id}">${p.keep ? 'Retain for ' + money(p.keep) : 'Retain for free'}</button>`);
  if (D.preseason.open && p.retained && team(p.team)?.mine) act.push(`<button class="btn warn" data-do="release" data-id="${p.id}">Release and refund</button>`);
  if (D.preseason.open && me && tradeable(p)) act.push(`<button class="btn" data-do="deal" data-id="${p.id}">${team(p.prev)?.mine ? 'Offer in a trade' : 'Ask for in a trade'}</button>`);
  if (me && canMove(p)) act.push(`<button class="btn" data-do="t-deal" data-id="${p.id}">${team(p.team)?.mine ? 'Offer in a trade' : 'Ask for in a trade'}</button>`);
  if (D.trades && p.status === 'signed' && team(p.team)?.mine) { const up = D.trades.block.some(x => x.lot === p.id); act.push(`<button class="btn" data-do="t-block" data-id="${p.id}" data-on="${up ? '' : 1}">${up ? 'Take off the trade block' : 'Put on the trade block'}</button>`); }
  if (me && p.pid) act.push(`<button class="btn" data-do="star" data-id="${p.id}" ${pressed(starred(p))}>${starred(p) ? '★ Shortlisted' : '☆ Shortlist'}</button>`);
  if (me && p.status === 'pool') act.push(`<button class="btn" data-do="queue" data-id="${p.id}" ${pressed(D.queue.includes(p.id))}>${D.queue.includes(p.id) ? `No. ${picks().indexOf(p) + 1} on my pick list` : 'Add to pick list'}</button>`);
  act.push(`<button class="btn" data-do="compare" data-id="${p.id}">${compareId && compareId !== p.id && player(compareId) ? 'Compare with ' + esc(player(compareId).name.split(' ').pop()) : 'Compare'}</button>`);
  const limit = D.preseason.open && team(p.prev)?.mine && p.status === 'pool' && full(p) ? `<p class="scale small" style="margin-bottom:12px">${band(p) ? 'No place is left in this rating group.' : `Players rated ${p.rating} cannot be retained.`} They can be traded or drafted.</p>` : '';
  show(p.name, `<div class="profile">${face(p)}<div><p><span class="ovr r-${code(p.role)}">${p.rating}</span> <b>${esc(p.role)}</b></p><p class="small muted" style="margin-top:8px">${esc(p.country)} · ${esc(p.version)} · Pool #${p.id}</p><p class="small muted">${esc(p.hand)}-hand bat · ${esc(p.bowl_style)}</p><p class="small" style="margin-top:6px">${t ? (p.status === 'signed' ? (p.retained ? 'Retained by ' : 'Signed by ') : 'Previous squad: ') + esc(t.name) : 'New to the draft'}</p></div></div>${limit}<div class="btns">${act.join('')}</div>
  <section class="block">${meter('Batting', p.bat)}${meter('Bowling', p.bowl)}</section>
  ${seasonBlock(statsOf(p), p)}
  <section class="block"><h3 style="margin-bottom:8px">Price</h3><table class="sum">${q ? `<tr><td>Base price for a ${p.rating} rating</td><td>${money(q.base_lakh)}</td></tr>${form('Last season', q.recent_matches, q.recent_score, q.recent_lakh)}${form('All CMU seasons', q.overall_matches, q.overall_score, q.overall_lakh)}` : ''}<tr><td>Draft price</td><td>${money(p.price)}</td></tr></table></section>
  ${near.length ? `<section class="block"><h3>Similar players available</h3><ul class="rows">${near.map(x => line(x)).join('')}</ul></section>` : ''}`, () => openPlayer(id));
}
function compare(id) {
  if (!compareId || compareId === id || !player(compareId)) { compareId = id; hide(); toast('Now open another player and tap Compare.'); return; }
  const a = player(compareId), b = player(id); compareId = null;
  const row = (label, x, y, text = v => v, low) => `<tr><td class="${x !== y && (x > y) !== !!low ? 'win' : ''}">${text(x)}</td><td>${label}</td><td class="${x !== y && (y > x) !== !!low ? 'win' : ''}">${text(y)}</td></tr>`;
  const fa = lastOf(a), fb = lastOf(b), last = fa && fb ? tagOf(latest()) : '', ta = statsOf(a), tb = statsOf(b), xa = ta && figures(ta.total), xb = tb && figures(tb.total), no1 = v => fixed(v, 1);
  const more = (last ? row(`Runs, ${esc(last)}`, fa.r, fb.r) + row(`Wickets, ${esc(last)}`, fa.w, fb.w) : '') + (xa && xb ? row('All runs', xa.r, xb.r) + (xa.sr && xb.sr ? row('Strike rate', xa.sr, xb.sr, no1) : '') + row('All wickets', xa.w, xb.w) + (xa.econ && xb.econ ? row('Economy', xa.econ, xb.econ, v => fixed(v), true) : '') + row('Matches', xa.m, xb.m) : '');
  show('Compare', `<table class="vs"><thead><tr><th>${esc(a.name)}</th><td></td><th>${esc(b.name)}</th></tr></thead><tbody>${row('Rating', a.rating, b.rating)}${row('Batting', a.bat, b.bat)}${row('Bowling', a.bowl, b.bowl)}${row('Price', a.price, b.price, money, true)}${a.quote && b.quote ? row('Last season form', Math.round(a.quote.recent_score), Math.round(b.quote.recent_score)) + row('All-season form', Math.round(a.quote.overall_score), Math.round(b.quote.overall_score)) : ''}${more}<tr><td>${code(a.role)}</td><td>Role</td><td>${code(b.role)}</td></tr></tbody></table><div class="btns" style="margin-top:18px"><button class="btn" data-do="player" data-id="${a.id}">Open ${esc(a.name.split(' ').pop())}</button><button class="btn" data-do="player" data-id="${b.id}">Open ${esc(b.name.split(' ').pop())}</button></div>`);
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
const ANSWER = {pick:'draft_pick_answer', skip:'draft_skip_answer', done:'draft_done_answer', preseason:'draft_preseason_answer', plan:'draft_preseason_plan_answer'};
const go = name => { tab = name; if (name !== 'teams') teamId = null; teamView = ''; hide(); draw(true); };
const DO = {
  bot:() => tg?.openTelegramLink ? tg.openTelegramLink(D.alerts.link) : window.open(D.alerts.link, '_blank', 'noopener'),
  reload:() => load(true), close:() => confirming ? DO.refuse() : hide(),
  tab:d => go(d.tab), view:d => { teamView = d.view; draw(); },
  team:d => { teamId = Number(d.id); tab = 'teams'; teamView = ''; hide(); draw(true); }, 'all-teams':() => { teamId = null; draw(true); },
  player:d => openPlayer(Number(d.id)), compare:d => compare(Number(d.id)),
  chip:d => { filters[d.key] = ['star','afford'].includes(d.key) ? !filters[d.key] : d.value; shown = 40; draw(); },
  more:() => { more = !more; draw(); }, grow:() => { shown += 60; fill(); }, clear:() => { filters = {...FRESH}; shown = 40; draw(); },
  stars:() => { filters = {...FRESH, star:true}; go('players'); }, pickable:() => { filters = {...FRESH, afford:true}; go('players'); },
  pick:d => act({action:'draft_pick', player:'#' + d.id}), skip:() => act({action:'draft_skip'}),
  done:() => act({action:'draft_done'}), return:() => act({action:'draft_return'}),
  retain:d => act({action:'draft_preseason_preview', operation:'retain', lot_id:d.id, team_id:player(d.id).prev}),
  release:d => act({action:'draft_preseason_preview', operation:'release', lot_id:d.id, team_id:player(d.id).team}),
  confirm:() => act({action:ANSWER[confirming.type], token:confirming.token, accept:true}),
  refuse:() => { const c = confirming; hide(); if (c && ANSWER[c.type]) call('/api/draft-room/action', {action:ANSWER[c.type], token:c.token, accept:false}); },
  star:async d => { const p = player(d.id), on = !starred(p), again = sheet;
    D.starred = on ? [...D.starred, p.pid] : D.starred.filter(x => x !== p.pid); again?.(); draw(false, true);
    const r = await call('/api/draft-room/action', {action:'star', lot_id:p.id, on}); if (!r.ok) { toast(r.message, true); load(true); } },
  queue:d => { const id = Number(d.id); saveQueue(D.queue.includes(id) ? D.queue.filter(x => x !== id) : [...picks().map(p => p.id), id].slice(0, 40)); },
  'queue-up':d => { const ids = picks().map(p => p.id), i = ids.indexOf(Number(d.id)); if (i > 0) { ids.splice(i - 1, 2, ids[i], ids[i - 1]); saveQueue(ids); } },
  'queue-stars':() => saveQueue([...picks(), ...D.players.filter(p => p.status === 'pool' && starred(p) && !D.queue.includes(p.id)).sort((a, b) => b.rating - a.rating)].map(p => p.id).slice(0, 40)),
  deal:d => { const p = player(d.id); if (team(p.prev)?.mine) deal.mine = p.id; else { deal.theirs = p.id; deal.other = p.prev; } go('trade'); },
  'trade-with':d => { if (D.trades) { if (offer.other !== Number(d.id)) { offer = {...NO_OFFER(), give:offer.give, other:Number(d.id)}; } go('trade'); $('build')?.scrollIntoView(); return; } deal.other = Number(d.id); deal.theirs = null; go('trade'); choose('theirs'); },
  choose:d => choose(d.side, d.from), 'choose-team':() => { deal.other = deal.theirs = null; choose('theirs'); },
  take:d => { deal[d.side] = Number(d.id); hide(); draw(); },
  'keep-from':d => keepFrom(Number(d.band)),
  plan:d => { if (roomFor(player(d.id))) plan.add(Number(d.id)); draw(); keepFrom(Number(d.band)); },
  unplan:d => { plan.delete(Number(d.id)); if (!$('sheet').hidden) hide(); draw(); },
  'keep-all':() => act({action:'draft_preseason_plan', team_id:mine().id, lot_ids:[...plan]}),
  'stats-again':() => { loadStats(); draw(); }, 'stat-season':d => { statSeason = d.value; ranks = 25; draw(true); }, board:d => { const x = document.querySelectorAll('#view .chips')[1]?.scrollLeft; board = d.value; ranks = 25; draw(); const y = document.querySelectorAll('#view .chips')[1]; if (y) y.scrollLeft = x; },
  'more-ranks':() => { ranks += 50; rank(); }, who:d => openWho(Number(d.id)),
  offer:() => { const a = player(deal.mine), b = player(deal.theirs); act({action:'draft_preseason_offer', team_id:a.prev, other_id:b.prev, out_id:a.id, in_id:b.id}, () => { deal = {mine:null, theirs:null, other:null}; }); },
  't-choose':d => choosePack(d.side), 't-clear':() => { offer = NO_OFFER(); draw(); },
  't-take':d => { const id = Number(d.id), list = offer[d.side]; if (list.includes(id)) offer[d.side] = list.filter(x => x !== id); else if (list.length >= D.trades.players) { toast(`At most ${D.trades.players} players from each team.`, true); return; } else list.push(id); draw(); choosePack(d.side); },
  't-pays':d => { offer.pays = Number(d.value); draw(); if (offer.pays) document.querySelector('[data-in=t-cash]')?.focus({preventScroll:true}); },
  't-deal':d => { const p = player(d.id), own = team(p.team)?.mine, side = own ? 'give' : 'get'; if (offer.answer) offer = NO_OFFER();
    if (!own && offer.other !== p.team) { offer.other = p.team; offer.get = []; }
    if (!offer[side].includes(p.id)) offer[side] = [...offer[side], p.id].slice(-D.trades.players); go('trade'); $('build')?.scrollIntoView(); },
  't-send':() => act({action:'trade_offer', team_id:mine().id, other_id:offer.other, give:offer.give, get:offer.get, cash_lakh:lakhs(), note:offer.note, trade_id:offer.answer?.id, version:offer.answer?.version}, () => { offer = NO_OFFER(); }),
  't-counter':d => { const o = theOffer(d); if (!o) return; const v = asMine(o); offer = {other:v.them.id, give:[...v.give], get:[...v.get], cash:v.pay ? String(Math.abs(v.pay) / 100) : '', pays:Math.sign(v.pay), note:'', answer:{id:o.id, version:o.version}}; draw(); $('build')?.scrollIntoView(); },
  't-accept':d => { const o = theOffer(d); if (o) asking('Accept this trade?', terms(asMine(o)), 't-yes', d, 'Accept trade'); },
  't-reject':d => { const o = theOffer(d); if (o) asking('Reject this offer?', `<p>${esc(team(o.a)?.name)} are told, and nothing moves. You can also send a counter-offer.</p>`, 't-no', d, 'Reject offer', 'warn'); },
  't-yes':d => { const o = theOffer(d); if (o) act({action:'trade_answer', trade_id:o.id, version:o.version, answer:'accept'}); },
  't-no':d => { const o = theOffer(d); if (o) act({action:'trade_answer', trade_id:o.id, version:o.version, answer:'reject'}); },
  't-cancel':d => { const o = theOffer(d); if (o) act({action:'trade_answer', trade_id:o.id, version:o.version, answer:'cancel'}); },
  't-approve':d => { const o = theOffer(d); if (o) asking('Approve this trade?', terms(asMine(o)), 't-approved', d, 'Approve trade'); },
  't-approved':d => { const o = theOffer(d); if (o) act({action:'trade_decide', trade_id:o.id, version:o.version, answer:'approve'}); },
  't-veto':d => { if (theOffer(d)) asking('Veto this trade?', '', 't-vetoed', d, 'Veto trade', 'warn', '<label class="field">Reason, shown to both teams<input id="t-reason" maxlength="200"></label>'); },
  't-vetoed':d => { const o = theOffer(d); if (o) act({action:'trade_decide', trade_id:o.id, version:o.version, answer:'veto', note:$('t-reason')?.value || ''}); },
  't-undo':d => asking('Undo this trade?', '<p>Every player and all the money go back.</p>', 't-undone', d, 'Undo trade', 'warn'),
  't-undone':d => { const t = D.trades.log.find(x => x.id === Number(d.id)); if (t) act({action:'trade_decide', trade_id:t.id, version:t.version, answer:'undo'}); },
  't-block':d => act({action:'trade_block', lot_id:Number(d.id), on:!!d.on}),
  answer:d => { const o = D.preseason.offers.find(x => x.token === d.token); if (!o) return;
    if (!d.yes) return act({action:'draft_preseason_trade_answer', token:o.token, accept:false});
    show('Accept this trade?', `<p class="scale" style="margin:8px 0 16px">You give <b>${esc(player(o.inc)?.name)}</b> and get <b>${esc(player(o.out)?.name)}</b>. This cannot be undone.</p><div class="btns"><button class="btn main" data-do="agree" data-token="${esc(o.token)}">Accept trade</button><button class="btn" data-do="close">Back</button></div>`); },
  agree:d => act({action:'draft_preseason_trade_answer', token:d.token, accept:true}),
};
document.addEventListener('click', e => { const n = e.target.closest('[data-do]'); if (!n || n.disabled || (busy && n.dataset.do !== 'reload')) return; tg?.HapticFeedback?.selectionChanged?.(); DO[n.dataset.do]?.(n.dataset); });
document.addEventListener('input', e => { if (e.target.dataset.in === 't-note') { offer.note = e.target.value; return; } if (e.target.dataset.in === 't-cash') { offer.cash = e.target.value; $('t-sum').innerHTML = sums(mine(), team(offer.other)); return; } if (e.target.dataset.in === 'stat-q') { statQ = e.target.value; ranks = 25; rank(); } else if (e.target.dataset.in === 'q') { filters.q = e.target.value; shown = 40; fill(); } else if (e.target.dataset.in === 'filter' && e.target.type === 'number') { filters[e.target.dataset.key] = e.target.value; shown = 40; fill(); } });
document.addEventListener('change', e => { const n = e.target; if (n.dataset.in === 't-other') { offer = {...offer, other:Number(n.value) || null, get:[]}; n.blur(); draw(); } else if (n.dataset.in === 'season') { season = Number(n.value); D = null; tab = 'home'; filters = {...FRESH}; load(true); } else if (n.dataset.in === 'scope') { statSeason = ''; loadStats(n.value); draw(); } else if (n.dataset.in === 'stat-show') { statShow = n.value; ranks = 25; rank(); } else if (n.dataset.in === 'filter' && n.tagName === 'SELECT') { filters[n.dataset.key] = n.value; shown = 40; fill(); } });
document.addEventListener('keydown', e => { if ($('sheet').hidden) return; if (e.key === 'Escape') DO.close();
  if (e.key === 'Tab') { const all = [...$('sheet').querySelectorAll('button:not(:disabled)')], a = all[0], z = all.at(-1); if (e.shiftKey && document.activeElement === a) { e.preventDefault(); z.focus(); } else if (!e.shiftKey && document.activeElement === z) { e.preventDefault(); a.focus(); } } });
document.addEventListener('error', e => { const n = e.target; if (n.tagName !== 'IMG') return; if (n.dataset.fall) { const s = document.createElement('span'); s.textContent = n.dataset.fall.slice(0, 4); n.replaceWith(s); } else if ('gone' in n.dataset) n.remove(); }, true);
document.addEventListener('visibilitychange', () => { if (!document.hidden) load(); });
setInterval(() => { document.querySelectorAll('[data-starts]').forEach(n => n.textContent = startText(toStart())); if (D?.preseason.closes_at) document.querySelectorAll('[data-closes]').forEach(n => n.textContent = closeText(toClose())); const n = document.querySelector('[data-clock]'); if (n && D?.state.deadline) { const s = left(); n.textContent = s ? mmss(s) : 'Time is up'; if (!live()) n.textContent = 'Paused'; } }, 1000);

(async () => {
  try { tg?.ready(); tg?.expand(); tg?.setHeaderColor?.('#020320'); tg?.setBackgroundColor?.('#020320'); tg?.BackButton?.onClick?.(() => DO.close()); } catch (_) { /* Older Telegram apps lack some of these. */ }
  if (!tg?.initData) try { const r = await fetch('/api/franchise/auth/session', {credentials:'same-origin'}); if (r.ok) csrf = (await r.json()).csrf_token || ''; } catch (_) { /* Only the website has browser sign-in. */ }
  load(true);
})();
})();

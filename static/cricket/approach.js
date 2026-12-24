// Crickidex Mini App — over-by-over "Approach" play (/lpbot, /ciplbot).
//
// Loaded after app.js and sharing its globals (matchState, userId, matchId,
// fetchState, applyMatchState, triggerMatchEvent, renderControlsSection).
// Each over: the bowling side picks a bowler and a bowling approach, the
// batting side picks a batting approach, the server bowls the whole over, and
// this file plays it back ball by ball. A wicket mid-over pauses the over so
// the batting captain can pick who walks in.

let approachPending = null;       // { sig, at, label } after a pick is sent
let approachSubmitInFlight = false;
let approachChoice = null;        // { turn, key } — the highlighted approach card
let playbackRunning = false;
let playbackTimer = null;
let playbackFinish = null;
let lastOverShownKey = null;      // lastOver.key already played back
let partialShown = { key: null, count: 0 };   // balls of the current over shown
const APPROACH_BALL_MS = 750;
const APPROACH_PENDING_MS = 25000;

function escHtml(v) {
  return String(v ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
}

function haptic(kind) {
  if (window.MiniappTheme && !window.MiniappTheme.haptics) return;
  try {
    const h = window.Telegram?.WebApp?.HapticFeedback;
    if (!h) return;
    if (kind === 'select') h.selectionChanged();
    else if (kind === 'wicket') h.notificationOccurred('error');
    else if (kind === 'big') h.notificationOccurred('success');
    else h.impactOccurred(kind || 'light');
  } catch (e) { /* haptics are a nicety */ }
}

// The Impact Player picker (app.js) lives in this mount on the pick sheets.
// Swaps are legal before the over is bowled: bowler and both plan picks.
const APPROACH_IMPACT_MOUNT = 'impact-entry-approach';
const IMPACT_TURNS = ['selecting_over_bowler', 'bowling_approach', 'batting_approach'];

function impactMountHtml() {
  return IMPACT_TURNS.includes(matchState.turnState)
    ? `<div class="impact-entry-mount" id="${APPROACH_IMPACT_MOUNT}"></div>` : '';
}

function refreshApproachImpact() {
  if (typeof renderImpactEntry !== 'function') return;
  if (document.getElementById(APPROACH_IMPACT_MOUNT)) renderImpactEntry(APPROACH_IMPACT_MOUNT);
}

function approachData() {
  return (matchState && matchState.approach) || {};
}

function approachTurnSig() {
  const a = approachData();
  return [
    matchState.turnState, matchState.currentInningsIdx, a.currentOver,
    matchState.score?.wickets, a.lastOver?.key,
    (a.overInProgress?.timeline || []).length,
  ].join('|');
}

function isIllegalChip(mark) {
  const m = String(mark).replace(/\+W$/, '');
  return ['WD', 'NB'].includes(m) || (m.startsWith('[') && (m.endsWith('↔️]') || m.endsWith(' 🅽🅱 ]')));
}

function ballChipKind(mark) {
  const m = String(mark);
  if (m === 'W') return 'wkt';
  if (m === '4') return 'four';
  if (m === '6') return 'six';
  if (m === '0') return 'dot';
  if (isIllegalChip(m) || m === 'LB') return 'extra';
  return 'run';
}

function ballChipLabel(mark) {
  const m = String(mark);
  return { WD: 'wd', NB: 'nb', LB: 'lb' }[m] || m;
}

function unitWord(cap = false) {
  const w = approachData().unitWord || 'over';
  return cap ? w.charAt(0).toUpperCase() + w.slice(1) : w;
}

function ballsPerUnitApproach() {
  return typeof ballsPerUnit === 'function' ? ballsPerUnit() : 6;
}

// ── strip of ball chips: "1 4 W _ _ _" ───────────────────────────────
function overStripHtml(timeline, revealed) {
  const marks = (timeline || []).slice(0, revealed ?? (timeline || []).length);
  const legal = marks.filter(m => !isIllegalChip(m)).length;
  const chips = marks.map(m =>
    `<span class="ov-chip ov-${ballChipKind(m)}">${escHtml(ballChipLabel(m))}</span>`);
  for (let i = legal; i < ballsPerUnitApproach(); i++) {
    chips.push('<span class="ov-chip ov-empty"></span>');
  }
  return `<div class="ov-strip">${chips.join('')}</div>`;
}

// ==FIELD_VIEW_START==
// The field from behind the bowler: `spots` are the nine fielders, on a ground
// whose boundary is a circle of radius 1 (engine/field_settings.py).
function fieldSvg(field, option) {
  const at = ([x, y]) => [100 + x * 92, 84 + y * 76];
  const dot = (spot, cls, r) => {
    const [x, y] = at(spot);
    return `<circle class="${cls}" cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${r}"></circle>`;
  };
  const oval = (cls, r) => `<ellipse class="${cls}" cx="100" cy="84" rx="${(92 * r).toFixed(1)}" ry="${(76 * r).toFixed(1)}"></ellipse>`;
  return `<svg class="fs-svg" viewBox="0 0 200 168" role="img" aria-label="${escHtml(option.label)} field">
    ${oval('fs-grass', 1)}${oval('fs-ring', field.ring)}
    <rect class="fs-pitch" x="95.5" y="69" width="9" height="30"></rect>
    ${dot(field.keeper, 'fs-keeper', 3.4)}${dot(field.bowler, 'fs-keeper', 3.4)}
    ${option.spots.map(s => dot(s, 'fs-man', 4.6)).join('')}</svg>`;
}

function fieldViewHtml(field, key) {
  const o = field.options.find(x => x.key === key) || field.options[0];
  return `<div class="fs-view">${fieldSvg(field, o)}
    <div class="fs-text">
      <span class="fs-phase">${escHtml(field.phaseLabel)}</span>
      <b>${escHtml(o.emoji)} ${escHtml(o.label)}</b>
      <span>${escHtml(o.hint)}</span>
      ${o.best ? `<span><i class="fs-good">Good against</i> ${escHtml(o.best)}</span>` : ''}
      ${o.weak ? `<span><i class="fs-bad">Weak against</i> ${escHtml(o.weak)}</span>` : ''}
    </div></div>`;
}
// ==FIELD_VIEW_END==

// Shown on both plan sheets. Only the bowling captain gets the buttons; a tap
// saves the field and leaves the plan still to be picked.
let fieldSaving = false;
function mountField(section, a, side) {
  const box = section.querySelector('.fs-box');
  if (!box) return;
  const field = a.field;
  if (!field) { box.remove(); return; }
  const paint = key => {
    box.innerHTML = `<p class="fs-title">${side === 'bowling' ? '🧤 Your field — the batter can see it' : '🧤 The field they have set'}</p>
      ${fieldViewHtml(field, key)}
      ${side === 'bowling' ? `<div class="fs-options">${field.options.map(o =>
        `<button type="button" class="fs-option${o.key === key ? ' selected' : ''}" data-key="${escHtml(o.key)}"
          aria-pressed="${o.key === key}">${escHtml(o.emoji)} ${escHtml(o.label)}</button>`).join('')}</div>` : ''}`;
    box.querySelectorAll('.fs-option').forEach(b => {
      b.onclick = () => { if (b.dataset.key !== key) save(b.dataset.key, key); };
    });
  };
  const save = async (key, before) => {
    if (fieldSaving || approachSubmitInFlight) return;
    fieldSaving = true;
    haptic('select');
    paint(key);
    try {
      const res = await fetch('/api/match/action', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ userId, matchId, type: 'cipl_field', action: { key } }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.ok === false) throw new Error(data.message || 'The field was not changed.');
      field.current = key;
    } catch (err) {
      paint(before);
      alert(err.message);
    } finally {
      fieldSaving = false;
    }
  };
  paint(field.current);
}

// ══════════════════════════════════════════════════════════════════════
// Controls (bottom sheet)
// ══════════════════════════════════════════════════════════════════════

function renderApproachControls({ promptText, promptSubtitle, waitingBlock }) {
  const section = document.getElementById('approach-controls');
  if (!section) return;
  const a = approachData();
  const sig = approachTurnSig();
  const isBot = !!a.isBotMatch;

  const showWaiting = (header, msg) => {
    section.classList.add('hidden');
    waitingBlock.classList.remove('hidden');
    document.getElementById('waiting-status-text').innerText = msg;
    promptText.innerText = header;
    promptSubtitle.innerText = msg;
  };

  // The over is being revealed — let it finish before the next pick.
  if (playbackRunning || a.overInProgress?.revealing) {
    showWaiting(`🏏 ${unitWord(true).toUpperCase()} IN PROGRESS`, 'Watch the balls come down…');
    return;
  }

  // A pick was just sent: hold a "thinking" state until the match moves on.
  if (approachPending) {
    if (approachPending.sig === sig && Date.now() - approachPending.at < APPROACH_PENDING_MS) {
      showWaiting(approachPending.header, approachPending.label);
      return;
    }
    approachPending = null;
  }

  if (matchState.myRole === 'spectator' || !matchState.isMyTurn) {
    const opp = isBot ? '🤖 Bot' : 'Opponent';
    const bowling = matchState.myRole === 'bowling';
    const waits = {
      selecting_over_bowler: bowling ? ['⏳ SETTING UP', 'Getting the next over ready…']
        : [`${opp.toUpperCase()} IS PICKING A BOWLER`, `${opp} is choosing who bowls the next ${unitWord()}…`],
      bowling_approach: bowling ? ['⏳ SETTING UP', 'Getting the next over ready…']
        : [`${opp.toUpperCase()} IS PLANNING`, `${opp} is choosing its bowling plan…`],
      batting_approach: bowling ? [`${opp.toUpperCase()} IS PLANNING`, `${opp} is choosing how to bat this ${unitWord()}…`]
        : ['⏳ SETTING UP', 'Getting the next over ready…'],
      selecting_wicket_batsman: ['⚠️ NEW BATSMAN INCOMING', 'The next batsman is walking out…'],
      selecting_concussion_substitute: ['🩺 MEDICAL TIMEOUT', `${a.medical?.player || 'A player'} is injured. The affected captain is choosing a reserve.`],
    };
    const [h, m] = waits[matchState.turnState] || ['⏳ PLEASE WAIT', 'The match is moving on…'];
    if (matchState.myRole === 'spectator' && a.playMode === 'chat') {
      showWaiting('💬 PLAYED IN THE CHAT', 'Picks are made with the chat buttons — this board follows along live. A captain can type /playapp in the chat to play here.');
      return;
    }
    showWaiting(matchState.myRole === 'spectator' ? '👁️ SPECTATOR MODE' : h, m);
    return;
  }

  // It's my pick.
  waitingBlock.classList.add('hidden');
  const sheet = document.getElementById('controls-sheet');
  if (sheet && sheet.dataset.approachSig !== sig) {
    sheet.classList.remove('minimized');
    sheet.dataset.approachSig = sig;
  }
  // The app polls several times a second. Rebuilding the list on every poll
  // would swap the buttons out from under a finger mid-tap, so keep the DOM
  // while this pick (and what it offers) is unchanged.
  const renderKey = `${sig}|${matchState.turnState}|${(a.overBowlers || []).length}|${(a.incomingBatsmen || []).length}|${a.hints?.repeat}` + (matchState.turnState === 'selecting_concussion_substitute' ? JSON.stringify(a.medical || {}) : '');
  const impactKey = `${matchState.impactPlayer?.canUse}|${matchState.impactPlayer?.used}`;
  const unchanged = section.dataset.renderKey === `${renderKey}|${impactKey}`
    && !section.classList.contains('hidden') && section.childElementCount > 0;
  section.classList.remove('hidden');
  const pickerOpenHere = typeof impactSelection !== 'undefined'
    && impactSelection.open && impactSelection.mountId === APPROACH_IMPACT_MOUNT;
  if (unchanged || (pickerOpenHere && document.getElementById(APPROACH_IMPACT_MOUNT))) {
    refreshApproachImpact();
    return;
  }
  if (typeof homeImpactPicker === 'function') homeImpactPicker();
  if (pickerOpenHere && typeof closeImpactPlayerPicker === 'function') {
    closeImpactPlayerPicker({ silent: true });
  }
  section.dataset.renderKey = `${renderKey}|${impactKey}`;

  if (matchState.turnState === 'selecting_concussion_substitute') {
    promptText.innerText = '🩺 CONCUSSION SUBSTITUTE';
    promptSubtitle.innerText = `${a.medical?.player || 'A player'} is injured — choose a like-for-like reserve.`;
    renderMedicalReserves(section, a.medical || {});
  } else if (matchState.turnState === 'selecting_over_bowler') {
    promptText.innerText = '🎳 PICK YOUR BOWLER';
    promptSubtitle.innerText = `${unitWord(true)} ${a.currentOver || ''} — who bowls it?`;
    renderApproachBowlers(section, a);
  } else if (matchState.turnState === 'bowling_approach') {
    promptText.innerText = '🎯 BOWLING PLAN';
    const bowlerName = matchState.bowler?.name ? ` for ${matchState.bowler.name}` : '';
    promptSubtitle.innerText = `Choose the plan${bowlerName} — the batter won't see it.`;
    renderApproachCards(section, a, 'bowling');
  } else if (matchState.turnState === 'batting_approach') {
    promptText.innerText = '🏏 BATTING PLAN';
    const bowlerName = matchState.bowler?.name ? `${matchState.bowler.name} to bowl. ` : '';
    promptSubtitle.innerText = `${bowlerName}How do you play this ${unitWord()}?`;
    renderApproachCards(section, a, 'batting');
  } else if (matchState.turnState === 'selecting_wicket_batsman') {
    promptText.innerText = '⚠️ WICKET! WHO WALKS IN?';
    promptSubtitle.innerText = 'Pick your next batsman — the over carries on.';
    renderApproachBatsmen(section, a);
  } else {
    section.classList.add('hidden');
    showWaiting('⏳ PLEASE WAIT', 'The match is moving on…');
  }
}

function renderMedicalReserves(section, medical) {
  section.innerHTML = `<p class="warning-text">${escHtml(medical.injury || 'Medical timeout')} · ${escHtml(medical.team || '')}</p>
    <p>One replacement per team. Playing XI rules apply. Impact Player is unchanged.</p>
    <div class="selection-list mb-3" id="medical-reserve-list"></div>`;
  const box = section.querySelector('#medical-reserve-list');
  const list = medical.incomingOptions || [];
  if (!list.length) {
    box.textContent = medical.message || 'Play is paused while an eligible reserve is restored.';
  }
  list.forEach(p => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'selection-item';
    button.innerHTML = `<span class="selection-item-name">${escHtml(p.name)}</span>
      <span class="selection-item-meta">${escHtml(p.category || '')} · BAT ${escHtml(p.bat_rating ?? '')} / BOWL ${escHtml(p.bowl_rating ?? '')}</span>`;
    button.onclick = () => {
      if (approachSubmitInFlight) return;
      const accept = () => submitApproach('cipl_concussion', { rosterId: p.roster_id ?? p.id },
        '🩺 SUBSTITUTE CONFIRMED', `${p.name} is coming on…`);
      const question = `Confirm ${p.name} as your one concussion substitute? The injured player cannot return.`;
      if (window.Telegram?.WebApp?.showConfirm) window.Telegram.WebApp.showConfirm(question, ok => { if (ok) accept(); });
      else if (window.confirm(question)) accept();
    };
    box.appendChild(button);
  });
}

function renderApproachBowlers(section, a) {
  const list = a.overBowlers || [];
  if (!list.length) {
    section.innerHTML = '<div class="no-options">No bowler available</div>';
    return;
  }
  const partTimeOnly = list.every(p => p.partTime);
  section.innerHTML = `
    ${impactMountHtml()}
    ${approachHintsHtml(a, 'bowling', false)}
    ${partTimeOnly ? '<p class="warning-text">Front-line bowlers are bowled out — only part-timers (🧤) left.</p>' : ''}
    <div class="selection-list mb-3" id="approach-bowler-list"></div>`;
  const box = section.querySelector('#approach-bowler-list');
  list.forEach(p => {
    const div = document.createElement(p.fatigue ? 'button' : 'div');
    if (p.fatigue) div.type = 'button';
    div.className = 'selection-item';
    const left = Number(p.oversLeft ?? 0);
    div.innerHTML = `
      <span class="selection-item-name">${escHtml(p.name)}${p.partTime ? ' 🧤' : ''}</span>
      <span class="selection-item-meta">${escHtml(p.displayRating ?? p.bowling_ovr ?? '')} BOWL •
        ${escHtml(p.bowler_type || 'Bowler')} • ${p.figures ? `${escHtml(p.figures)} • ` : ''}<b>${left}</b> ${unitWord()}${left === 1 ? '' : 's'} left${p.fatigue ? ' • ' + escHtml(p.fatigue) : ''}</span>`;
    div.onclick = () => {
      if (approachSubmitInFlight) return;
      haptic('medium');
      div.classList.add('selected');
      submitApproach('cipl_bowler', { rosterId: p.roster_id ?? p.id },
        '🎳 BOWLER SET', `${p.name} has the ball…`);
    };
    box.appendChild(div);
  });
  refreshApproachImpact();
}

function approachHintsHtml(a, side, withRepeat = true) {
  const h = a.hints || {};
  const chips = [];
  if (h.phase) {
    const phase = { powerplay: '⚡ Powerplay', middle: '🧭 Middle overs', death: '🔥 Death overs' }[h.phase] || h.phase;
    chips.push(`<span class="ap-chip">${escHtml(h.stage || phase)}</span>`);
  }
  if (h.botStyle) chips.push(`<span class="ap-chip">🤖 ${escHtml(h.botStyle)}</span>`);
  if (h.botDifficulty) chips.push(`<span class="ap-chip">${escHtml(h.botDifficulty)}</span>`);
  if (h.chasingChance != null && side === 'batting') {
    chips.push(`<span class="ap-chip">🎯 Chase ${Math.round(h.chasingChance)}%</span>`);
  } else if (h.chasingChance != null) {
    chips.push(`<span class="ap-chip">🛡 Defend ${Math.round(100 - h.chasingChance)}%</span>`);
  }
  let warn = '';
  const repeatFrom = Number(h.repeatFrom || 4);
  if (withRepeat && h.repeatCanBeRead !== false && h.lastPick && Number(h.repeat || 0) >= repeatFrom - 1) {
    const opts = side === 'batting' ? a.battingOptions : a.bowlingOptions;
    const label = (opts || []).find(o => o.key === h.lastPick)?.label || h.lastPick;
    warn = `<p class="ap-warn">👀 ${Number(h.repeat)} ${unitWord()}s of <b>${escHtml(label)}</b> in a row —
      once more and the ${a.isBotMatch ? 'bot' : 'opponent'} reads it. Mix it up!</p>`;
  }
  return `${chips.length ? `<div class="ap-chips">${chips.join('')}</div>` : ''}${warn}`;
}

function renderApproachCards(section, a, side) {
  const opts = (side === 'batting' ? a.battingOptions : a.bowlingOptions) || [];
  const turn = `${side}|${approachTurnSig()}`;
  if (!approachChoice || approachChoice.turn !== turn) approachChoice = { turn, key: null };
  const lastPick = a.hints?.lastPick;
  section.innerHTML = `
    ${impactMountHtml()}
    ${approachHintsHtml(a, side)}
    ${a.odiAdvice ? `<p class="ap-odi-context">${escHtml(a.odiAdvice.pitch)} ·
      ${escHtml(a.odiAdvice.weather)} · BAT ${a.odiAdvice.ratings[0]} /
      BOWL ${a.odiAdvice.ratings[1]} · ${a.odiAdvice.oversLeft} overs left</p>` : ''}
    <div class="fs-box"></div>
    <div class="ap-grid"></div>
    <button class="btn btn-primary btn-block btn-green mt-3 ap-confirm" disabled>
      ${side === 'batting' ? '🏏 Face the ' + unitWord() : '🎳 Bowl the ' + unitWord()}
    </button>`;
  mountField(section, a, side);
  const grid = section.querySelector('.ap-grid');
  const confirm = section.querySelector('.ap-confirm');
  const paint = () => {
    grid.querySelectorAll('.ap-card').forEach(el => {
      el.classList.toggle('selected', el.dataset.key === approachChoice.key);
    });
    confirm.disabled = !approachChoice.key || approachSubmitInFlight;
  };
  opts.forEach(o => {
    const card = document.createElement('button');
    card.type = 'button';
    card.className = 'ap-card';
    card.dataset.key = o.key;
    const risk = Math.max(1, Math.min(5, Number(o.risk || 3)));
    const dots = Array.from({ length: 5 }, (_, i) =>
      `<span class="ap-risk-dot${i < risk ? ' on' : ''}"></span>`).join('');
    const estimate = a.odiAdvice?.options?.[o.key];
    const recommendation = a.odiAdvice?.recommended === o.key
      ? ' <span class="ap-last">Suggested</span>' : '';
    card.innerHTML = `
      <span class="ap-emoji">${escHtml(o.emoji)}</span>
      <span class="ap-label">${escHtml(o.label)}${o.key === lastPick ? ' <span class="ap-last">last</span>' : ''}${recommendation}</span>
      <span class="ap-desc">${escHtml(o.desc)}</span>
      ${estimate
        ? `<span class="ap-desc">${estimate.runs} runs/over · ${estimate.wicketRisk}% wicket chance ·
          ${estimate.boundary}% boundaries</span>`
        : `<span class="ap-risk" title="Risk">${dots}</span>`}`;
    card.onclick = () => {
      if (approachSubmitInFlight) return;
      approachChoice.key = o.key;
      haptic('select');
      paint();
    };
    grid.appendChild(card);
  });
  confirm.onclick = () => {
    const o = opts.find(x => x.key === approachChoice.key);
    if (!o || approachSubmitInFlight || fieldSaving) return;
    haptic('medium');
    if (side === 'batting') {
      submitApproach('cipl_bat_approach', { key: o.key },
        `🏏 ${o.label.toUpperCase()}`, `Bowling the ${unitWord()}…`);
    } else {
      submitApproach('cipl_bowl_approach', { key: o.key },
        `🎯 ${o.label.toUpperCase()}`,
        a.isBotMatch ? '🤖 Bot is choosing how to bat…' : 'Waiting for the batting plan…');
    }
  };
  paint();
  refreshApproachImpact();
}

function renderApproachBatsmen(section, a) {
  const list = a.incomingBatsmen || [];
  const out = a.outBatsman;
  const partial = a.overInProgress?.timeline || [];
  section.innerHTML = `
    ${out ? `<div class="ap-out">🔴 <b>${escHtml(out.name)}</b> ${escHtml(out.runs)}(${escHtml(out.balls)}) — ${escHtml(out.dismissal)}</div>` : ''}
    <div class="ap-partial"><span class="ap-partial-label">This ${unitWord()}</span>${overStripHtml(partial)}</div>
    <div class="selection-list mb-3" id="approach-batsman-list"></div>
    <div class="controls-hint">No pick in time and the next batsman in your order walks in.</div>`;
  const box = section.querySelector('#approach-batsman-list');
  if (!list.length) {
    box.innerHTML = '<div class="no-options">No batsmen remaining</div>';
    return;
  }
  list.forEach((p, i) => {
    const div = document.createElement('div');
    div.className = 'selection-item';
    div.innerHTML = `
      <span class="selection-item-name">${escHtml(p.name)}${i === 0 ? ' <span class="ap-last">next</span>' : ''}</span>
      <span class="selection-item-meta">${p.retired ? `Resume ${escHtml(p.runs)} (${escHtml(p.balls)}) • ` : ''}${escHtml(p.displayRating ?? p.batting_ovr ?? '')} BAT • ${escHtml(p.role || 'Batsman')}</span>`;
    div.onclick = () => {
      if (approachSubmitInFlight) return;
      haptic('medium');
      div.classList.add('selected');
      submitApproach('cipl_new_batsman', { rosterId: p.roster_id ?? p.id },
        '🏏 NEW BATSMAN', `${p.name} walks out to the middle…`);
    };
    box.appendChild(div);
  });
}

async function submitApproach(type, action, header, label) {
  if (approachSubmitInFlight) return;
  approachSubmitInFlight = true;
  approachPending = { sig: approachTurnSig(), at: Date.now(), header, label };
  renderControlsSection();
  try {
    const res = eventMatchId ? await eventPick(type, action) : await fetch('/api/match/action', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ userId, matchId, type, action }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data.ok === false) {
      throw new Error(data.message || data.error || 'That pick did not go through.');
    }
    if (eventMatchId || data.matchState) applyMatchState(eventMatchId ? data : data.matchState, { force: true });
  } catch (err) {
    approachPending = null;
    alert(err.message);
  } finally {
    approachSubmitInFlight = false;
    renderControlsSection();
    fetchState();
  }
}

// ══════════════════════════════════════════════════════════════════════
// Over playback
// ══════════════════════════════════════════════════════════════════════

function currentOverKey() {
  const a = approachData();
  return `${(matchState.currentInningsIdx ?? 0) + 1}-${a.currentOver}`;
}

function handleApproachPlayback() {
  const a = approachData();
  const lo = a.lastOver;
  const partial = a.overInProgress;

  // First state after opening the app: show where things stand, no replay.
  if (lastOverShownKey === null) {
    lastOverShownKey = lo ? lo.key : '';
    if (partial) partialShown = { key: currentOverKey(), count: (partial.timeline || []).length };
    if (lo) renderOverSummary(lo);
    return;
  }
  if (playbackRunning) return;

  // Balls bowled so far in a paused over (a wicket, waiting on the new batsman).
  if (partial) {
    const key = currentOverKey();
    const total = (partial.timeline || []).length;
    const from = partialShown.key === key ? partialShown.count : 0;
    if (total > from) {
      partialShown = { key, count: total };
      playOver({
        timeline: partial.timeline, balls: partial.balls || [], from,
        title: `${unitWord(true)} ${a.currentOver}`, done: () => renderPartialCard(partial),
      });
    }
    return;
  }

  if (lo && lo.key !== lastOverShownKey) {
    lastOverShownKey = lo.key;
    const from = partialShown.key === lo.key ? partialShown.count : 0;
    partialShown = { key: null, count: 0 };
    playOver({
      timeline: lo.timeline, balls: lo.balls || [], from,
      title: `${unitWord(true)} ${lo.overNo}`, done: () => renderOverSummary(lo),
    });
  }
}

function playOver({ timeline, balls, from, title, done }) {
  const box = document.getElementById('over-playback');
  if (!box) { done && done(); return; }
  timeline = timeline || [];
  let shown = Math.max(0, Math.min(from || 0, timeline.length));
  playbackRunning = true;
  box.classList.remove('hidden');

  const paint = (latestText) => {
    box.innerHTML = `
      <div class="op-head">
        <span class="op-title">${escHtml(title)}</span>
        <button type="button" class="op-skip">Skip ▸▸</button>
      </div>
      ${overStripHtml(timeline, shown)}
      <div class="op-comm">${escHtml(latestText || 'Bowler running in…')}</div>`;
    box.querySelector('.op-skip').onclick = () => finish();
  };

  const finish = () => {
    clearTimeout(playbackTimer);
    playbackTimer = null;
    playbackFinish = null;
    shown = timeline.length;
    playbackRunning = false;
    done && done();
    renderControlsSection();
  };
  playbackFinish = finish;

  const step = () => {
    if (shown >= timeline.length) {
      playbackTimer = setTimeout(finish, APPROACH_BALL_MS);
      return;
    }
    const ball = balls[shown] || { runs: Number(timeline[shown]) || 0,
      isWicket: String(timeline[shown]) === 'W', text: '' };
    shown += 1;
    paint(ball.text);
    if (ball.isWicket) haptic('wicket');
    else if (Number(ball.runs) >= 4) haptic('big');
    try {
      triggerMatchEvent({ type: 'ball', runs: ball.runs, isWicket: ball.isWicket,
        eventKey: ball.eventKey, text: ball.text });
    } catch (e) { /* the event box is cosmetic */ }
    playbackTimer = setTimeout(step, APPROACH_BALL_MS);
  };
  paint();
  renderControlsSection();
  playbackTimer = setTimeout(step, 350);
}

function renderPartialCard(partial) {
  const box = document.getElementById('over-playback');
  if (!box) return;
  const a = approachData();
  box.classList.remove('hidden');
  box.innerHTML = `
    <div class="op-head"><span class="op-title">${unitWord(true)} ${escHtml(a.currentOver)} — paused</span></div>
    ${overStripHtml(partial.timeline)}
    <div class="op-comm">🔴 Wicket! ${matchState.isMyTurn ? 'Pick your next batsman below.' : 'A new batsman is on the way.'}</div>`;
}

function renderOverSummary(lo) {
  const box = document.getElementById('over-playback');
  if (!box || !lo) return;
  box.classList.remove('hidden');
  const comparison = lo.comparison;
  box.innerHTML = `
    <div class="op-head">
      <span class="op-title">End of ${unitWord()} ${escHtml(lo.overNo)}</span>
      <span class="op-score">${escHtml(lo.runs)} run${lo.runs === 1 ? '' : 's'}${lo.wickets ? ` · ${escHtml(lo.wickets)} wkt${lo.wickets === 1 ? '' : 's'}` : ''}</span>
    </div>
    ${overStripHtml(lo.timeline)}
    ${lo.score ? `<div class="op-fig">${escHtml(lo.batting)} ${escHtml(lo.score)} (${escHtml(lo.overs)}) · CRR ${escHtml(Number(lo.currentRunRate).toFixed(2))}${lo.projected == null ? '' : ` · Projected ${lo.projectionApproximate ? '~' : ''}${escHtml(lo.projected)}`}</div>` : ''}
    ${(lo.batters || []).map(row => `<div class="op-fig">${escHtml(row.name)} · ${escHtml(row.runs)} (${escHtml(row.balls)}b)</div>`).join('')}
    ${lo.chase?.runs_required > 0 ? `<div class="op-fig">Need ${escHtml(lo.chase.runs_required)} off ${escHtml(lo.chase.balls_remaining)} · RRR ${escHtml(Number(lo.chase.rrr).toFixed(2))}</div>` : ''}
    ${comparison ? `<div class="op-fig">At ${escHtml(comparison.stage)} ${unitWord()}s · ${escHtml(comparison.inn1.runs)}/${escHtml(comparison.inn1.wkts)} vs ${escHtml(comparison.inn2.runs)}/${escHtml(comparison.inn2.wkts)}</div>` : ''}
    ${lo.bowler ? `<div class="op-fig">🎳 ${escHtml(lo.bowler)}${lo.bowlerFigures ? ` · ${escHtml(lo.bowlerFigures)}` : ''}</div>` : ''}`;
}

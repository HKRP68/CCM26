// The page of a Test (/mtest, /test, /ctest): two innings a side, days and a
// draw, none of which the limited-overs arena in app.js has room for. app.js
// polls and hands the state over; nothing here can play the match.
// services/mtest_arena.py builds the data.
(function () {
  const TABS = [['live', 'Live'], ['card', 'Scorecard'], ['story', 'Commentary'], ['info', 'Info']];
  let match = null;
  let tab = 'live';
  let chosen = null;        // the innings picked by hand; otherwise the newest one
  let drawn = '';

  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const side = idx => (idx === 0 ? 'tm-a' : idx === 1 ? 'tm-b' : 'tm-draw');
  const card = (title, body, extra = '') => (body
    ? `<section class="tm-card ${extra}">${title ? `<h2>${esc(title)}</h2>` : ''}${body}</section>` : '');
  const cells = (tag, values) => values.map(v => `<${tag}>${esc(v)}</${tag}>`).join('');
  const table = (head, rows) => `<table class="tm-table"><thead><tr>${
    head.map((h, i) => `<th scope="col"${i ? '' : ' class="tm-name"'}>${esc(h)}</th>`).join('')
  }</tr></thead><tbody>${rows.join('')}</tbody></table>`;
  const number = (value, digits) => (value == null ? '–' : Number(value).toFixed(digits));

  // ── The board every tab keeps in view ─────────────────────────────

  function board() {
    const { teams, now, result } = match;
    const when = now
      ? [`Day ${now.day} of ${now.days}`, now.title || now.session].filter(Boolean).join(' · ')
      : 'Result';
    const rows = teams.map((team, idx) => `
      <div class="tm-team ${side(idx)}${team.batting ? ' is-batting' : ''}${result?.winner === idx ? ' is-winner' : ''}">
        <span class="tm-team-name">${esc(team.name)}</span>
        <span class="tm-score">${team.scores.length
          ? team.scores.map((s, i) => `<span${team.batting && i === team.scores.length - 1 ? ' class="tm-now"' : ''}>${esc(s)}</span>`).join('<i>&amp;</i>')
          : '<small>yet to bat</small>'}</span>
      </div>`).join('');
    const batting = match.innings.find(i => i.live);
    const text = result ? result.text : now.situation;
    const more = result ? [result.note] : [batting ? `${batting.overs} overs` : '', ...now.more];
    return `
      <div class="tm-when"><span${now ? ' class="tm-on"' : ''}>${esc(when)}</span><span>${esc(now ? `Over ${now.over} of ${now.of}` : match.venue || '')}</span></div>
      ${rows}
      <p class="tm-situation">${esc(text)}</p>
      ${more.filter(Boolean).length ? `<p class="tm-more">${esc(more.filter(Boolean).join(' · '))}</p>` : ''}
      ${now ? odds(now.odds) : ''}`;
  }

  function odds(shares) {
    if (!shares) return '';
    const names = [match.teams[0].code, 'Draw', match.teams[1].code];
    const look = [side(0), 'tm-draw', side(1)];
    return `
      <div class="tm-odds" role="img" aria-label="${esc(names.map((n, i) => `${n} ${shares[i]} per cent`).join(', '))}">
        <div class="tm-odds-labels">${names.map((n, i) => `<span class="${look[i]}">${esc(n)} <b>${shares[i]}%</b></span>`).join('')}</div>
        <div class="tm-odds-bar">${shares.map((s, i) => `<span class="${look[i]}" style="flex-grow:${Number(s) || 0}"></span>`).join('')}</div>
      </div>`;
  }

  // ── Live ──────────────────────────────────────────────────────────

  function live() {
    const { now, result } = match;
    if (result) {
      const best = result.potm;
      return card('Player of the Match', best && `
        <p class="tm-potm"><b>${esc(best.name)}</b><span>${esc(best.stats)}</span></p>
        <p class="tm-more">${esc(match.teams[best.side]?.name)}</p>`) + days() + innings_list();
    }
    const crease = now.crease;
    const waiting = now.waiting ? `<p class="tm-waiting">⏳ ${esc(now.waiting)}</p>` : '';
    if (!crease) return waiting + innings_list() + days() + facts();
    return waiting
      + card('At the crease', table(['Batting', 'R', 'B', '4s', '6s'], crease.batters.map(b => `
          <tr><th scope="row" class="tm-name">${esc(b.name)}${b.strike ? ' <span title="On strike" aria-label="on strike">🏏</span>' : ''}
            ${meter('Confidence', b)}</th>
            <td class="tm-big">${b.runs}</td>${cells('td', [b.balls, b.fours, b.sixes])}</tr>`))
        + `<p class="tm-more">Stand of ${crease.stand[0]} from ${crease.stand[1]} balls</p>`
        + (crease.bowlers.length ? table(['Bowling', 'O', 'M', 'R', 'W'], crease.bowlers.map(b => `
          <tr><th scope="row" class="tm-name">${esc(b.name)}${meter('Stamina', b)}</th>
            ${cells('td', [b.overs, b.maidens, b.runs])}<td class="tm-big">${b.wickets}</td></tr>`)) : ''))
      + card('Recent overs', crease.overs.length && `<ol class="tm-overs">${[...crease.overs].reverse().map(o => `
          <li${o.wickets ? ' class="is-wicket"' : ''}><small>${o.n}</small><b>${o.runs}</b><span>${'W'.repeat(o.wickets)}</span></li>`).join('')}</ol>`)
      + facts() + days();
  }

  const meter = (name, who) => `<span class="tm-meter"><span class="tm-track" aria-hidden="true"><i style="width:${
    Math.max(0, Math.min(100, Number(who.meter) || 0))}%"></i></span><small>${esc(name)}: ${esc(who.mood.toLowerCase())}</small></span>`;

  const facts = () => card('Conditions', `<dl class="tm-facts">${match.now.facts.map(([k, v]) =>
    `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl>`);

  const innings_list = () => card('Innings', match.innings.length && `<dl class="tm-facts">${match.innings.map(i =>
    `<div><dt><span class="tm-dot ${side(i.bat)}"></span>${esc(match.teams[i.bat].code)} · ${esc(i.label)}</dt>
      <dd>${esc(i.score)} <small>(${esc(i.overs)})</small></dd></div>`).join('')}</dl>`);

  function days() {
    return card('Day by day', match.days.length && match.days.map(d => `
      <div class="tm-day"><p><b>Day ${d.day}</b><span>${esc(d.score)}</span></p>
        ${d.note ? `<p class="tm-more">${esc(d.note)}</p>` : ''}
        ${d.sessions.map(s => `<p class="tm-session"><span>${esc(s.name)}</span><span>${esc(s.played)}</span>
          <span class="${side(s.winner)}">${esc(s.verdict)}</span></p>`).join('')}
      </div>`).join(''));
  }

  // ── Scorecard ─────────────────────────────────────────────────────

  function scorecard() {
    const { innings, teams } = match;
    if (!innings.length) return card('', '<p class="tm-more">No innings has started yet.</p>');
    const inn = innings.find(i => i.n === chosen) || innings[innings.length - 1];
    const picks = `<div class="tm-picks" role="group" aria-label="Innings">${innings.map(i => `
      <button type="button" data-innings="${i.n}" aria-pressed="${i === inn}">
        <span><span class="tm-dot ${side(i.bat)}"></span>${esc(teams[i.bat].code)} ${esc(i.label.replace(' innings', ''))}</span><b>${esc(i.score)}</b></button>`).join('')}</div>`;
    const batted = inn.batting.filter(b => b.status !== 'dnb');
    const waiting = inn.batting.filter(b => b.status === 'dnb').map(b => b.name);
    const head = `<p class="tm-total ${side(inn.bat)}"><span>${esc(teams[inn.bat].name)}<small>${esc(inn.label)} · ${esc(inn.how)}</small></span>
      <b>${esc(inn.score)}<small>${esc(inn.overs)} overs${inn.rate == null ? '' : ` · ${number(inn.rate, 2)} an over`}</small></b></p>`;
    if (!batted.length && !inn.bowling.length) {
      return picks + card('', `${head}<p class="tm-more">${inn.live ? 'Nobody has faced a ball yet.' : 'The full card of this innings was not kept.'}</p>`);
    }
    return picks
      + card('', head + table(['Batting', 'R', 'B', '4s', '6s', 'SR'], batted.map(b => `
          <tr${b.here ? ' class="is-here"' : ''}><th scope="row" class="tm-name">${esc(b.name)}${b.strike ? ' 🏏' : ''}
            <small>${esc(b.dismissal)}</small></th><td class="tm-big">${b.runs}${b.status === 'not_out' ? '*' : ''}</td>
            ${cells('td', [b.balls, b.fours, b.sixes, number(b.strike_rate, 0)])}</tr>`))
        + `<p class="tm-line"><span>Extras</span><b>${esc(inn.extras ?? '–')}</b></p>`
        + (waiting.length ? `<p class="tm-more">${inn.live ? 'Still to bat' : 'Did not bat'}: ${esc(waiting.join(', '))}</p>` : ''))
      + card('Bowling', inn.bowling.length && table(['Bowler', 'O', 'M', 'R', 'W', 'Econ'], inn.bowling.map(b => `
          <tr><th scope="row" class="tm-name">${esc(b.name)}</th>${cells('td', [b.overs, b.maidens, b.runs_conceded])}
            <td class="tm-big">${b.wickets}</td><td>${number(b.economy, 2)}</td></tr>`)))
      + card('Fall of wickets', inn.fow.length && `<ol class="tm-fow">${inn.fow.map(w =>
          `<li><b>${w.wicket}-${w.runs}</b> ${w.name ? esc(w.name) : ''} <small>(${esc(w.over)})</small></li>`).join('')}</ol>`)
      + card('Partnerships', inn.stands.length && `<ol class="tm-stands">${stands(inn)}</ol>`);
  }

  function stands(inn) {
    const most = Math.max(1, ...inn.stands.map(s => s.runs));
    return inn.stands.map(s => `<li><span>${esc(s.names.filter(Boolean).join(' & '))}</span>
      <b>${s.runs}${s.unbroken ? '*' : ''} <small>(${s.balls})</small></b>
      <span class="tm-track ${side(inn.bat)}" aria-hidden="true"><i style="width:${Math.round(100 * Math.max(0, s.runs) / most)}%"></i></span></li>`).join('');
  }

  // ── Commentary ────────────────────────────────────────────────────

  const ICONS = { wicket: '🔴', batter: '🟢', bowler: '🔵', chat: '🗣️' };

  function item(i) {
    if (i.kind === 'ball') {
      return `<li class="tm-ball"><span class="tm-at">${esc(i.at)}</span><span class="tm-badge is-${esc(i.look)}">${esc(i.badge)}</span><p>${esc(i.text)}</p></li>`;
    }
    if (i.kind === 'over') {
      return `<li class="tm-over"><b>End of over ${esc(i.at)}</b><span>${esc(i.text)}</span><b>${esc(i.score)}</b></li>`;
    }
    if (i.kind === 'spell') {
      return `<li class="tm-spell"><p class="tm-more"><span>${esc(i.at)}</span><b>${esc(i.score)}</b></p>
        <h3>${esc(i.text)}</h3>
        ${i.note || i.plans ? `<p class="tm-more">${esc([i.note, i.plans].filter(Boolean).join(' · '))}</p>` : ''}
        ${i.events.map(e => `<p class="tm-event"><span class="tm-at">${esc(e.at)}</span><span>${esc(e.icon)} ${esc(e.text)}</span></p>`).join('')}</li>`;
    }
    return `<li class="tm-note is-${esc(i.kind)}"><span aria-hidden="true">${ICONS[i.kind] || '•'}</span><p>${esc(i.text)}${
      i.score ? ` <small>${esc(i.score)}${i.at ? `, ${esc(i.at)} ov` : ''}</small>` : ''}</p></li>`;
  }

  function commentary() {
    const groups = match.feed.map(g => card(g.title, g.items.length
      ? `<ol class="tm-feed">${g.items.map(item).join('')}</ol>`
      : '<p class="tm-more">Waiting for the first ball.</p>'));
    return groups.join('') || card('', '<p class="tm-more">No commentary was kept for this match.</p>');
  }

  // ── Info ──────────────────────────────────────────────────────────

  function info() {
    const about = [['Match', `#${match.id}`], ['Format', match.describe || match.label],
      ['Competition', match.league], ['Venue', match.venue]].filter(([, v]) => v);
    return card('Match', `<dl class="tm-facts">${about.map(([k, v]) =>
      `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl>`)
      + match.teams.map((t, idx) => card(t.name, `
        ${t.captain ? `<p class="tm-more">Captain @${esc(t.captain)}</p>` : ''}
        ${t.xi.length ? `<ol class="tm-xi">${t.xi.map(p => `<li><span>${esc(p.name)}<small>${
          esc([p.role, /^(Bowler|All)/i.test(p.role) ? p.bowls : ''].filter(Boolean).join(' · '))}</small></span><b>${esc(p.rating ?? '')}</b></li>`).join('')}</ol>`
          : '<p class="tm-more">No line-up was kept.</p>'}`, side(idx))).join('');
  }

  // ── Drawing ───────────────────────────────────────────────────────

  const PANELS = { live, card: scorecard, story: commentary, info };

  function build() {
    const root = document.getElementById('test-screen');
    if (root.childElementCount) return root;
    root.innerHTML = `<div class="tm-board" id="tm-board"></div>
      <div class="tabs-container">${TABS.map(([key, label]) =>
        `<button type="button" class="tab-btn" id="tm-tab-${key}" data-tab="${key}">${label}</button>`).join('')}</div>
      <div id="tm-panel"></div>`;
    root.addEventListener('click', event => {
      const button = event.target.closest('button');
      if (!button) return;
      if (button.dataset.tab) tab = button.dataset.tab;
      else if (button.dataset.innings) chosen = Number(button.dataset.innings);
      draw();
    });
    return root;
  }

  function draw() {
    document.getElementById('tm-board').innerHTML = board();
    TABS.forEach(([key]) => {
      const button = document.getElementById(`tm-tab-${key}`);
      button.classList.toggle('active', key === tab);
      button.setAttribute('aria-pressed', String(key === tab));
    });
    document.getElementById('tm-tab-live').textContent = match.result ? 'Result' : 'Live';
    const panel = document.getElementById('tm-panel');
    // Replacing the panel drops the focus, so give it back to the same innings.
    const focused = panel.contains(document.activeElement) && document.activeElement.dataset.innings;
    panel.innerHTML = PANELS[tab]();
    if (focused) panel.querySelector(`[data-innings="${focused}"]`)?.focus({ preventScroll: true });
  }

  window.TestMatch = {
    render(state) {
      showScreen('test-screen');            // back from "unable to connect", too
      const next = JSON.stringify(state.testMatch);
      if (next === drawn) return;           // most polls bring nothing new
      drawn = next;
      match = { id: state.id, ...state.testMatch };
      document.body.classList.add('is-test-match');
      document.getElementById('header-host-name').textContent = match.teams[0].name.toUpperCase();
      document.getElementById('header-guest-name').textContent = match.teams[1].name.toUpperCase();
      document.getElementById('header-match-uuid').textContent = `${match.final ? 'GRAND FINAL' : match.label.toUpperCase()} · #${match.id}`;
      build();
      draw();
    },
  };
}());

/* Qualification Race uses the same server-side read model as /ctqual.
   Existing tournament polling refreshes only the official section, not forms. */
(() => {
  const endpoint = '/api/webapp/tournament/qualification-race';
  const h = value => String(value ?? '').replace(/[&<>"']/g, c =>
    ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const nrr = value => value == null ? 'Unknown' : (value >= 0 ? '+' : '') + Number(value).toFixed(3);
  const number = input => input.value === '' ? null : Number(input.value);
  const find = (root, id) => root.querySelector('[data-race="' + id + '"]');
  const short = (s, id) => s.data?.table.find(r => r.id === id)?.short_name || 'TBD';
  const fixture = (s, id) => s.data?.fixture_rows.find(f => f.id === id);
  const label = (s, f) => f ? short(s, f.team1) + ' v ' + short(s, f.team2) : 'Fixture';
  const outcome = (s, f, o) => o === 'team1' ? short(s, f.team1) + ' win' :
    o === 'team2' ? short(s, f.team2) + ' win' : o === 'tie' ? 'Tie' : 'No result';
  const opts = values => values.map(([value, name]) =>
    '<option value="' + h(value) + '">' + h(name) + '</option>').join('');
  const cutoffText = c => 'Top ' + c.cutoff + ' · ' + c.label;
  const isCurrent = s => s.root.isConnected && s.root._qualificationState === s;

  function mount(root, tid, archive) {
    if (!root || !tid) return;
    if (root._qualificationState?.tid === tid && root._qualificationState.archive === archive) {
      refresh(root._qualificationState);
      return;
    }
    const s = { root, tid, archive, model:'neutral', selected: null, data: null, seq: 0, last: 0,
      scenarios: [], scenarioResult: null, targetResult: null, scenarioSeq: 0, busy: false };
    root._qualificationState = s;
    root.dataset.tournament = String(tid);
    root.dataset.archive = String(archive);
    root.innerHTML = '<div class="tn-sec">🏁 Qualification Race <button type="button" data-action="refresh">Refresh ↻</button></div>' +
      '<div data-race="official"><div class="empty">Loading official race…</div></div>' +
      '<div data-race="live"></div><div data-race="whatif"></div>';
    root.addEventListener('click', event => onClick(s, event));
    root.addEventListener('change', event => onChange(s, event));
    refresh(s, true);
  }

  async function refresh(s, force = false) {
    if (!isCurrent(s) || (!force && (s.busy || Date.now() - s.last < 4000))) return;
    s.last = Date.now();
    const seq = ++s.seq;
    const selected = s.selected;
    s.busy = true;
    try {
      const body = {tournament_id:s.tid, archive:s.archive, team_id:selected, forecast_model:s.model};
      const {ok, data} = await api(endpoint, body);
      if (!isCurrent(s) || seq !== s.seq) return;
      if (!ok) {
        if (selected !== null && /Team not in this stage/.test(data.message || '')) {
          s.selected = null; s.busy = false; refresh(s, true); return;
        }
        throw new Error(data.message || 'Could not load the race.');
      }
      const previous = s.data;
      s.data = data;
      if (!data.available) {
        find(s.root, 'official').innerHTML = '<div class="empty">' + h(data.reason) + '</div>';
        find(s.root, 'live').innerHTML = '';
        find(s.root, 'whatif').innerHTML = '';
        return;
      }
      let changed = !previous?.available || previous.stage_id !== data.stage_id || previous.revision !== data.revision;
      if (changed) {
        const oldCount = s.scenarios.length;
        s.scenarios = previous?.stage_id === data.stage_id ? s.scenarios.filter(x => fixture(s, x.fixture_id)) : [];
        s.scenarioResult = s.targetResult = null;
        s.scenarioSeq++;
        s.notice = previous?.available ? (oldCount !== s.scenarios.length ?
          'Official results replaced one or more hypothetical fixtures. Those entries were removed.' :
          'Official table changed. Recalculate your What If scenario.') : '';
      }
      if (changed || previous?.forecast?.model !== data.forecast?.model || previous?.forecast?.available !== data.forecast?.available || (previous?.detail?.team?.id ?? null) !== selected) renderOfficial(s);
      else {
        const status = find(s.root, 'freshness');
        if (status) status.textContent = 'Updated ' + new Date(data.updated).toLocaleTimeString();
      }
      renderLive(s);
      if (changed || !find(s.root, 'whatif').innerHTML) renderWhatIf(s);
      else renderTargetForm(s, false);
    } catch (error) {
      if (!isCurrent(s) || seq !== s.seq) return;
      if (!s.data?.available) find(s.root, 'official').innerHTML = '<div class="empty">' + h(error.message) + '</div>';
      else {
        const status = find(s.root, 'freshness');
        if (status) status.textContent = 'Refresh failed · showing last official snapshot';
      }
    } finally { if (seq === s.seq) s.busy = false; }
  }

  const chanceText = c => {
    if (c?.chance == null) return '—';
    if (!['Qualified','Eliminated'].includes(c.proof)) {
      if (c.chance >= 99.95) return '>99.9%';
      if (c.chance <= .05) return '<0.1%';
    }
    return Number(c.chance).toFixed(1) + '%';
  };
  const rangeText = c => c?.lower == null ? 'Low sample (' + (c?.samples ?? 0) + ')' :
    Number(c.lower).toFixed(1) + '–' + Number(c.upper).toFixed(1) + '%';
  const trendText = c => c?.trend == null ? '—' : (c.trend >= 0 ? '+' : '') + c.trend.toFixed(1) + 'pp';
  const forecastRow = (s,id) => s.data.forecast?.teams?.find(r => r.id === id)?.cutoffs?.[0];
  function forecastDetail(s,d) {
    const f=s.data.forecast;
    if (!f?.available || !f.detail || !d) return '';
    const team=f.teams.find(x=>x.id===d.team.id);
    if (!team) return '';
    return f.detail.map((c,i)=>{
      const entry=team.cutoffs[i];
      const impacts=c.impacts.filter(x=>x.support && !x.own).slice(0,8);
      const own=c.impacts.filter(x=>x.own);
      const impactHtml=x=>{
        const match=fixture(s,x.fixture_id);
        return '<div class="race-fixture"><strong>'+h(label(s,match))+'</strong>' +
          (x.support ? '<div>Helpful: '+h(outcome(s,match,x.support))+' · '+h(x.swing)+'pp swing</div>' : '') +
          '<div>'+x.cases.map(v=>h(outcome(s,match,v.outcome))+': '+h(chanceText(v))+' ('+h(rangeText(v))+')').join(' · ')+'</div></div>';
      };
      return '<div class="race-cutoff"><strong>'+h(c.label)+' · '+h(chanceText(entry))+' · '+h(entry.status)+'</strong>'+
        '<div>Tiebreak range '+h(rangeText(entry))+' · Change '+h(trendText(entry))+'</div>'+
        (['Qualified','Eliminated'].includes(entry.proof)?'<div>Mathematically '+h(entry.proof.toLowerCase())+'</div>':
        c.target?'<div>Target '+h(c.target.wins)+' more wins: 80%+ sampled finishes clear cutoff even on adverse ties.</div>':
        '<div>No sampled win count reaches the 80% conservative target.</div>')+
        '<details open><summary>What if we win?</summary><div class="race-scroll"><table class="tn-table"><thead><tr><th>Wins</th><th>Sampled pts</th><th>Chance</th><th>Tiebreak range</th></tr></thead><tbody>'+
        c.wins.map(w=>'<tr><td>'+h(w.wins)+'</td><td>'+h(w.points_min==null?'—':w.points_min===w.points_max?w.points_min:w.points_min+'–'+w.points_max)+'</td><td>'+h(chanceText(w))+'</td><td>'+h(rangeText(w))+'</td></tr>').join('')+
        '</tbody></table></div></details>'+
        (impacts.length?'<details><summary>Who to support</summary>'+impacts.map(impactHtml).join('')+'</details>':'')+
        (own.length?'<details><summary>Remaining fixture impacts</summary>'+own.map(impactHtml).join('')+'</details>':'')+'</div>';
    }).join('');
  }

  function detailHtml(s, d) {
    if (!d) return '<div class="tn-foot">Calculating verified paths…</div>';
    const paths = c => (c.paths || []).filter(p => p.length).map(p =>
      p.map(x => {
        const f = fixture(s, x.fixture_id);
        return f ? h(label(s, f) + ': ' + outcome(s, f, x.outcome)) : 'Fixture unavailable';
      }).join(' <strong>AND</strong> ')).join('<div class="tn-foot"><strong>OR</strong></div>');
    const statuses = d.cutoffs.map(c =>
      '<div class="race-cutoff"><strong>' + h(cutoffText(c)) + '</strong> · ' + h(c.status) +
      (c.best != null ? '<div>Possible final rank bounds: ' + c.best + '–' + c.worst + '</div>' : '') +
      (c.wins > 0 ? '<div><strong>' + c.wins + ' more win' + (c.wins === 1 ? '' : 's') +
        ' guarantee this cutoff.</strong></div>' : '') +
      (paths(c) ? '<div class="tn-foot">Verified sufficient paths (not exhaustive):</div><div>' + paths(c) + '</div>' : '') +
      (c.method ? '<div class="tn-foot">' + h(c.method) + '</div>' : '') + '</div>').join('');
    const rivals = d.rivals.filter(x => !d.fixtures.some(f => f.id === x.fixture_id));
    const own = d.rivals.filter(x => d.fixtures.some(f => f.id === x.fixture_id));
    const cases = r => {
      const f = fixture(s, r.fixture_id);
      if (!f) return '';
      return '<div class="race-fixture"><strong>' + h(label(s, f)) + '</strong> · ' + h(r.cutoff) +
        '<div>' + r.cases.map(c => h(outcome(s, f, c.outcome)) + ': ' + c.best + '–' + c.worst +
          ' (' + h(c.status) + ')').join(' · ') + '</div>' +
        (r.helpful.length < r.cases.length ? '<div class="tn-foot">Better bounds if ' +
          r.helpful.map(o => h(outcome(s, f, o))).join(' OR ') + '.</div>' : '') + '</div>';
    };
    return '<div class="race-detail"><strong>' + h(d.team.name) + '</strong> · ' + d.team.remaining + ' remaining' +
      forecastDetail(s,d) + '<details><summary>Mathematical possibilities (not a forecast)</summary>' +
      (statuses || '<div>No confirmed overall cutoff available for this stage.</div>') +
      '<div class="tn-foot">NRR: unknown future scorecards can change ties. Use the conditional NRR target below.' +
      ' A better rank bound is not a forecast.</div>' +
      (own.length ? '<details open><summary>What if we win, lose or share points?</summary>' +
        own.map(cases).join('') + '</details>' : '') +
      (rivals.length ? '<details' + (rivals.length <= 4 ? ' open' : '') + '><summary>Who to support (' +
        rivals.length + ' cutoff/fixture scenarios)</summary>' + rivals.map(cases).join('') + '</details>' :
        '<div class="tn-foot">No rival outcome with a changed point-rank bound was identified.</div>') +
      '<details><summary>Remaining fixtures (' + d.fixtures.length + ')</summary>' +
      d.fixtures.map(f => '<div>' + h(label(s, f)) + ' · match ' + f.match_no + '</div>').join('') +
      '</details></details></div>';
  }

  function renderOfficial(s) {
    const d = s.data;
    const f=d.forecast;
    const rows = d.table.map(r => {
      const open = s.selected === r.id;
      const cut = d.cutoffs.some(c => c[1] === r.rank);
      return '<tr class="' + (cut ? 'cut' : '') + '"><td>' + r.rank +
        '</td><td><button class="race-team" type="button" data-action="team" data-id="' + r.id +
        '" aria-expanded="' + open + '">' + h(r.short_name) + (open ? ' ▴' : ' ▾') +
        '</button></td><td>' + r.played + '</td><td>' + r.won + '</td><td>' + r.lost +
        '</td><td>' + r.tied + '</td><td>' + r.no_result + '</td><td class="pts">' + r.points +
        '</td><td>' + (r.max_points ?? '—') + '</td><td>' + nrr(r.nrr) + '</td><td>' + h(chanceText(forecastRow(s,r.id))) + '</td><td>' + h(trendText(forecastRow(s,r.id))) + '</td></tr>' +
        (open ? '<tr><td colspan="12" class="race-detail-cell">' + detailHtml(s, d.detail) + '</td></tr>' : '');
    }).join('');
    find(s.root, 'official').innerHTML = '<div class="card race-card"><div class="card-title">Official · ' +
      h(d.stage) + '</div><div class="tn-foot">' +
      d.cutoffs.map(([name, count]) => 'Top ' + count + ' → ' + h(name)).join(' · ') +
      '</div><label>Forecast model <select data-race="forecast-model"><option value="neutral"'+(s.model==='neutral'?' selected':'')+'>Neutral 50/50</option><option value="strength"'+(s.model==='strength'?' selected':'')+'>Stage strength</option></select></label>'+
      (f?.available ? '<div class="tn-foot">'+h(f.samples)+' simulated finishes · '+h(f.assumption)+' · '+h(f.tie_assumption)+'</div>'+
      f.cutoffs.map(c=>'<div class="tn-foot">Projected '+h(c.label)+' cutoff: '+h(c.median)+' pts (middle 80% '+h(c.low)+'–'+h(c.high)+')</div>').join('')+
      '<div class="tn-foot">'+h(f.nrr_note)+' '+(f.trend_fixture==null?'No reliable prior result.':'Trend: reconstructed before/after M'+h(f.trend_fixture)+'.')+'</div>':
      '<div class="tn-foot">'+h(f?.reason||'Forecast unavailable.')+'</div>')+
      '<div class="race-scroll"><table class="tn-table race-table"><thead><tr>' +
      '<th>#</th><th>Team</th><th>P</th><th>W</th><th>L</th><th>T</th><th>NR</th>' +
      '<th>Pts</th><th>Max</th><th>NRR</th><th>Chance</th><th>Δ</th></tr></thead><tbody>' + rows +
      '</tbody></table></div><div class="tn-foot">Pts = official · Max = highest possible points. Tap any team.</div>' +
      (d.reason ? '<div class="tn-foot">' + h(d.reason) + '</div>' : '') +
      '<div class="tn-foot" data-race="freshness">Updated ' + h(new Date(d.updated).toLocaleTimeString()) + '</div></div>';
  }

  function renderLive(s) {
    const rows = s.data.live || [];
    find(s.root, 'live').innerHTML = rows.length ? '<div class="card race-card"><div class="card-title">Live projection · not official</div>' +
      rows.map(l => {
        const f = fixture(s, l.fixture_id);
        const impacts = (s.data.detail?.rivals || []).filter(r => r.fixture_id === l.fixture_id);
        const projected=s.data.forecast?.live?.find(x=>x.fixture_id===l.fixture_id)?.impacts||[];
        const selectedForecast=s.data.forecast?.detail?.[0]?.impacts?.find(x=>x.fixture_id===l.fixture_id);
        return '<div class="race-fixture"><strong>' + h(label(s, f)) + '</strong><div>' +
          h(l.batting) + ' ' + h(l.runs) + '/' + h(l.wickets) + ' · ' + h(l.overs) + ' overs' +
          (l.legal_balls_remaining == null ? '' : ' · ' + l.legal_balls_remaining + ' legal balls left') +
          (l.target ? ' · Target ' + h(l.target) : '') + '</div>' +
          (selectedForecast ? '<div>Forecast: '+selectedForecast.cases.map(c=>h(outcome(s,f,c.outcome))+': '+h(chanceText(c))).join(' · ')+'</div>' : '')+
          projected.map(r=>'<div>'+h(short(s,r.id))+': '+h(outcome(s,f,'team1'))+' '+h(chanceText(r.team1))+' / '+h(outcome(s,f,'team2'))+' '+h(chanceText(r.team2))+'</div>').join('')+
          impacts.map(r => '<div class="tn-foot">' + h(r.cutoff) + ': ' + r.cases.map(c =>
            h('If ' + outcome(s, f, c.outcome) + ' → ' + c.status + ', rank ' + c.best + '–' + c.worst)).join(' · ') +
            '</div>').join('') + '</div>';
      }).join('') + '<div class="tn-foot">Reads current scorecard state; points update only when the official result posts.</div></div>' : '';
  }

  function renderWhatIf(s) {
    const el = find(s.root, 'whatif');
    if (!s.data.supported || !s.data.fixture_rows.length || s.archive) { el.innerHTML = ''; return; }
    const available = s.data.fixture_rows.filter(f => !s.scenarios.some(x => x.fixture_id === f.id));
    el.innerHTML = '<div class="card race-card"><div class="card-title">What If · private scenario</div>' +
      '<div class="tn-foot">Combine unfinished fixtures. No changes are saved to the tournament.</div>' +
      '<div data-race="notice" class="tn-foot">' + h(s.notice || '') + '</div>' +
      '<div data-race="scenario-list">' + s.scenarios.map(x => {
        const f = fixture(s, x.fixture_id);
        return '<div class="race-fixture">' + h(label(s, f) + ': ' + outcome(s, f, x.outcome)) +
          (x.scorecard ? ' · scorecard' : ' · result only') +
          ' <button class="chip" type="button" data-action="remove" data-id="' + x.fixture_id + '">Remove</button></div>';
      }).join('') + '</div>' +
      (available.length ? '<label>Fixture<select data-race="fixture">' + opts(available.map(f => [f.id, label(s, f)])) +
        '</select></label><label>Outcome<select data-race="outcome"></select></label>' +
        '<label>Method<select data-race="method"><option value="result">Result only</option><option value="score">Enter scorecard</option></select></label>' +
        '<div data-race="score-fields" hidden><label>Batting first<select data-race="first"></select></label>' +
        '<div class="race-inputs">' +
        ['1','2'].map(i => '<fieldset><legend>Innings ' + i + '</legend>' +
          '<label>Runs<input type="number" min="0" max="1000" data-race="runs' + i + '"></label>' +
          '<label>Legal balls<input type="number" min="1" max="600" data-race="balls' + i + '" value="' +
          h(s.data.quota || '') + '"></label>' +
          '<label>Wickets<input type="number" min="0" max="10" data-race="wickets' + i + '" value="0"></label></fieldset>').join('') +
        '</div><label><input type="checkbox" data-race="super-over"> Level regulation scores; Super Over decides winner</label></div>' +
        '<button class="hub-button" type="button" data-action="add">Add fixture</button>' : '') +
      '<div class="race-actions"><button class="hub-button" type="button" data-action="project">Project table</button>' +
      '<button class="chip" type="button" data-action="reset">Reset to official</button></div>' +
      '<div data-race="projection"></div></div><div data-race="target"></div>';
    if (available.length) updateFixtureControls(s);
    renderProjection(s);
    renderTargetForm(s, true);
  }

  function updateFixtureControls(s) {
    const id = number(find(s.root, 'fixture'));
    const f = fixture(s, id);
    if (!f) return;
    find(s.root, 'outcome').innerHTML = opts(['team1','team2','tie','no_result'].map(o => [o, outcome(s, f, o)]));
    find(s.root, 'first').innerHTML = opts([[f.team1, short(s, f.team1)], [f.team2, short(s, f.team2)]]);
    toggleScoreFields(s);
  }

  function toggleScoreFields(s) {
    const method = find(s.root, 'method');
    if (!method) return;
    const nr = find(s.root, 'outcome').value === 'no_result';
    if (nr) method.value = 'result';
    find(s.root, 'score-fields').hidden = method.value !== 'score';
  }

  function renderProjection(s) {
    const el = find(s.root, 'projection');
    if (!el) return;
    const p = s.scenarioResult;
    el.innerHTML = !p ? '' : '<div class="card-title">What If projection</div><div class="tn-foot">' +
      (p.unknown_nrr.length ? 'Result-only entries leave NRR and exact tie ranks unknown. ' : '') +
      p.unplayed + ' other fixtures excluded; not a final qualification forecast.</div>' +
      '<div class="race-scroll"><table class="tn-table"><thead><tr><th>Rank</th><th>Team</th><th>Pts</th><th>NRR</th></tr></thead><tbody>' +
      p.table.map(r => '<tr><td>' + (r.rank ?? r.best + '–' + r.worst) + '</td><td>' + h(r.name) +
        '</td><td>' + r.points + '</td><td>' + nrr(r.nrr) + '</td></tr>').join('') + '</tbody></table></div>';
  }

  function renderTargetForm(s, force) {
    const el = find(s.root, 'target');
    if (!el) return;
    const owned = s.data.fixture_rows.filter(f => [f.team1,f.team2].includes(s.selected) &&
      !s.scenarios.some(x => x.fixture_id === f.id));
    if (!owned.length || !s.data.cutoffs.length) {
      el.innerHTML = '<div class="tn-foot">Select a team with an unfinished fixture to calculate an NRR target.</div>';
      el.dataset.key = '';
      return;
    }
    const key = [s.selected, s.data.stage_id, owned.map(f => f.id).join(','), s.data.cutoffs.map(c => c[1]).join(',')].join(':');
    if (!force && el.dataset.key === key) return;
    el.dataset.key = key;
    el.innerHTML = '<div class="card race-card"><div class="card-title">Conditional NRR target · ' + h(short(s, s.selected)) + '</div>' +
      '<label>Fixture<select data-race="target-fixture">' + opts(owned.map(f => [f.id,label(s,f)])) + '</select></label>' +
      '<label>Cutoff<select data-race="cutoff">' + opts(s.data.cutoffs.map(([name,n]) => [n,'Top '+n+' · '+name])) + '</select></label>' +
      '<label>Question<select data-race="target-mode"><option value="defend">Defend a score</option><option value="chase">Chase a target</option></select></label>' +
      '<label>First innings score (180 means target 181)<input data-race="target-runs" type="number" min="1" max="999" value="180"></label>' +
      '<label data-race="overshoot-field" hidden>Winning score above target<input data-race="overshoot" type="number" min="0" max="5" value="0"></label>' +
      '<button class="hub-button" type="button" data-action="target">Calculate</button><div data-race="target-result"></div></div>';
    renderTargetResult(s);
  }

  function renderTargetResult(s) {
    const el = find(s.root, 'target-result');
    if (!el) return;
    const r = s.targetResult;
    if (!r) { el.innerHTML = ''; return; }
    el.innerHTML = '<div class="race-fixture">' +
      (r.available ? '<strong>' + (r.mode === 'defend' ? 'Hold opponent to at most ' + r.max_value + ' runs' :
        'Finish by legal ball ' + r.max_value + ' (' + Math.floor(r.max_value/6) + '.' + r.max_value%6 + ' overs)') +
        '</strong><div>Qualifying ' + (r.mode === 'defend' ? 'conceded totals' : 'legal-ball counts') + ': ' +
        r.ranges.map(([a,b]) => a === b ? a : a + '–' + b).join(', ') + '</div>' :
        h(r.reason || 'No qualifying scorecard in this scenario.')) +
      (r.conditional ? '<div><strong>Conditional:</strong> ' + r.remaining_other + ' other unfinished fixtures excluded.</div>' : '') +
      '<div class="tn-foot">' + h(r.assumption || '') + '</div></div>';
  }

  async function runScenario(s, mode, body) {
    const request = ++s.scenarioSeq;
    const revision = s.data.revision;
    const notice = find(s.root, 'notice');
    notice.textContent = 'Calculating…';
    try {
      const {ok, data} = await api(endpoint, {tournament_id:s.tid, archive:s.archive,
        stage_id:s.data.stage_id, revision, team_id:s.selected, scenarios:s.scenarios, mode, ...body});
      if (!isCurrent(s) || request !== s.scenarioSeq || revision !== s.data.revision) return;
      if (!ok) throw new Error(data.message || 'Calculation unavailable.');
      if (mode === 'what_if') { s.scenarioResult = data; renderProjection(s); }
      else { s.targetResult = data; renderTargetResult(s); }
      notice.textContent = '';
    } catch (error) {
      if (isCurrent(s) && request === s.scenarioSeq) notice.textContent = error.message;
    }
  }

  function onClick(s, event) {
    const button = event.target.closest('button[data-action]');
    if (!button || !s.root.contains(button)) return;
    const action = button.dataset.action;
    if (action === 'refresh') { refresh(s, true); return; }
    if (!s.data?.available) return;
    if (action === 'team') {
      const id = Number(button.dataset.id);
      s.selected = s.selected === id ? null : id;
      s.data.detail = null;
      s.targetResult = null; s.scenarioSeq++;
      renderOfficial(s); renderLive(s); renderTargetForm(s, true); refresh(s, true);
    } else if (action === 'add') {
      const f = fixture(s, number(find(s.root, 'fixture')));
      if (!f) return;
      const entry = {fixture_id:f.id,outcome:find(s.root,'outcome').value};
      if (find(s.root,'method').value === 'score') {
        entry.scorecard = {batting_first:number(find(s.root,'first')), super_over:find(s.root,'super-over').checked};
        for (const i of [1,2]) for (const key of ['runs','balls','wickets']) {
          const value = number(find(s.root,key+i));
          if (!Number.isInteger(value)) { find(s.root,'notice').textContent = 'Enter all scorecard values.'; return; }
          entry.scorecard[key+i] = value;
        }
      }
      s.scenarios.push(entry); s.scenarioResult = s.targetResult = null; s.notice = ''; s.scenarioSeq++;
      renderWhatIf(s);
    } else if (action === 'remove' || action === 'reset') {
      s.scenarios = action === 'reset' ? [] : s.scenarios.filter(x => x.fixture_id !== Number(button.dataset.id));
      s.scenarioResult = s.targetResult = null; s.notice = ''; s.scenarioSeq++;
      renderWhatIf(s);
    } else if (action === 'project') {
      runScenario(s,'what_if',{});
    } else if (action === 'target') {
      runScenario(s,'target',{fixture_id:number(find(s.root,'target-fixture')),
        cutoff:number(find(s.root,'cutoff')),runs:number(find(s.root,'target-runs')),
        target_mode:find(s.root,'target-mode').value,overshoot:number(find(s.root,'overshoot'))});
    }
  }

  function onChange(s, event) {
    const key = event.target.dataset.race;
    if (key === 'forecast-model') { s.model=event.target.value; refresh(s,true); }
    else if (key === 'fixture') updateFixtureControls(s);
    else if (key === 'method' || key === 'outcome') toggleScoreFields(s);
    else if (key === 'target-mode') find(s.root,'overshoot-field').hidden = event.target.value !== 'chase';
  }
  window.CMUQualification = {mount};
})();

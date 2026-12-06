const TI_VIEWS = [
  ['hub', 'hub', 'Overview'], ['mine', 'hub', 'My fixtures'],
  ['qualification', 'qualification', 'Qualification'], ['player', 'history', 'Player history'],
  ['analytics', 'analytics', 'Analytics'], ['franchise', 'franchise', 'My franchise'],
  ['legacy', 'legacy', 'Records'], ['report', 'media', 'CMU Insider'],
];

function tiElement(tag, text, parent) {
  const element = document.createElement(tag);
  if (text) element.textContent = text;
  if (parent) parent.append(element);
  return element;
}

function tiDirectory(rows, parent) {
  if (!rows.length) return;
  const actions = tiElement('div', '', parent);
  actions.className = 'hub-actions';
  for (const row of rows) {
    const button = tiElement('button', row.name + ' · Intelligence', actions);
    button.className = 'hub-button';
    button.addEventListener('click', () => tnOpenIntelligence(row.id));
  }
}

async function tnOpenIntelligence(id) {
  const request = ++scorecardRequest;
  const tabs = document.getElementById('lm-drawer-tabs');
  const body = document.getElementById('lm-drawer-body');
  tabs.replaceChildren();
  body.textContent = 'Loading tournament intelligence…';
  document.getElementById('lm-drawer-backdrop').style.display = 'block';
  document.getElementById('lm-drawer').classList.add('open');
  const {ok, data} = await api('/api/webapp/tournament/intelligence', {tournament_id: id, view: 'modules'});
  if (request !== scorecardRequest || currentScreen !== 'tournament') return;
  if (!ok) {
    body.textContent = data.message || 'Tournament intelligence is unavailable.';
    return;
  }
  for (const [view, feature, label] of TI_VIEWS) {
    if (!data.modules.includes(feature)) continue;
    const button = tiElement('button', label, tabs);
    button.className = 'chip';
    button.addEventListener('click', () => {
      tabs.querySelectorAll('button').forEach(item => item.classList.toggle('active', item === button));
      tnIntelligenceView(id, view, data.teams);
    });
  }
  if (tabs.firstElementChild) tabs.firstElementChild.click();
  else body.textContent = 'No Mini App intelligence views are enabled.';
}

function tiField(form, label, name, options) {
  const wrapper = tiElement('label', label + ' ', form);
  const control = tiElement(options.tag || 'input', '', wrapper);
  control.name = name;
  for (const [key, value] of Object.entries(options)) {
    if (key !== 'tag') control[key] = value;
  }
  wrapper.after(document.createTextNode(' '));
  return control;
}

function tiOptions(select, rows) {
  for (const [value, label] of rows) tiElement('option', label, select).value = value;
}

function tnIntelligenceView(id, view, teams) {
  const request = ++scorecardRequest;
  const body = document.getElementById('lm-drawer-body');
  body.replaceChildren();
  const search = tiElement('form', '', body);
  const results = tiElement('section', '', body);
  results.setAttribute('aria-live', 'polite');

  if (view === 'player') {
    tiField(search, 'Player', 'query', {maxLength: 160, placeholder: 'Name or #card ID', required: true});
    tiField(search, 'Season', 'season', {maxLength: 20, placeholder: 'All linked seasons'});
  } else if (view === 'qualification') {
    tiField(search, 'Team', 'query', {maxLength: 120, placeholder: 'Your team'});
    tiOptions(tiField(search, 'Cutoff', 'top', {tag: 'select'}), [['', 'Playoff places'], ['2', 'Top two']]);
    const details = tiElement('details', '', search);
    tiElement('summary', 'Test a fixture outcome or defending margin', details);
    tiField(details, 'Fixture ID', 'fixture_id', {type: 'number', min: 1});
    tiOptions(tiField(details, 'Outcome', 'outcome', {tag: 'select'}), [
      ['home', 'First team wins'], ['away', 'Second team wins'], ['tie', 'Tie'], ['no_result', 'No result'],
    ]);
    tiField(details, 'Defending runs', 'runs', {type: 'number', min: 1, max: 1000});
    tiField(details, 'Legal balls per innings', 'balls', {type: 'number', min: 1, max: 600});
  } else if (view === 'franchise') {
    tiOptions(tiField(search, 'Team', 'team_id', {tag: 'select'}), teams.map(team => [team.id, team.name]));
  }

  if (search.children.length) tiElement('button', 'Load', search).className = 'chip';
  let revision = 0;
  async function load(event) {
    event?.preventDefault();
    const version = ++revision;
    const payload = {tournament_id: id, view};
    for (const [key, val] of new FormData(search)) {
      if (val) payload[key] = ['team_id', 'top', 'fixture_id', 'runs', 'balls'].includes(key) ? Number(val) : val;
    }
    if (!payload.fixture_id) delete payload.outcome;
    if (payload.runs || payload.balls) payload.view = 'nrr';
    results.textContent = 'Loading…';
    const {ok, data} = await api('/api/webapp/tournament/intelligence', payload);
    if (request !== scorecardRequest || version !== revision || currentScreen !== 'tournament') return;
    if (!ok) {
      results.textContent = data.message || 'This view is unavailable.';
      return;
    }
    results.replaceChildren();
    tnIntelligenceContent(results, payload, data.data);
  }
  search.addEventListener('submit', load);
  if (!['player', 'qualification'].includes(view)) load();
}

function tnIntelligenceContent(target, payload, data) {
  const p = text => tiElement('p', text, target);
  const head = text => tiElement('h3', text, target);
  const list = (title, rows, label) => {
    if (title) tiElement('h4', title, target);
    if (!rows.length) {
      p('Data unavailable for this view.');
      return;
    }
    const items = tiElement('ul', '', target);
    for (const row of rows) tiElement('li', label(row), items);
  };
  const fixtures = (title, rows, locked) => {
    list(title, rows, row => ['#' + row.id, row.teams.join(' v '), row.result || row.status].join(' · '));
    if (locked) p(locked + ' fixtures pending release.');
  };
  if (payload.view === 'hub') {
    const progress = data.progress;
    head(data.name);
    p([progress.stage, progress.completed + '/' + progress.confirmed + ' confirmed fixtures completed',
      progress.live + ' live'].join(' · '));
    if (progress.unresolved) p(progress.unresolved + ' fixtures awaiting opponents.');
    if (progress.playoffs_unseeded) p('Playoff fixtures are yet to be determined.');
    if (progress.schedule_open_ended) p('Progress counts recorded fixtures in an open-ended schedule.');
    fixtures('Recent results', data.results.fixtures, 0);
    if (data.live.fixtures.length) fixtures('Live matches', data.live.fixtures, 0);
    for (const table of data.tables) {
      list(table.name, table.teams.slice(0, 5), row => row.name + ' · ' + row.points + ' pts · NRR ' + tnNrr(row.nrr));
    }
    list('Leading run scorers', data.leaders.runs, r => r.name + ' · ' + r.value + ' runs');
    list('Leading wicket takers', data.leaders.wickets, r => r.name + ' · ' + r.value + ' wickets');
  } else if (payload.view === 'mine') {
    fixtures('', data.fixtures, data.locked);
  } else if (payload.view === 'qualification') {
    head(data.team + ' · ' + data.status.replaceAll('_', ' '));
    if (data.best_rank) p('Possible rank ' + data.best_rank + '–' + data.worst_rank + ' · Top ' + data.spots + ' cutoff');
    if (data.wins_to_guarantee != null) p(data.wins_to_guarantee + ' wins to guarantee this cutoff.');
    if (data.reason) p(data.reason);
    if (data.fixtures?.length) p('Relevant fixtures ' + data.fixtures.map(row => '#' + row.id).join(', '));
  } else if (payload.view === 'nrr') {
    head(data.team);
    if (data.available) {
      p('Win by ' + data.margin + ' runs · Projected NRR ' + tnNrr(data.nrr));
      p(data.assumption);
    } else p(data.reason);
  } else if (payload.view === 'player') {
    if (!data.available) {
      p(data.message);
      if (data.candidates.length) list('Matches', data.candidates, r => '#' + (r.id || '—') + ' ' + r.name);
      return;
    }
    head(data.name + (data.card_only ? ' · Card #' : ' · Card family #') + data.id);
    const numbers = row => row.appearances + ' appearances · ' + row.batting.runs + ' runs · ' + row.bowling.wickets + ' wickets';
    if (data.total) p(data.format + ' · ' + data.overs + ' overs · ' + numbers(data.total));
    list('Season breakdown', data.seasons, row => [row.name, row.ref, row.teams.join(', '), (row.stats ? numbers(row.stats) : row.missing)].join(' · '));
    list('Auction history', data.auction_history, r => [r.franchise, r.price_lakh + ' lakh', r.acquisition].join(' · '));
  } else if (payload.view === 'analytics') {
    p(data.scorecards + ' eligible scorecards · ' + data.delivery_scorecards +
      ' with usable deliveries · Phase minimum ' + data.min_phase_balls + ' balls.');
    list('Partnerships', data.partnerships, r => r.names.join(' & ') + ' · ' + r.runs + ' runs');
    if (data.analytical_awards.length) list('Analytical awards', data.analytical_awards,
      award => [award.name, award.holders.map(row => row.name).join(' / '), award.criterion, award.value].join(' · '));
    list('Phase performance', data.phases.slice(0, 20), r =>
      [r.name, r.format, r.phase, r.side, r.runs + ' runs', r.balls + ' balls', r.wickets + ' wickets', r.dot_rate + '% dots'].join(' · '));
    list('Fielding', data.fielding.slice(0, 20), r =>
      [r.name, (r.catches + r.keeper_catches) + ' catches', r.stumpings + ' stumpings',
        (r.direct_runouts + r.assisted_runouts + r.unclassified_runouts) + ' run-out involvements'].join(' · '));
  } else if (payload.view === 'franchise') {
    head(data.name);
    p('Recent form · ' + (data.form.join(' ') || 'Unavailable'));
    const form = tiElement('form', '', target);
    tiField(form, 'Private strategy notes', 'note', {tag: 'textarea', maxLength: 2000, value: data.note});
    tiElement('button', 'Save note', form).className = 'chip';
    const status = tiElement('span', '', form);
    status.setAttribute('role', 'status');
    form.addEventListener('submit', async event => {
      event.preventDefault();
      const saved = await api('/api/webapp/tournament/intelligence', {
        tournament_id: payload.tournament_id, team_id: payload.team_id, view: 'note', note: new FormData(form).get('note'),
      });
      status.textContent = saved.ok ? 'Saved.' : saved.data.message || 'Could not save your note.';
    });
    list('Squad', data.squad, r => [r.name, r.role, (r.rating ?? '—') + ' OVR', r.available ? 'Available' : 'Unavailable'].join(' · '));
    if (data.suggestion) list('Suggested XI', data.suggestion, r => r.name);
    else p('No eligible XI found from the available squad.');
    fixtures('Remaining fixtures', data.fixtures, 0);
    list('Upcoming opponents', data.opponents, r => [r.name, (r.points ?? 0) + ' pts', r.form.join(' ')].join(' · '));
    list('Auction value', data.auction_value, r => [r.name, r.price_lakh + ' lakh', r.runs + ' runs', r.wickets + ' wickets'].join(' · '));
  } else if (payload.view === 'legacy') {
    list('Verified seasons', data.seasons, row => [row.name, 'Champion ' + (row.honours.champion?.team || 'unavailable'),
      'Runner-up ' + (row.honours.runner_up?.team || 'unavailable')].join(' · '));
  } else {
    head(data.title);
    list('', data.lines.slice(1), line => line);
  }
}

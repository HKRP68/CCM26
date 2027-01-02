/* global api, navigate */
const EventHub = (() => {
  const root = document.getElementById('events-hub-content');
  const heading = document.getElementById('events-hub-title');
  const labels = {live: 'Live Event', moment: 'Cricket Moment', boss: 'Boss Battle',
    tournament_team: 'Tournament Team · Hard', own_roster: 'Own Roster · Hard++',
    coins: 'Coins', gems: 'Gems', quest_points: 'Quest Points'};
  const statusNames = {in_progress: 'In progress', grace: 'In grace', under_review: 'Under review', scheduled: 'Scheduled',
    locked: 'Awaiting qualification', simulating: 'Simulating', technical_void: 'Technical void', forfeited: 'Forfeited', no_result: 'No result'};
  const label = value => labels[value] || String(value).replaceAll('_', ' ');
  const title = status => statusNames[status] || status[0].toUpperCase() + status.slice(1);
  let pending = false;
  let activeEvent = null;
  let clockOffset = 0;
  let countdown = null;
  let screenEpoch = 0;
  const fixturePolls = new Set();

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function button(text, action) {
    const node = element('button', text, 'hub-button');
    node.type = 'button';
    node.addEventListener('click', action);
    return node;
  }

  function say(text, error = false) {
    const status = document.getElementById('events-hub-status');
    status.textContent = text;
    status.classList.toggle('ev-error', error);
  }

  function date(value, timeZone) {
    const options = {year: 'numeric', month: 'short', day: 'numeric', hour: 'numeric',
      minute: '2-digit', timeZone, timeZoneName: 'short'};
    return new Intl.DateTimeFormat(undefined, options).format(new Date(value));
  }

  function duration(value) {
    const remaining = Math.max(0, Math.ceil((Date.parse(value) - Date.now() - clockOffset) / 1000));
    if (!remaining) return 'Window ended';
    const hours = Math.floor(remaining / 3600);
    const minutes = Math.floor(remaining / 60) % 60;
    return hours ? `${hours}h ${minutes}m remaining` : `${minutes}m ${remaining % 60}s remaining`;
  }

  function timeNode(value, timezone) {
    const node = element('time', date(value, timezone));
    node.dateTime = value;
    return node;
  }

  async function request(path, body = {}) {
    const {ok, data} = await api('/api/webapp/events-hub' + path, body);
    if (!ok || !data?.ok) {
      const error = new Error(data?.message || 'Events are unavailable. Try again.');
      error.conflict = data?.error === 'conflict';
      throw error;
    }
    clockOffset = Date.parse(data.server_time) - Date.now();
    return data;
  }

  async function load(eventId = null) {
    stop();
    const epoch = screenEpoch;
    activeEvent = eventId;
    say('Loading events…');
    root.replaceChildren();
    try {
      const data = await request(eventId ? '/' + eventId : '');
      if (epoch !== screenEpoch) return;
      say('');
      if (data.competition) renderCompetition(data.competition);
      else if (eventId) renderDetail(data.event);
      else { heading.textContent = 'Events Hub'; renderList(data.events, data.trophies); }
    } catch (error) {
      if (epoch !== screenEpoch) return;
      say(error.message, true);
      const controls = [button('Retry', () => load(eventId))];
      if (eventId) controls.push(button('All events', () => load()));
      root.replaceChildren(...controls);
    }
  }

  async function mutate(buttonNode, body) {
    if (pending) return;
    pending = true;
    const eventId = activeEvent;
    const epoch = screenEpoch;
    buttonNode.disabled = true;
    say('Saving…');
    try {
      const response = await request('/action', body);
      if (response.game_id && ['start', 'attempt'].includes(body.action)) {
        openArena(response.game_id);
        return;
      }
      if (epoch === screenEpoch) {
        await load(eventId);
        if (activeEvent === eventId && document.getElementById('screen-events').classList.contains('active')) {
          const next = root.querySelector('.ev-primary');
          if (next) next.focus();
          else {
            heading.tabIndex = -1;
            heading.focus();
          }
        }
      }
    } catch (error) {
      if (epoch === screenEpoch) {
        if (error.conflict) await load(eventId);
        say(error.message, true);
      }
    } finally {
      pending = false;
      buttonNode.disabled = false;
    }
  }

  function action(text, body) {
    return button(text, event => mutate(event.currentTarget, body));
  }

  function renderList(events, trophies = []) {
    if (trophies.length) {
      const cabinet = detailsCard('Collection Book · Event trophies', root);
      for (const trophy of trophies) cabinet.append(button(
        `${trophy.event} · ${trophy.team} · ${title(trophy.mode)} ${trophy.format}`, () => load(trophy.event_id)));
    }
    if (!events.length) {
      root.append(element('p', 'There are no published events available right now.', 'ev-meta'));
      lobbyEntry(root);

      return;
    }
    lobbyEntry(root);
    const groups = [
      ['My events', events.filter(e => e.joined && !['closed', 'cancelled'].includes(e.availability))],
      ['Featured', events.filter(e => e.featured && !e.joined && !['closed', 'cancelled'].includes(e.availability))],
      ['Paused', events.filter(e => !e.joined && !e.featured && e.availability === 'paused')],
      ['Daily Moments', events.filter(e => !e.joined && !e.featured && e.availability === 'live' && e.cadence === 'daily')],
      ['Weekly Moments', events.filter(e => !e.joined && !e.featured && e.availability === 'live' && e.cadence === 'weekly')],
      ['Live now', events.filter(e => !e.joined && !e.featured && e.availability === 'live' && e.cadence === 'none')],
      ['Upcoming', events.filter(e => !e.joined && !e.featured && e.availability === 'upcoming')],
      ['History', events.filter(e => e.joined && ['closed', 'cancelled'].includes(e.availability))],
    ];
    for (const [group, items] of groups) {
      if (!items.length) continue;
      root.append(element('h2', group));
      for (const item of items) {
        const row = element('article', null, 'ev-row');
        const sub = element('p', `${label(item.kind)} · ${item.format} · ${title(item.availability)}`, 'ev-meta');
        const open = item.availability === 'upcoming';
        const when = element('p', open ? 'Opens ' : 'Closes ', 'ev-meta');
        when.append(timeNode(open ? item.opens_at : item.closes_at, item.timezone));
        row.append(element('h3', item.name), sub, when,
          button(item.joined ? 'Open campaign' : 'View event', () => load(item.id)));
        root.append(row);
      }
    }
  }

  function select(items, descriptor) {
    const field = element('label', descriptor);
    const control = element('select');
    for (const item of items) {
      const option = element('option', item.text);
      option.value = item.value;
      control.append(option);
    }
    field.append(control);
    return {field, control};
  }

  function assets(values = {}) {
    return Object.entries(values).filter(([, value]) => value)
      .map(([key, value]) => `${value.toLocaleString()} ${label(key)}`).join(' · ');
  }

  function rewardsPreview(event) {
    const box = element('details', null, 'ev-panel');
    box.append(element('summary', 'Reward preview'));
    if (event.community_xp) box.append(element('p',
      `${event.community_xp} Community XP for eligible play, subject to the Arena's limits.`, 'ev-meta'));
    for (const tier of ['free', 'diamond']) {
      box.append(element('h3', title(tier)));
      const rows = Object.entries(event.rewards_preview[tier] || {}).filter(([, value]) => assets(value));
      for (const [key, value] of rows) box.append(element('p', `${title(key)} · ${assets(value)}`, 'ev-meta'));
      if (!rows.length) box.append(element('p', 'No wallet rewards for this track.', 'ev-meta'));
    }
    return box;
  }

  function renderDetail(event) {
    heading.textContent = event.name;
    const header = element('header', null, event.joined ? 'ev-campaign-header' : 'ev-panel');
    // A Live Event draws a ground per fixture, so it reports no event-wide pitch.
    const identity = [label(event.kind), event.format, event.pitch && `${event.pitch} pitch`];
    header.append(button('All events', () => load()),
      element('p', identity.filter(Boolean).join(' · '), 'ev-meta'));
    if (event.chapter.name) header.append(element('p',
      `${event.chapter.name} · Moment ${event.chapter.position}`, 'ev-meta'));
    if (event.boss_goal) {
      const goal = element('p', `${event.boss_goal.winners.toLocaleString()} of ${event.boss_goal.target.toLocaleString()} distinct boss winners`);
      header.append(goal);
    }
    if (event.banner_url && !event.joined) {
      const banner = element('img', null, 'ev-banner');
      banner.src = event.banner_url;
      banner.alt = '';
      banner.loading = 'lazy';
      header.append(banner);
    }
    if (event.description && !event.joined) header.append(element('p', event.description));

    const dates = element('p', 'Opens ', 'ev-meta');
    dates.append(timeNode(event.opens_at, event.timezone), ' · Closes ', timeNode(event.closes_at, event.timezone));
    if (!event.joined) {
      header.append(dates);
      const rules = element('details');
      rules.append(element('summary', 'Competition rules'));
      if (event.kind === 'live' && !event.survival) rules.append(element('p', event.rules.ties));
      rules.append(element('p', event.rules.attempts), element('p', event.rules.tier));
      header.append(rules);
    }
    if (event.moment) {
      const m = event.moment;
      const start = `Start at ${m.start_runs}/${m.start_wickets} after ${m.start_over} overs.`;
      const overs = `${m.overs} over${m.overs === 1 ? '' : 's'}`;
      const goal = m.goal_type === 'chase'
        ? (m.side === 'bat' ? `Chase ${m.goal} runs in ${overs}.` : `Defend the target of ${m.target} in ${overs}.`)
        : `${m.side === 'bat' ? 'Score' : 'Take'} ${m.goal} ${m.side === 'bat' ? 'runs' : 'wickets'} in ${overs}.`;
      header.append(element('p', start + ' ' + goal));
    }
    if (!event.joined && event.objectives.length) {
      const objectives = element('details');
      objectives.append(element('summary', 'Objectives'));
      const items = element('ul');
      for (const objective of event.objectives) {
        items.append(element('li', objective.key === 'win' ? objective.title : `${objective.title} · ${objective.comparator || '≥'} ${objective.threshold}`));
      }
      objectives.append(items);
      header.append(objectives);
    }
    root.append(header);
    if (!event.joined) {
      if (!event.joined && event.event_missions?.length) {
      const missions = element('details', null, 'ev-panel');
      missions.append(element('summary', 'Event missions'));
      for (const goal of event.event_missions) {
        missions.append(element('p', `${goal.title} · ${goal.target}` +
          (goal.team_name ? ' · ' + goal.team_name : '') +
          (assets(goal.reward) ? ' · ' + assets(goal.reward) : ''), 'ev-meta'));
      }
      root.append(missions);
    }
    root.append(rewardsPreview(event));
      if (event.chapter_lock) root.append(element('p', event.chapter_lock, 'ev-meta'));
      if (event.participation_block) {
        const current = event.participation_block;
        root.append(element('p', `Already participating in ${current.event} · ${current.team} · ${current.mode}`));
        root.append(liveAction('Continue Current Event', () => load(current.event_id)));
      }
      if (event.join_reason) root.append(element('p', event.join_reason, 'ev-meta'));
      if (!event.can_join) return;
      const form = element('section', null, 'ev-panel');
      form.append(element('h3', 'Join event'));
      if (event.places) form.append(element('p', `${event.places.left} of ${event.places.limit} places left`, 'ev-meta'));
      const modes = select(event.modes.map(mode => ({value: mode, text: label(mode)})), 'Participation');
      const teams = select(event.teams.map(team => ({value: team.key, text: team.name})), 'Team');
      const cutoff = element('p', 'Enroll by ', 'ev-meta');
      cutoff.append(timeNode(event.enrollment_cutoff, event.timezone));
      form.append(teams.field, modes.field, cutoff, element('p', event.kind === 'live'
        ? 'Your team and track are locked after joining. Each fixture has one official result.'
        : `You have ${event.attempt_limit} official attempts. A started attempt can be resumed.`, 'ev-meta'),
      button('Confirm and join', e => mutate(e.currentTarget, {action: 'join', event_id: event.id,
        team: teams.control.value, mode: modes.control.value})));
      root.append(form);
      return;
    }
    header.append(element('p', `${event.team} · ${label(event.mode)}`, 'ev-meta'));
    if (event.trophy) header.append(element('p', event.trophy, 'ev-status'));
    const personal = event.games.filter(game => game.personal);
    const active = personal.find(game => ['in_progress', 'grace', 'paused', 'under_review'].includes(game.status));
    if (active) root.append(activeGame(event, active));
    if (event.kind !== 'live') {
      const attempts = element('section', null, 'ev-panel');
      attempts.append(element('h3', 'Official attempts'),
        element('p', `${event.attempts_used} of ${event.attempt_limit} used · Best stars ${event.best_stars}`, 'ev-meta'));
      if (event.can_attempt) {
        const identifiers = {event_id: event.id, game_id: 0, previous_attempt: personal.length};
        attempts.append(event.moment ? action('Start official attempt', { ...identifiers, action: 'attempt' })
          : xiSetup(event, identifiers));
      }
      root.append(attempts);
    }
    const fixtures = element('section', null, 'ev-panel');
    fixtures.append(element('h3', event.kind === 'live' ? 'Fixtures' : 'Attempt history'));
    for (const game of event.games) {
      if (game.id === active?.id) continue;
      const row = element('div', null, 'ev-row');
      const name = game.home ? `${game.home} v ${game.away}` : `Playoff · Round ${game.round}`;
      row.append(element('h3', event.kind === 'live' ? name : `Attempt ${game.attempt}`),
        element('p', game.result?.winner ? `${title(game.status)} · ${game.result.winner} won` :
          title(game.status), 'ev-status'));
      if (!game.result && game.home) {
        const cutoff = element('p', 'Deadline ', 'ev-meta');
        cutoff.append(timeNode(game.cutoff, event.timezone));
        if (Date.parse(game.opens_at) > Date.now() + clockOffset) {
          const opens = element('p', 'Opens ', 'ev-meta');
          opens.append(timeNode(game.opens_at, event.timezone));
          row.append(opens);
        }
        row.append(cutoff);
      }
      if (game.can_start) row.append(xiSetup(event, {event_id: event.id, game_id: game.id, previous_attempt: 0}));
      if (game.result && ['completed', 'success', 'failed'].includes(game.result.kind)) {
        row.append(button('Open match viewer', () => openArena(game.id)));
      }
      if (game.result) resultDetails(row, game, event);
      fixtures.append(row);
    }
    if (!event.games.length) fixtures.append(element('p', 'Your official attempts will appear here.', 'ev-meta'));
    root.append(fixtures);
    if (event.table.length) root.append(standings(event.table));
    if (event.kind === 'live') renderStatistics(event);
    if (event.event_missions?.length) {
      const missions = element('section', null, 'ev-panel');
      missions.append(element('h3', 'Event missions'));
      for (const goal of event.event_missions) {
        missions.append(element('p', `${goal.met ? '✓' : '○'} ${goal.title} · ${goal.measured}/${goal.target}` +
          (assets(goal.reward) ? ' · ' + assets(goal.reward) : ''), 'ev-meta'));
      }
      root.append(missions);
    }
    root.append(progression(event), rewards(event));
  }

  function openArena(gameId) {
    const dev = new URLSearchParams(location.search).get('dev');
    location.assign(`/cricket?event_match_id=${gameId}${dev ? '&dev=' + encodeURIComponent(dev) : ''}`);
  }

  function xiSetup(event, identifiers) {
    const details = element('details');
    details.append(element('summary', 'Match setup'));
    const content = element('div');
    details.append(content);

    let selected = [];
    let setupPending = false;

    function render(setup) {
      const level = {easy: 'Easy', normal: 'Normal', hard: 'Hard', hard_plus: 'Hard++'}[setup.difficulty];
      const info = [setup.format, setup.pitch + ' pitch', setup.venue, setup.weather, level].filter(Boolean);
      const deadline = element('p', 'Start by ', 'ev-meta');
      deadline.append(timeNode(setup.cutoff, event.timezone));
      content.replaceChildren(element('p', `${setup.team} v ${setup.opponent}`),
        element('p', info.join(' · '), 'ev-meta'), deadline);
      for (const goal of setup.objectives) {
        content.append(element('p', goal.key === 'win' ? goal.title : `${goal.title} · ${goal.comparator || '≥'} ${goal.threshold}`, 'ev-meta'));
      }
      const actions = element('div', null, 'ev-actions');

      const toss = setup.toss;
      if (!toss) {
        actions.append(button('Heads', () => show({call: 'heads'})), button('Tails', () => show({call: 'tails'})));
        content.append(element('h3', '🪙 Toss'), element('p', 'Call the coin.'), actions);
        return;
      }
      if (!toss.decision) {
        actions.append(button('🏏 Bat First', () => show({decision: 'bat'})),
          button('🎳 Bowl First', () => show({decision: 'bowl'})));
        content.append(element('p', `The coin lands on ${toss.coin.toUpperCase()} · You won the toss.`), actions);
        return;
      }

      const winner = toss.human_won ? setup.team : setup.opponent;
      content.append(element('p', `${winner} won the toss and elected to ${toss.decision} first.`));
      const confirmed = setup.confirmed_xi;
      const order = confirmed || (setup.fixed_xi ? setup.default_xi : selected);
      const squad = new Map(setup.squad.map(player => [player.roster_id, player]));
      const players = order.map(id => squad.get(id)).filter(Boolean);
      if (confirmed) {
        content.append(element('h3', '🏏 Match ready'));
        const start = button('Start Match', e => mutate(e.currentTarget, {
          ...identifiers, action: identifiers.game_id ? 'start' : 'attempt',
        }));
        start.classList.add('ev-primary');
        actions.append(start);
        if (!setup.fixed_xi) actions.append(button('✏️ Edit XI', () => show({edit: true})));
      } else {
        content.append(element('h3', `${setup.team} Playing XI Selection`),
          element('p', `Selected: ${players.length}/11`, 'ev-meta'));
        if (!setup.fixed_xi) {
          const picks = element('div', null, 'ev-xi-picks');
          setup.squad.forEach((player, index) => {
            const picked = selected.includes(player.roster_id);
            const control = button(`${picked ? '✅ ' : ''}${index + 1}. ${player.name}`, () => {
              if (!picked && selected.length >= 11) return say('Remove a player before adding another.', true);
              selected = picked ? selected.filter(id => id !== player.roster_id) : [...selected, player.roster_id];
              say('');
              render(setup);
              content.querySelectorAll('.ev-xi-picks button')[index]?.focus();
            });
            control.setAttribute('aria-pressed', String(picked));
            picks.append(control);
          });
          content.append(picks);
          if (!selected.length) {
            actions.append(button('⚡ Use suggested XI', () => show({xi: setup.default_xi})));
          } else {
            actions.append(button('🧹 Clear', () => { selected = []; render(setup); }));
          }
        }
        if (order.length === 11) actions.prepend(button('✅ Confirm XI', () => show({xi: order})));
      }
      if (players.length) {
        const lineup = element('ol');
        for (const player of players) lineup.append(element('li', `${player.name} · ${player.category}`));
        content.append(element('p', 'Batting order'), lineup);
      }
      content.append(actions);
    }

    async function show(update = {}) {
      if (setupPending) return;
      setupPending = true;
      content.querySelectorAll('button').forEach(control => { control.disabled = true; });
      if (!content.childNodes.length) content.append(element('p', 'Loading match setup…', 'ev-meta'));
      try {
        const {setup} = await request('/action', {action: 'setup', ...identifiers, ...update});
        if (setup.editing_xi) selected = setup.editing_xi;
        say('');
        render(setup);
      } catch (error) {
        say(error.message, true);
        if (content.querySelector('button')) {
          content.querySelectorAll('button').forEach(control => { control.disabled = false; });
        } else {
          content.replaceChildren(button('Retry setup', () => show()));
        }
      } finally {
        setupPending = false;
      }
    }
    details.addEventListener('toggle', () => { if (details.open && !content.childNodes.length) show(); });
    return details;
  }

  function activeGame(event, game) {
    const box = element('section', null, 'ev-panel');
    const score = game.score;
    box.append(element('h3', `${game.home} v ${game.away}`),
      element('p', title(game.status), 'ev-status'),
      element('div', `${score.runs}/${score.wickets}`, 'ev-score'),
      element('p', `${score.batting} batting · ${score.overs} overs${score.target ? ' · Target ' + score.target : ''}`, 'ev-meta ev-innings'));
    const clock = element('p', duration(game.cutoff), 'ev-meta');
    countdown = setInterval(() => { clock.textContent = duration(game.cutoff); }, 1000);
    const end = element('p', 'Play until ', 'ev-meta');
    end.append(timeNode(game.cutoff, event.timezone));
    box.append(clock, end);
    const open = button('Open CIPL Arena', () => openArena(game.id));
    open.classList.add('ev-primary');
    box.append(open);
    return box;
  }

  function resultDetails(row, game, event) {
    if (game.result.reason) row.append(element('p', label(game.result.reason), 'ev-meta'));
    if (game.result.continuation) {
      const m = game.result.continuation;
      row.append(element('p', `Goal progress ${m.progress}/${m.goal} · ${m.balls_left} legal balls left`, 'ev-meta'));
    }
    if (game.result.objectives?.length) {
      const details = element('details');
      details.append(element('summary', `${game.result.stars} stars · Objective results`));
      for (const obj of game.result.objectives) {
        details.append(element('p', `${obj.title} · ${obj.measured} · Target ${obj.comparator || '≥'} ${obj.threshold} · ${obj.met ? 'Met' : obj.status === 'not_applicable' ? 'Insufficient opportunity' : 'Missed'}`, 'ev-meta'));
      }
      row.append(details);
    }
    if (event.kind === 'live' && game.result.kind === 'completed') {
      row.append(scorecardControl(event, game.id, row));
    } else if (game.result.innings) row.append(scorecardButton(game, row));
  }

  function dataTable(headers, columns) {
    const wrap = element('div', null, 'ev-scroll');
    wrap.tabIndex = 0;
    const grid = element('table');
    const head = element('thead');
    const header = element('tr');
    for (const label of headers) {
      const cell = element('th', label);
      cell.scope = 'col';
      header.append(cell);
    }
    head.append(header);
    const body = element('tbody');
    for (const values of columns) {
      const row = element('tr');
      for (const value of values) row.append(element('td', value));
      body.append(row);
    }
    grid.append(head, body);
    wrap.append(grid);
    return wrap;
  }

  function standings(rows) {
    const section = element('section', null, 'ev-panel');
    section.append(element('h3', 'Personal standings'),
      dataTable(['Team', 'P', 'W', 'L', 'Pts', 'NRR'],
        rows.map(row => [row.name, row.played, row.won, row.lost, row.points, row.nrr.toFixed(3)])));
    return section;
  }

  function progression(event) {
    const box = element('section', null, 'ev-panel');
    box.append(element('h3', 'Progression'));
    const trigger = button('View ' + (event.kind === 'live' ? 'track leaderboard' : 'stats and track leaderboard'), async () => {
      trigger.disabled = true;
      try {
        const result = await request('/progression/' + event.id);
        if (result.leaderboard.length) {
          const rows = result.leaderboard.map(r => [r.rank, r.name, r.wins, r.stars, r.played]);
          box.append(element('h3', `${label(event.mode)} leaderboard`),
            dataTable(['Rank', 'Campaign', 'Wins', 'Stars', 'Played'], rows));
        } else box.append(element('p', 'Official results will appear on the leaderboard.', 'ev-meta'));
        if (result.stats && event.kind !== 'live') {
          const {batting, bowling} = result.stats;
          box.append(element('h3', 'Your team stats'));
          if (!batting.length && !bowling.length) {
            box.append(element('p', 'Finish a match to record player statistics.', 'ev-meta'));
          }
          if (batting.length) box.append(dataTable(['Batter', 'Innings', 'Runs', 'High', 'Avg', 'SR'],
            batting.map(r => [r.name, r.innings, r.runs, r.high, r.average ?? '—', r.strike_rate ?? '—'])));
          if (bowling.length) box.append(dataTable(['Bowler', 'Innings', 'Wickets', 'Best', 'Economy'],
            bowling.map(r => [r.name, r.innings, r.wickets, r.best.join('/'), r.economy ?? '—'])));
        }
        trigger.hidden = true;
        const destination = box.querySelector('h3');
        destination.tabIndex = -1;
        destination.focus();
      } catch (error) {
        say(error.message, true);
      } finally {
        trigger.disabled = false;
      }
    });
    box.append(trigger);
    return box;
  }

  function scorecardButton(game, parent) {
    return button('Scorecard', async event => {
      const trigger = event.currentTarget;
      trigger.disabled = true;
      try {
        const {scorecard} = await request('/scorecard/' + game.id);
        const card = element('section');
        for (const innings of scorecard.innings) {
          card.append(element('h3', `${innings.bat_team} · ${innings.runs}/${innings.wickets} (${innings.overs})`),
            dataTable(['Batter', 'Runs', 'Balls', 'Dismissal'],
              innings.batting.map(b => [b.name, b.runs, b.balls, b.how_out])),
            dataTable(['Bowler', 'Overs', 'Runs', 'Wickets'],
              innings.bowling.map(b => [b.name, b.overs, b.runs, b.wickets])));
        }
        parent.append(card);
        trigger.hidden = true;
        const first = card.querySelector('h3');
        if (first) {
          first.tabIndex = -1;
          first.focus();
        }
      } catch (error) {
        say(error.message, true);
      } finally {
        trigger.disabled = false;
      }
    });
  }

  function rewards(event) {
    const box = element('section', null, 'ev-panel');
    box.append(element('h3', 'Rewards'));
    if (event.milestones.length) {
      box.append(element('p', `${event.total_stars} stars earned`, 'ev-meta'));
      for (const milestone of [...event.milestones].sort((a, b) => a.stars - b.stars)) {
        box.append(element('p', `${milestone.stars} stars · ${event.total_stars >= milestone.stars ? 'Unlocked' : 'Locked'}
          · Free ${assets(milestone.free || {}) || '—'} · Diamond ${assets(milestone.diamond || {}) || '—'}`, 'ev-meta'));
      }
    }
    if (event.rewards.some(item => item.status === 'claimable')) box.append(action('Claim all', {
      action: 'claim', event_id: event.id
    }));
    for (const item of event.rewards) {
      const mission = event.event_missions?.find(goal => item.source === 'mission:' + goal.id);
      const text = element('p', (mission ? mission.title + ' · ' : '') +
        `${assets(item.assets)} · ${title(item.status)} · ${title(item.tier)}`, 'ev-meta');
      if (item.receipt) text.append(` · Receipt #${item.receipt}`);
      if (item.status === 'claimable') {
        text.append(' · Claim by ', timeNode(item.expires_at, event.timezone));
        box.append(text, action('Claim reward', {action: 'claim', event_id: event.id, reward_id: item.id}));
      } else box.append(text);
    }
    if (!event.rewards.length) box.append(element('p', 'Any earned rewards will appear here.', 'ev-meta'));
    box.append(rewardsPreview(event));
    return box;
  }

  function liveAction(text, run) {
    return button(text, async e => {
      if (pending) return;
      const control = e.currentTarget;
      control.disabled = true;
      pending = true;
      try { say(''); await run(); } catch (error) { say(error.message, true); }
      finally { pending = false; control.disabled = false; }
    });
  }

  function lobbyEntry(box) {
    const field = element('label', 'Lobby code');
    const input = element('input');
    input.autocomplete = 'off';
    input.maxLength = 24;
    field.append(input);
    const form = element('details');
    const summary = element('summary', 'Join existing lobby');
    const publicRooms = element('div');
    form.append(summary, field, button('Open lobby', () => openLobby(input.value.trim())), publicRooms);
    form.addEventListener('toggle', async () => {
      if (!form.open) return;
      publicRooms.replaceChildren(element('p', 'Loading public lobbies…', 'ev-meta'));
      try {
        const {lobbies} = await request('/lobby', {action: 'list'});
        publicRooms.replaceChildren(...lobbies.map(room => button(room.name, () => openLobby(null, room.id))));
        if (!lobbies.length) publicRooms.append(element('p', 'No open public lobbies.', 'ev-meta'));
      } catch (error) {
        publicRooms.replaceChildren(element('p', error.message, 'ev-error'));
      }
    });
    box.append(form);
  }

  function competitionArena(fixture) {
    location.assign('/cricket?competition_fixture_id=' + fixture);
  }

  function detailsCard(name, target) {
    const detail = element('details', null, 'ev-panel');
    detail.append(element('summary', name));
    target.append(detail);
    return detail;
  }

  function focusHeading(heading) {
    heading.tabIndex = -1;
    heading.focus();
  }

  function statsSection(title, target) {
    const detail = element('details', null, 'ev-stat-section');
    detail.append(element('summary', title));
    target.append(detail);
    return detail;
  }

  function displayRows(rows) {
    return rows.map(row => row.map(value => value ?? '—'));
  }

  function scorecardContent(card) {
    const panel = element('div', null, 'ev-archive');
    const name = element('h3', `${card.home} v ${card.away}`);
    panel.append(name, element('p', card.result_text),
      element('p', 'Player of the Match · ' + (card.potm_name ?? '—'), 'ev-meta'));
    if (card.partial) panel.append(element('p', 'Some scorecard details are unavailable for this fixture.', 'ev-meta'));
    if (!card.innings.length) panel.append(element('p', 'Innings figures are unavailable.', 'ev-meta'));
    for (const innings of card.innings) {
      const body = statsSection(`${innings.label ? innings.label + ' · ' : ''}${innings.bat_team} · ${innings.runs}/${innings.wickets} (${innings.overs})`, panel);
      body.open = true;
      body.append(element('p', 'Extras · ' + (innings.extras ?? '—'), 'ev-meta'));
      for (const section of innings.sections) {
        const open = ['Batting', 'Bowling'].includes(section.title);
        const content = open ? body : statsSection(section.title, body);
        if (open) content.append(element('h4', section.title));
        content.append(section.rows.length
          ? dataTable(section.columns, displayRows(section.rows))
          : element('p', section.empty, 'ev-meta'));
      }
    }
    return panel;
  }

  function scorecardControl(event, fixtureId, target) {
    const trigger = liveAction('View Scorecard', async () => {
      const {scorecard} = await request(`/statistics/${event.id}/scorecard/${fixtureId}`);
      const panel = scorecardContent(scorecard);
      panel.prepend(button('Back to fixture', () => {
        panel.remove();
        trigger.hidden = false;
        trigger.focus();
      }));
      target.append(panel);
      trigger.hidden = true;
      focusHeading(panel.querySelector('h3'));
    });
    return trigger;
  }

  function statChoice(title, options, onchange) {
    const label = element('label', title);
    const select = element('select');
    select.setAttribute('aria-label', title);
    for (const [value, text] of options) {
      const option = element('option', text);
      option.value = value;
      select.append(option);
    }
    select.addEventListener('change', onchange);
    label.append(select);
    return [label, select];
  }

  function statisticsGrid(board, shown, sort, sortBy, open) {
    const grid = dataTable(board.columns, displayRows(shown.map(row => row.cells)));
    grid.classList.add('ev-stat-table');
    grid.querySelector('table').setAttribute('aria-label', board.label);
    Array.from(grid.querySelectorAll('th')).forEach((cell, index) => {
      const active = sort.index === index;
      if (active) cell.setAttribute('aria-sort', sort.direction === 1 ? 'ascending' : 'descending');
      cell.replaceChildren(button(board.columns[index] + (active ? (sort.direction === 1 ? ' ↑' : ' ↓') : ''),
        () => sortBy(index)));
    });
    Array.from(grid.querySelectorAll('tbody tr')).forEach((tr, index) => {
      const row = shown[index];
      const link = button(row.cells[1], () => open(row.player));
      link.setAttribute('aria-label', [row.cells[1], row.cells[2], row.version].filter(Boolean).join(' · '));
      tr.children[1].replaceChildren(link);
    });
    return grid;
  }

  function renderStatistics(event) {
    const box = detailsCard('Tournament Statistics', root);
    const status = element('p', '', 'ev-meta ev-stat-status');
    status.setAttribute('role', 'status');
    const workspace = element('div', null, 'ev-stat-workspace');
    const boardResults = element('div');
    const detail = element('div');
    box.append(status, workspace, detail);
    const endpoint = `/statistics/${event.id}`;
    const state = {page: 0, sort: {index: 0, direction: 1}, search: null, serial: 0};
    let category, team, stage, controller, data;

    function params() {
      return {category: category.value, team: team.value || null, stage: stage.value || null,
        controller: controller.value || null, search: state.search};
    }

    function returnToBoard() {
      detail.replaceChildren();
      workspace.hidden = false;
      focusHeading(boardResults.querySelector('h3') || box.querySelector('summary'));
    }

    async function openPlayer(player) {
      const serial = ++state.serial;
      status.textContent = 'Loading player statistics…';
      try {
        const {statistics: profile} = await request(endpoint, {...params(), player});
        if (serial !== state.serial || !box.isConnected) return;
        workspace.hidden = true;
        status.textContent = '';
        showProfile(profile);
      } catch (error) {
        if (serial === state.serial) status.textContent = error.message;
      }
    }

    function showProfile(profile, page = 0) {
      const name = element('h3', profile.name);
      const header = element('div', null, 'ev-stat-profile');
      header.append(name, element('p', [profile.team, profile.version ?? "—", `${profile.matches} matches`].join(' · '), 'ev-meta'));
      if (profile.image) {
        const image = element('img');
        image.alt = '';
        image.src = profile.image;
        image.addEventListener('error', () => image.remove());
        header.prepend(image);
      }
      detail.replaceChildren(button('Back to leaderboards', returnToBoard), header);
      for (const section of profile.sections) {
        const block = statsSection(section.title, detail);
        block.append(dataTable(['Statistic', 'Value'], displayRows(section.rows)));
      }
      const recent = statsSection('Recent Form', detail);
      recent.append(dataTable(profile.history_columns, displayRows(profile.history.slice(0, 5).map(row => row.cells))));
      const history = statsSection('Match-by-Match Performance', detail);
      history.open = page > 0;
      const games = profile.history.slice(page * 10, page * 10 + 10);
      const grid = dataTable([...profile.history_columns, 'Scorecard'], displayRows(games.map(row => [...row.cells, ''])));
      Array.from(grid.querySelectorAll('tbody tr')).forEach((row, index) => {
        const game = games[index];
        row.lastElementChild.append(liveAction('View Scorecard', async () => {
          const {scorecard} = await request(`${endpoint}/scorecard/${game.id}`);
          detail.replaceChildren(button('Back to player', () => showProfile(profile, page)), scorecardContent(scorecard));
          focusHeading(detail.querySelector('h3'));
        }));
      });
      history.append(grid);
      const controls = element('div', null, 'ev-actions');
      if (page) controls.append(button('Previous matches', () => showProfile(profile, page - 1)));
      if ((page + 1) * 10 < profile.history.length) controls.append(button('Next matches', () => showProfile(profile, page + 1)));
      history.append(controls);
      focusHeading(name);
    }

    function showBoard(refocus = null) {
      const {leaderboard: board} = data;
      const name = element('h3', board.label);
      boardResults.replaceChildren(name);
      const {index, direction} = state.sort;
      const compare = (left, right) => {
        const a = left.cells[index], b = right.cells[index];
        const aMissing = a == null || a === '—' || a === '–', bMissing = b == null || b === '—' || b === '–';
        if (aMissing || bMissing) return Number(aMissing) - Number(bMissing) || left.cells[0] - right.cells[0];
        const asNumber = value => Number(String(value).replace(/[*%]$/, ''));
        const x = asNumber(a), y = asNumber(b);
        const difference = Number.isFinite(x) && Number.isFinite(y)
          ? x - y : String(a).localeCompare(String(b), undefined, {numeric: true});
        return direction * difference || left.cells[0] - right.cells[0];
      };
      const entries = [...board.rows].sort(compare);
      const shown = state.page ? entries.slice(10, 25) : entries.slice(0, 10);
      if (shown.length) boardResults.append(statisticsGrid(board, shown, state.sort, next => {
        state.sort = {index: next, direction: index === next ? -direction : next <= 2 ? 1 : -1};
        state.page = 0;
        showBoard(next);
      }, openPlayer));
      else boardResults.append(element('p', 'No recorded players qualify for this board.', 'ev-meta'));
      if (entries.length > 10) boardResults.append(button(state.page ? 'Ranks 1–10' : 'Ranks 11–25', () => {
        state.page = 1 - state.page;
        showBoard();
        focusHeading(boardResults.querySelector('h3'));
      }));
      if (board.note) boardResults.append(element('p', board.note, 'ev-meta'));
      if (data.partial) boardResults.append(element('p', 'Some historical scorecard details are unavailable.', 'ev-meta'));
      if (state.search !== null) {
        boardResults.prepend(element('h3', 'Player search results'));
        const matches = element('ul', null, 'ev-stat-players');
        data.players.slice(0, 25).forEach(player => {
          const item = element('li');
          item.append(button([player.name, player.team, player.version].filter(Boolean).join(' · '), () => openPlayer(player.key)));
          matches.append(item);
        });
        boardResults.insertBefore(matches, name);
        if (!data.players.length) matches.replaceWith(element('p', 'No player matches this name and the selected filters.', 'ev-meta'));
        if (data.players.length > 25) matches.after(element('p', 'Refine the name to narrow the results.', 'ev-meta'));
      }
      if (refocus !== null) boardResults.querySelectorAll('th button')[refocus]?.focus();
    }

    async function refresh() {
      const serial = ++state.serial;
      status.textContent = 'Loading tournament figures…';
      boardResults.inert = true;
      boardResults.setAttribute('aria-busy', 'true');
      try {
        const {statistics} = await request(endpoint, params());
        if (serial !== state.serial || !box.isConnected) return;
        data = statistics;
        state.page = 0;
        state.sort = {index: 0, direction: 1};
        status.textContent = '';
        showBoard();
      } catch (error) {
        if (serial === state.serial) status.textContent = error.message;
      } finally {
        if (serial === state.serial) {
          boardResults.inert = false;
          boardResults.removeAttribute('aria-busy');
        }
      }
    }

    async function start() {
      status.textContent = 'Loading tournament figures…';
      try {
        const {statistics} = await request(endpoint);
        if (!box.isConnected) return;
        data = statistics;
        const categories = element('div', null, 'ev-actions ev-stat-groups');
        const [categoryLabel, categorySelect] = statChoice('Leaderboard', [], refresh);
        category = categorySelect;
        function showGroup(group, load = true) {
          category.replaceChildren(...group.categories.map(item => {
            const option = element('option', item.label);
            option.value = item.key;
            return option;
          }));
          Array.from(categories.children).forEach(control => control.setAttribute('aria-pressed',
            String(control.textContent === group.name)));
          if (load) refresh();
        }
        for (const group of data.groups) categories.append(button(group.name, () => showGroup(group)));
        showGroup(data.groups[0], false);
        const controls = element('div', null, 'ev-stat-filters');
        const [teamLabel, teamSelect] = statChoice('Team', [['', 'All teams'], ...data.teams.map(row => [row.key, row.name])], refresh);
        const [stageLabel, stageSelect] = statChoice('Stage', [['', 'All stages'], ['league', 'League stage'], ['playoff', 'Playoffs']], refresh);
        const [ownerLabel, ownerSelect] = statChoice('Management', [['', 'All managers'], ['human', 'Human-managed'], ['ai', 'AI-managed']], refresh);
        [team, stage, controller] = [teamSelect, stageSelect, ownerSelect];
        controls.append(categoryLabel, teamLabel, stageLabel, ownerLabel);
        const search = element('form', null, 'ev-stat-search');
        const label = element('label', 'Player name');
        const input = element('input');
        input.type = 'search';
        input.maxLength = 150;
        label.append(input);
        const submit = element('button', 'Search', 'hub-button');
        submit.type = 'submit';
        search.append(label, submit);
        search.addEventListener('submit', event => {
          event.preventDefault();
          state.search = input.value.trim() || null;
          refresh();
        });
        input.addEventListener('search', () => {
          if (!input.value && state.search !== null) { state.search = null; refresh(); }
        });
        workspace.replaceChildren(categories, controls, search, boardResults);
        status.textContent = '';
        showBoard();
      } catch (error) {
        status.textContent = error.message;
        workspace.replaceChildren(button('Retry', start));
      }
    }

    box.addEventListener('toggle', () => {
      if (box.open && !data && !workspace.childElementCount) start();
    });
  }

  function renderCompetition(event) {
    heading.textContent = event.name;
    const intro = element('section', null, 'ev-panel');
    intro.append(button('All events', () => load()), element('p', `${event.format} · ${event.fixture_count} fixtures · AI ${label(event.difficulty)}`));
    for (const [key, caption] of [['enroll_until', 'Enrollment closes '], ['close', 'Event closes ']]) {
      const line = element('p', caption, 'ev-meta');
      line.append(timeNode(event[key], event.timezone));
      intro.append(line);
    }
    const templates = {weekend: 'Weekend Championship', nations: 'Nations Cup', legends: 'Legends League',
      rivalry: 'Rivalry Cup', road_to_final: 'Road to the Final', mystery: 'Mystery Tournament',
      double_elimination: 'Double Elimination', survival_league: 'Survival League', champions: 'Champions League',
      underdog: 'Underdog Championship', dynasty: 'Franchise Dynasty', world_tour: 'World Tour'};
    if (event.template) intro.append(element('p', templates[event.template], 'ev-meta'));
    if (event.previous_edition) intro.append(element('p',
      `Previous edition · ${event.previous_edition.name}`, 'ev-meta'));
    if (event.description) intro.append(element('p', event.description));
    if (event.banner) {
      const banner = element('img', null, 'ev-banner');
      banner.src = event.banner; banner.alt = '';
      intro.append(banner);
    }
    root.append(intro);

    if (!event.joined) {
      if (event.entry_requirement) intro.append(element('p', `Entry · ${event.entry_requirement}`, 'ev-meta'));
      const confirmEntry = () => !Object.keys(event.entry_fee || {}).length ||
        window.confirm(`Confirm tournament entry · ${event.entry_requirement}?`);
      for (const reason of Object.values(event.mode_reasons || {})) {
        if (reason) intro.append(element('p', reason, 'ev-meta'));
      }
      if (event.participation_block) {
        const current = event.participation_block;
        intro.append(element('p', `Already participating in ${current.event} · ${current.team} · ${current.mode}`));
        intro.append(liveAction('Continue Current Event', () => load(current.event_id)));
        const squads = detailsCard('Browse squads', root);
        for (const team of event.teams) {
          const card = detailsCard(team.name, squads);
          for (const player of team.squad) card.append(element('p', `${player.name} · ${player.category} · ${player.rating}`));
        }
      } else if (event.registration_open) {
        if (event.places) intro.append(element('p', `${event.places.left} of ${event.places.limit} places left`, 'ev-meta'));
        for (const mode of event.modes) {
          const choices = detailsCard(mode === 'solo' ? 'Play solo' : 'Play with friends', root);
          choices.append(element('p', mode === 'solo' ? 'Pick your team. AI plays the other teams.'
            : 'Pick your team, then invite friends to take the others. AI plays any team nobody takes.', 'ev-meta'));
          let visibility;
          if (mode === 'multi' && event.lobby_v2) {
            const control = select([{value: 'private', text: 'Private · invite required'},
              {value: 'public', text: 'Public · listed in Events Hub'}], 'Lobby visibility');
            choices.append(control.field);
            visibility = control.control;
            if (event.lobby_visibility && event.lobby_visibility !== 'context') visibility.value = event.lobby_visibility;
          }
          if (event.template === 'mystery') {
            choices.append(element('p', 'Your franchise will be assigned and stays fixed through registration.'));
            choices.append(liveAction('Join with random franchise', async () => {
              if (!confirmEntry()) return;
              await request('/competitions/' + event.id, {action: 'create', mode, consent: true, visibility: visibility?.value});
              await load(event.id);
            }));
            continue;
          }
          for (const team of event.teams.filter(team => team.eligible)) {
            const card = detailsCard(team.name, choices);
            if (team.crest) {
              const crest = element('img');
              crest.src = team.crest; crest.alt = ''; crest.width = 42; crest.height = 42;
              card.append(crest);
            }
            card.append(element('p', [team.venue, team.ovr + ' OVR'].filter(Boolean).join(' · '), 'ev-meta'));
            for (const player of team.squad) card.append(element('p', `${player.name} · ${player.category} · ${player.rating}`, 'ev-meta'));
            card.append(liveAction('Confirm ' + team.name, async () => {
              if (!confirmEntry()) return;
              await request('/competitions/' + event.id, {action: 'create', mode, team: team.key, visibility: visibility?.value});
              await load(event.id);
            }));
          }
        }
      } else intro.append(element('p', event.join_reason || 'Enrollment is closed.'));
      lobbyEntry(root);
      if (event.calendar?.length) {
        const calendar = detailsCard(`Schedule · ${event.calendar.length} match${event.calendar.length === 1 ? '' : 'es'}`, root);
        for (const match of event.calendar) {
          const row = element('div', null, 'ev-row');
          const when = element('p', null, 'ev-meta');
          when.append(timeNode(match.opens_at, event.timezone), match.venue ? ' · ' + match.venue : '');
          row.append(element('h3', `${match.home} v ${match.away}`), when);
          if (match.real) row.append(element('p', 'In real life: ' + match.real + '. Can you change it?', 'ev-meta'));
          calendar.append(row);
        }
      }
      const objectives = detailsCard(`Tournament objectives · ${event.maximum} stars`, root);
      for (const obj of event.objectives) objectives.append(element('p', `${obj.title} ${obj.comparator || '≥'} ${obj.target} · ${obj.stars} ★`));
      renderRewardRoad(event, 0);
      return;
    }

    if (event.room.status === 'lobby') {
      mountLobby(event.room);
      return;
    }
    const panel = element('section', null, 'ev-panel');
    const team = event.teams.find(t => t.key === event.team);
    panel.append(element('h2', team.name),
      element('p', `${event.my_standing.points} points · NRR ${event.my_standing.nrr.toFixed(3)} · ${event.remaining} fixtures left`));
    if (event.form.length) panel.append(element('p', 'Recent form · ' + event.form.join(' '), 'ev-meta'));
    if (event.trophy) panel.append(element('p', '🏆 ' + event.trophy));
    if (event.history) {
      const {changed, same, real} = event.history;
      panel.append(element('p', `You against history · ${changed} changed · ${same} the same`, 'ev-status'));
      if (real.length) panel.append(element('p', 'Real series · ' + real.map(row => `${row.team} ${row.won}`).join(' · '), 'ev-meta'));
    }
    const scheduled = event.fixtures.filter(f => f.personal && !f.result);
    const next = scheduled.find(f => f.status === 'in_progress') || scheduled.find(f => f.can_start) || scheduled[0];
    if (next) renderFixture(panel, next, event, {next: true});
    root.append(panel);
    if (event.universe_analytics && typeof CompetitionUniverse !== 'undefined') {
      panel.append(button('Tournament Analytics', () => CompetitionUniverse.open('analytics',
        {source:'live', instance:event.room.id}, () => { navigate('events'); load(event.id); })));
    }
    const fixtures = detailsCard('Fixtures', root);
    for (const fixture of event.fixtures) renderFixture(fixtures, fixture, event);
    const board = detailsCard('Standings', root);
    board.append(dataTable(['#', 'Team', 'Manager', 'P', 'W', 'L', 'T', 'Pts', 'NRR'],
      event.standings.map((row, i) =>
        [i + 1, row.name, row.manager || '—', row.played, row.won, row.lost, row.tied, row.points, row.nrr.toFixed(3)])));
    if (event.tour_series?.length) {
      const tour = detailsCard('World Tour series', root);
      tour.append(dataTable(['Series', 'Country', 'Games', 'Result'], event.tour_series.map(series =>
        [series.series, series.country, series.games, series.winner_name || (series.complete ? 'Drawn' : 'Upcoming')])));
    }
    if (event.qualification?.length) {
      const qualifier = detailsCard('Playoff qualification', root);
      const estimate = event.qualification_estimate;
      const headers = ['Team', 'Status', 'Left', 'Max points'];
      if (estimate) headers.push('Estimated chance');
      qualifier.append(dataTable(headers, event.qualification.map(row => {
        const values = [row.name, row.status, row.remaining, row.max_points];
        const chance = estimate?.teams[row.team];
        if (estimate) values.push(chance ? `${chance.percent}% ±${chance.sample_margin} pp` : "—");
        return values;
      })));
      qualifier.append(element('p', 'Points bounds leave unresolved tiebreaks in contention.', 'ev-meta'));
      const scenario = event.qualification_scenario;
      if (scenario) qualifier.append(element('p',
        `Win all ${scenario.wins_needed_for_scenario} remaining league matches to finish on ${scenario.points} points. `
        + (scenario.guaranteed ? 'That guarantees qualification.' : 'Qualification can still depend on other results or tiebreakers.')));
      if (estimate) qualifier.append(element('p', `${estimate.model} ${estimate.samples} runs · ${date(estimate.calculated_at, event.timezone)}`, 'ev-meta'));
    }
    const squad = detailsCard(event.dressing_room ? 'Dressing Room' : 'Squad', root);
    for (const player of team.squad) squad.append(element('p', `${player.name} · ${player.category} · ${player.rating}`));
    if (event.dressing_room) {
      const room = event.dressing_room;
      squad.append(element('p', `Morale ${room.morale}/100 · Unity ${room.unity ?? '—'}`, 'ev-meta'));
      squad.append(element('p', `Reputation ${room.reputation ?? 0} · Fan support ${room.fan_support ?? 0}`, 'ev-meta'));
      squad.append(element('p', room.informational ? 'Form and workload are informational.' :
        'Solo fixtures use the published Dressing Room rating cap.', 'ev-meta'));
      squad.append(dataTable(['Player', 'Apps', 'Runs', 'SR', 'Wkts', 'Econ', 'Load'],
        room.players.map(p => [p.name, p.appearances, p.runs, p.strike_rate ?? '—', p.wickets, p.economy ?? '—', p.workload])));
    }
    const stars = detailsCard(`Objectives · ${event.stars.claimed}/${event.maximum} stars claimed`, root);
    stars.open = true;
    stars.append(element('p', `${event.stars.earned} earned · ${event.stars.unclaimed} ready to claim`));
    const claim = (text, action, id = {}) => liveAction(text, async () => {
      const result = await request('/competitions/' + event.id, {action, ...id});
      await load(event.id);
      if (result.wallet_receipts?.length) {
        const claimed = result.items || [];
        say(`Receipts ${result.wallet_receipts.join(', ')} · Wallet ${assets(result.balances)}`
          + (claimed.length ? ` · Items ${claimed.map(item => item.name).join(', ')}` : ''));
        if (claimed.some(item => item.kind === 'pack') && typeof navigate === 'function') {
          const pack = button('Open pack inventory', () => navigate('packs'));
          root.prepend(pack);
        }
      }
    });
    if (event.stars.unclaimed) stars.append(claim('Claim All Stars', 'claim_stars'));
    const states = {ready: 'Ready to claim', claimed: 'Claimed', expired: 'Expired', locked: 'Locked', in_progress: 'In progress'};
    for (const obj of event.stars.objectives) {
      stars.append(element('p', `${obj.title} · ${obj.measured}/${obj.target} · ${obj.stars} ★ · ${states[obj.status]}`));
      const progress = element('progress');
      progress.max = 1; progress.value = obj.progress; progress.setAttribute('aria-label', obj.title);
      stars.append(progress);
      if (obj.status === 'ready') stars.append(element('p', 'Claim by ' + date(obj.expires_at, event.timezone), 'ev-meta'),
        claim('Claim Star', 'claim_stars', {objective_id: obj.id}));
    }
    const road = renderRewardRoad(event, event.stars.claimed, claim);
    if (event.tier && !event.event_pass) road.append(element('p', `Reward tier: ${title(event.tier)} · fixed at first eligibility`, 'ev-meta'));
    if (event.rewards.some(r => r.status === 'claimable')) road.append(claim('Claim All Rewards', 'claim_rewards'));
    for (const reward of event.rewards.filter(row => !row.source?.startsWith('pass:'))) {
      const line = element('p', `${assets(reward.assets)} · ${title(reward.status)}`);
      road.append(line);
      if (reward.status === 'claimable') road.append(element('p', 'Claim by ' + date(reward.expires_at, event.timezone), 'ev-meta'),
        claim('Claim Reward', 'claim_rewards', {reward_id: reward.id}));
    }
    renderStatistics(event);
    const table = detailsCard(`${event.room.kind === 'solo' ? 'Solo' : 'Multiplayer'} leaderboard`, root);
    for (const row of event.leaderboard) table.append(element('p', `${row.rank}. ${row.name} · ${row.stars} ★`));
    renderCompetitionExtras(event);
  }

  function renderRewardRoad(event, claimed, claim) {
    const pass = event.event_pass;
    const road = detailsCard(pass ? 'Event Pass' : 'Reward road', root);
    if (pass) {
      road.append(element('p', `${pass.claimed} claimed stars · Claims close ${date(pass.expires_at, event.timezone)}`, 'ev-meta'),
        element('p', 'Diamond replaces Free at the time a milestone unlocks.', 'ev-meta'));
      if (pass.next_target !== null) {
        const progress = element('progress');
        progress.max = pass.next_target;
        progress.value = pass.claimed;
        progress.setAttribute('aria-label', `Next milestone at ${pass.next_target} stars`);
        road.append(element('p', `Next milestone ${pass.claimed}/${pass.next_target} stars`), progress);
      }
    }
    for (const row of (pass || event).milestones) {
      const status = row.state ? title(row.state) : row.stars <= claimed ? 'Unlocked' : 'Locked';
      const bundle = tier => [assets(row[tier] || {}), ...(row.item_preview?.[tier] || [])].filter(Boolean).join(' · ') || '—';
      const bundles = row.reward
        ? [title(row.reward.tier), assets(row.reward.assets), ...(row.reward.items || [])].filter(Boolean).join(' · ')
        : `Free ${bundle('free')} · Diamond ${bundle('diamond')}`;
      road.append(element('p', `${row.stars} ★ · ${status} · ${bundles}${row.bonus ? ' · Optional' : ''}`));
      if (row.state === 'claimable' && claim) {
        road.append(element('p', 'Claim by ' + date(row.reward.expires_at, event.timezone), 'ev-meta'),
          claim('Claim Reward', 'claim_rewards', {reward_id: row.reward.id}));
      }
    }
    return road;
  }

  function renderCompetitionExtras(event) {
    if (event.ai_managers?.length) {
      const people = detailsCard('AI managers', root);
      for (const person of event.ai_managers) {
        const summary = element('article');
        summary.append(element('h3', `${person.team} · ${person.name}`), element('p', person.summary));
        if (person.recorded_overs) {
          for (const phase of ['batting', 'bowling']) {
            const approaches = Object.entries(person[phase] || {}).sort((left, right) => right[1] - left[1]);
            if (approaches.length) {
              const count = approaches.reduce((total, entry) => total + entry[1], 0);
              summary.append(element('p', `${phase === 'batting' ? 'Batting' : 'Bowling'} · ${count} overs · ${approaches.map(([name, times]) => `${name} ${times}`).join(', ')}`, 'ev-meta'));
            }
          }
        }
        people.append(summary);
      }
    }
    if (event.news) {
      const news = detailsCard('Tournament News', root);
      const content = element('div');
      news.append(content);
      async function renderPage(feed, page) {
        content.replaceChildren();
        for (const story of feed.items) {
          const article = element('article');
          article.append(element('h3', story.title), element('p', story.summary),
            timeNode(story.recorded_at, event.timezone));
          const fixture = event.fixtures.find(row => row.id === story.fixture_id && row.result?.kind === 'completed');
          if (fixture) article.append(scorecardControl(event, fixture.id, article));
          content.append(article);
        }
        if (!feed.items.length) content.append(element('p', 'Match reports appear once fixtures settle.'));
        const actions = element('div', null, 'ev-actions');
        async function turn(next) {
          const response = await request('/' + event.id, {news_page: next});
          renderPage(response.competition.news, next);
        }
        if (page > 0) actions.append(liveAction('Previous reports', () => turn(page - 1)));
        if (feed.has_more) actions.append(liveAction('More reports', () => turn(page + 1)));
        content.append(actions);
      }
      renderPage(event.news, 0);
    }
    if (event.honour_board) {
      const board = detailsCard('Honour Board', root);
      const honour = event.honour_board;
      const names = {runs: 'Orange Cap', wickets: 'Purple Cap', high_score: 'Highest score',
        figures: 'Best figures', strike_rate: 'Strike rate', economy: 'Economy',
        fours: 'Most fours', sixes: 'Most sixes', fifties: 'Most fifties', centuries: 'Most centuries', player_of_tournament: 'Player of the Tournament',
        player_of_final: 'Player of the Final', winning_captain: 'Winning Captain', team_of_tournament: 'Team of the Tournament'};
      if (honour.champion_name) board.append(element('h3', `Champion · ${honour.champion_name}`));
      if (honour.runner_up) board.append(element('p', `Runner-up · ${honour.runner_up}`));
      if (honour.media_ready) board.append(liveAction('View award graphics', async () => {
        const {images} = await request('/honours/' + event.id);
        const gallery = element('section');
        for (const [key, data] of Object.entries(images)) {
          const panel = detailsCard(key === 'champion' ? 'Championship graphic' : names[key], gallery);
          const art = element('img');
          art.loading = 'lazy';
          art.style.maxWidth = '100%';
          art.alt = key === 'champion' ? 'Champion ' + honour.champion_name : names[key];
          art.src = 'data:image/png;base64,' + data;
          panel.append(art);
        }
        board.append(gallery);
      }));
      if (!Object.keys(honour.awards).length) board.append(element('p', 'No finalized player awards yet.'));
      for (const [key, winners] of Object.entries(honour.awards)) {
        for (const winner of winners) board.append(element('p', `${names[key]} · ${winner.name} (${winner.team}) · ${[].concat(winner.value).join('/')}`));
      }
    }
    if (event.dynasty_history?.length) {
      const editions = detailsCard('Franchise history', root);
      for (const row of event.dynasty_history) editions.append(element('p',
        `${row.event} · ${row.wins}/${row.played} wins${row.title ? ' · Champion' : ''}`));
    }
    if (event.trophies?.length) {
      const trophies = detailsCard('Trophy cabinet', root);
      for (const trophy of event.trophies) trophies.append(element('p', `${trophy.event} · ${trophy.team} · ${title(trophy.mode)} ${trophy.format}`));
    }
    if (event.manager) {
      const manager = detailsCard('Manager Profile', root);
      manager.append(element('p', `${event.manager.rank} · ${event.manager.xp} Manager XP`));
      if (event.manager.next_xp !== null) manager.append(element('p', `Next rank at ${event.manager.next_xp} XP`, 'ev-meta'));
      for (const mode of event.manager.modes) manager.append(element('p',
        `${title(mode.mode)} ${mode.format} · ${mode.wins}W ${mode.losses}L ${mode.ties}T · ${mode.titles} titles`));
      for (const rating of event.manager.ratings) manager.append(element('p',
        `${rating.format} PvP ${rating.strength_band} · ${rating.rating} · ${rating.games} matches${rating.provisional ? ' · Provisional' : ''}`));
    }
  }

  function renderFixture(box, fixture, event, {next = false} = {}) {
    const panel = element('article', null, 'ev-row');
    const side = (name, key) => {
      const manager = fixture.managers?.[key];
      return (name || 'Qualifier') + (manager === undefined ? '' : ` (${manager || 'Bot'})`);
    };
    panel.append(element('h3', `Round ${fixture.round} · ${side(fixture.home, fixture.home_key)} vs ${side(fixture.away, fixture.away_key)}`));
    if (fixture.command) panel.append(element('code', fixture.command));
    panel.append(element('p', fixture.result?.winner ? fixture.result.winner + ' won' : title(fixture.status), 'ev-meta'));
    if (fixture.venue) panel.append(element('p', '🏟 ' + fixture.venue, 'ev-meta'));
    if (fixture.real) panel.append(element('p', `In real life: ${fixture.real}` +
      (fixture.changed === undefined ? '' : fixture.changed ? ' · You changed history!' : ' · Same as real life'),
    fixture.changed ? 'ev-status' : 'ev-meta'));
    if (!fixture.result) panel.append(element('p',
      `Opens ${date(fixture.opens_at, event.timezone)} · Deadline ${date(fixture.deadline, event.timezone)}`, 'ev-meta'));
    if (fixture.personal && fixture.status === 'in_progress') {
      panel.append(button('Resume Match', () => competitionArena(fixture.id)));
    } else if (fixture.can_start) {
      mountCompetitionSetup(detailsCard(next ? 'Play Next Fixture' : 'Match setup', panel), fixture.id, event);
    } else if (fixture.result?.kind === 'completed') {
      panel.append(scorecardControl(event, fixture.id, panel));
    }
    box.append(panel);
  }

  function mountCompetitionSetup(box, fixture, event) {
    const epoch = screenEpoch;
    const menu = element('div');
    box.append(menu);
    let timer;
    let inFlight;
    let version;
    let captainMenu = false;
    let current;

    function stopPolling() {
      clearInterval(timer);
      fixturePolls.delete(timer);
      timer = null;
    }

    async function refresh(update = {}) {
      if (inFlight && update.action) await inFlight.catch(() => {});
      if (inFlight || epoch !== screenEpoch || !box.open) return;
      const loadSetup = request('/fixture/' + fixture, update);
      inFlight = loadSetup;
      try {
        const {setup} = await loadSetup;
        if (epoch !== screenEpoch || !box.open) return;
        if (setup.status === 'in_progress') {
          stopPolling();
          competitionArena(fixture);
          return;
        }
        if (setup.result) {
          stopPolling();
          if (setup.result === 'completed') {
            const {scorecard} = await request(`/statistics/${event.id}/scorecard/${fixture}`);
            if (epoch === screenEpoch && box.open) menu.replaceChildren(scorecardContent(scorecard));
            return;
          }
        }
        if (version !== setup.version || update.action) {
          version = setup.version;
          current = setup;
          drawCompetitionSetup(menu, current, context);
        }
      } finally { inFlight = null; }
    }

    const context = {
      get captainMenu() { return captainMenu; },
      chooseCaptain: () => { captainMenu = !captainMenu; drawCompetitionSetup(menu, current, context); },
      update: (action, value, revision) => { captainMenu = false; return refresh({action, value, version: revision}); }
    };
    box.addEventListener('toggle', () => {
      stopPolling();
      if (!box.open) return;
      timer = setInterval(() => {
        if (epoch !== screenEpoch || !box.isConnected) return stopPolling();
        if (!document.hidden && !pending) refresh().catch(() => {});
      }, 2500);
      fixturePolls.add(timer);
      refresh({action: 'open'}).catch(error => say(error.message, true));
    });
  }

  function drawCompetitionSetup(menu, setup, context) {
    menu.replaceChildren(
      element('h4', setup.tournament),
      element('p', `Match ${setup.match_number} · Round ${setup.round} · ${setup.format}`, 'ev-meta'),
      element('p', setup.sides.map(side => `${side.name} ${side.manager}`).join(' vs ')),
      element('p', [setup.venue || 'Neutral Venue', setup.pitch, setup.weather || 'Default weather',
        'Deadline ' + date(setup.deadline, setup.timezone)].join(' · '), 'ev-meta'));
    if (setup.result) {
      menu.append(element('p', title(setup.result)));
      return;
    }
    for (const side of setup.sides) menu.append(element('p',
      `${side.name} · ${side.confirmed ? 'XI confirmed' : side.ready ? 'Ready' : 'Awaiting acceptance'}`, 'ev-meta'));
    if (setup.match_type === 'ciplbot') menu.append(element('p', `CIPLBOT · ${label(setup.difficulty)}`, 'ev-meta'));
    if (setup.ai_manager) menu.append(element('p', `${setup.ai_manager.name} · ${setup.ai_manager.summary}`, 'ev-meta'));
    const controls = element('div', null, 'ev-actions');
    const op = (text, action, value) => liveAction(text, () => context.update(action, value, setup.version));
    if (!setup.ready) controls.append(op(setup.manager_count === 2 ? 'Accept match' : 'Ready', 'ready'));
    else if (!setup.all_ready) controls.append(element('p', 'Waiting for the other captain.'));
    else if (!setup.toss && setup.can_call) controls.append(op('Heads', 'coin', 'heads'), op('Tails', 'coin', 'tails'));
    else if (!setup.toss) controls.append(element('p', 'Waiting for the toss call.'));
    else if (!setup.toss.decision && setup.won_toss) controls.append(op('Bat First', 'elect', 'bat'), op('Bowl First', 'elect', 'bowl'));
    else if (!setup.toss.decision) controls.append(element('p', 'Waiting for the toss winner.'));
    else if (!setup.confirmed_xi && setup.xi_open === false) {
      menu.append(element('p', `${setup.toss_winner_name} won the toss and elected to ${setup.toss.decision} first.`));
      controls.append(op(`Select ${setup.team.name} XI`, 'select'));
    }
    else if (!setup.confirmed_xi) {
      menu.append(element('p', `Coin: ${setup.toss.coin} · Toss winner chose to ${setup.toss.decision}.`));
      controls.append(op(setup.fixed_xi ? 'Confirm XI' : 'Use suggested XI', 'default'));
      if (!setup.fixed_xi) {
        const squad = element('div', null, 'ev-xi-picks');
        const selected = setup.draft_xi;
        for (const [i, card] of setup.team.squad.entries()) {
          const pick = op(`${i + 1}. ${card.name}`, 'toggle', card.roster_id);
          pick.setAttribute('aria-pressed', String(selected.includes(card.roster_id)));
          squad.append(pick);
        }
        menu.append(element('p', 'Selection order becomes batting order.'), squad,
          element('p', selected.map(id => setup.team.squad.find(p => p.roster_id === id).name).join(' → ')));
        if (selected.length === 11) controls.append(op('Confirm XI', 'confirm'));
        if (selected.length) controls.append(op('Clear', 'clear'));
      }
    } else if (setup.all_confirmed) controls.append(op('Start Match', 'start'));
    else controls.append(element('p', 'Waiting for the other Playing XI.'));
    if (setup.confirmed_xi) {
      const players = setup.confirmed_xi.map(id => setup.team.squad.find(card => card.roster_id === id));
      const lineup = element('ol');
      for (const player of players) lineup.append(element('li',
        player.name + (player.roster_id === setup.captain ? ' (C)' : '')));
      menu.append(lineup);
      controls.append(liveAction(context.captainMenu ? 'Close captain selection' : 'Choose captain', context.chooseCaptain));
      if (context.captainMenu) for (const player of players) controls.append(op(player.name, 'captain', player.roster_id));
      if (!setup.fixed_xi) controls.append(op('Edit XI', 'edit'));
    }
    menu.append(controls);
  }

  async function openLobby(invite, roomId = null) {
    try {
      const {lobby} = await request('/lobby', {invite, room_id: roomId});
      stop();
      activeEvent = lobby.event_id;
      root.replaceChildren(button('All events', () => load()));
      heading.textContent = lobby.name;
      say('');
      mountLobby(lobby, invite);
    } catch (error) { say(error.message, true); }
  }

  function invitation(lobby) {
    const mine = lobby.teams.find(team => team.key === lobby.my_team);
    const free = lobby.teams.filter(team => !team.owner);
    if (!mine || !free.length) return `Play ${lobby.name} with me`;
    return `I am ${mine.name} in ${lobby.name}. ` + (free.length === 1
      ? `Take ${free[0].name} and play me!` : 'Pick your team and play me!');
  }

  function mountLobby(initial, invite = null) {
    let lobby = initial;
    const panel = element('section', null, 'ev-panel');
    root.append(panel);
    const route = () => ({room_id: lobby.id, invite: invite || lobby.invite});
    let timerLabel;
    async function refresh() {
      const response = await request('/lobby', route());
      if (lobby.version !== response.lobby.version || lobby.can_join !== response.lobby.can_join) {
        lobby = response.lobby;
        draw();
      }
    }
    function draw() {
      panel.replaceChildren(element('h2', 'Multiplayer lobby'));
      if (lobby.status !== 'lobby') {
        clearInterval(countdown);
        panel.append(element('p', title(lobby.status)));
        if (lobby.my_team) panel.append(button('Open tournament', () => load(lobby.event_id)));
        return;
      }
      const filling = lobby.ai_fill === false ? 'All franchises need human managers' : `${lobby.ai_count} AI managers if started now`;
      timerLabel = element('p', `${filling} · ${duration(lobby.join_until)}`);
      panel.append(timerLabel, timeNode(lobby.join_until, lobby.timezone));
      if (lobby.entry_requirement) panel.append(element('p', `Entry · ${lobby.entry_requirement}`, 'ev-meta'));
      const entryConfirmation = !lobby.my_team && Object.keys(lobby.entry_fee || {}).length
        ? `Confirm tournament entry · ${lobby.entry_requirement}?` : '';
      const humans = lobby.teams.filter(team => team.owner).length;
      if (lobby.maximum != null) panel.append(element('p', `${humans}/${lobby.maximum} human managers`, 'ev-meta'));
      const hasSeat = lobby.maximum == null || humans < lobby.maximum;
      const features = lobby.features;
      if (features?.ready) panel.append(element('p',
        `${title(features.visibility)} · ${features.ready_count} ready${features.host ? ' · Host ' + features.host : ''}`, 'ev-meta'));
      if (lobby.invite) {
        panel.append(element('p', 'Lobby code ' + lobby.invite));
        if (navigator.clipboard) panel.append(button('Copy code', () => navigator.clipboard.writeText(lobby.invite)));
        if (navigator.share) panel.append(button('Invite Players', () => navigator.share(lobby.invite_url ? {url: lobby.invite_url, title: lobby.name, text: invitation(lobby)} : {text: 'Join my CCM26 Live Event with lobby code ' + lobby.invite})));
        else if (lobby.invite_url && navigator.clipboard) panel.append(button('Copy invitation link', () => navigator.clipboard.writeText(lobby.invite_url)));
      }
      const op = (text, action, team, confirm = false, consent = false) => liveAction(text, async () => {
        if (confirm && !window.confirm(confirm)) return;
        try {
          const result = await request('/lobby', {...route(), action, team, version: lobby.version,
                                                  confirmed: Boolean(confirm), consent});
          lobby = result.lobby;
        } catch (error) {
          if (error.conflict) await refresh();
          throw error;
        }
        if (lobby.status === 'running' && lobby.my_team) await load(lobby.event_id);
        else draw();
      });
      for (const team of lobby.teams) {
        const row = element('p', `${team.name} · ${team.owner || 'Open'}${team.ready ? ' · Ready' : ''}`);
        if (lobby.can_join && (hasSeat || lobby.my_team) && !team.owner && !features?.mystery) {
          row.append(op('Claim seat', 'claim', team.key, entryConfirmation));
        }
        panel.append(row);
      }
      if (lobby.can_join && hasSeat && !lobby.my_team && features?.mystery) {
        panel.append(op('Join with random franchise', 'claim', null,
          entryConfirmation || 'Accept a randomly assigned franchise for this tournament?', true));
      }
      if (lobby.can_join && lobby.my_team && features?.ready) {
        const mine = lobby.teams.find(team => team.key === lobby.my_team);
        panel.append(op(mine.ready ? 'Cancel ready' : 'Mark ready', mine.ready ? 'unready' : 'ready'));
        if (features.transfer_pending) panel.append(op('Accept host role', 'accept_host'));
        if (lobby.is_host) {
          const candidates = lobby.teams.filter(team => team.owner && team.key !== lobby.my_team);
          for (const team of candidates) panel.append(op(`Offer host role to ${team.owner}`, 'offer_host', team.key));
        }
      }
      if (lobby.can_join && lobby.my_team && !lobby.is_host && !features?.mystery) panel.append(op('Release my team', 'release'));
      if (lobby.is_host) {
        if (lobby.can_join && lobby.early_start && humans >= lobby.minimum && (lobby.ai_fill !== false || lobby.ai_count === 0)) {
          panel.append(op('Start Tournament', 'start', null, `Start with ${lobby.ai_count} AI managers?`));
        }
        panel.append(op('Close lobby', 'cancel', null, 'Close registration and release all seats?'));
      }
    }
    draw();
    const epoch = screenEpoch;
    let nextPoll = Date.now() + 6000;
    let delay = 6000;
    countdown = setInterval(async () => {
      if (epoch !== screenEpoch || lobby.status !== 'lobby') return;
      timerLabel.textContent = `${lobby.ai_count} AI managers if started now · ${duration(lobby.join_until)}`;
      if (pending || Date.now() < nextPoll) return;
      nextPoll = Infinity;
      try {
        await refresh();
        delay = 6000;
      } catch (error) {
        say(error.message, true);
        delay = Math.min(60000, delay * 2);
      } finally {
        nextPoll = Date.now() + delay;
      }
    }, 1000);
  }

  function stop() {
    ++screenEpoch;
    clearInterval(countdown);
    countdown = null;
    for (const timer of fixturePolls) clearInterval(timer);
    fixturePolls.clear();
    activeEvent = null;
  }

  return {open: load, openLobby, openFixture: competitionArena, stop};
})();

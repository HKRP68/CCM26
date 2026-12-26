(() => {
  const form = document.getElementById('quick-tour');
  if (!form) return;
  const find = selector => form.querySelector(selector);
  const {league, mode, format, schedule, difficulty, event_missions} = form.elements;
  const status = find('[role=status]');
  const setup = find('[data-setup]');
  const upload = find('[type=file]');
  const save = find('[type=submit]');
  let teams = [], snapshot, revision = 0, reading = 0;
  // Lets a save whose answer was lost be retried without making a second draft.
  const submission = Array.from(crypto.getRandomValues(new Uint8Array(12)), n => n.toString(16).padStart(2, '0')).join('');
  form.hidden = false;

  async function send(action) {
    const body = new FormData(form);
    body.set('action', action);
    if (action === 'teams' || mode.value !== 'json') body.delete('schedule');
    if (action === 'teams') body.delete('event_missions');
    if (action === 'draft') {
      body.set('snapshot', snapshot);
      body.set('submission', submission);
      teams.forEach(team => body.append('order', team.key));
    }
    const response = await fetch(form.action, {method: 'POST', body});
    if (!response.headers.get('content-type')?.includes('application/json'))
      throw Error('Could not reach Event Studio. Reload and check your session.');
    const data = await response.json();
    if (!response.ok) throw Error(data.error || 'Check the tour settings.');
    return data;
  }

  function summarize() {
    const custom = mode.value === 'json';
    find('[data-custom]').hidden = !custom;
    schedule.required = custom;
    schedule.disabled = !custom;
    let count = teams.length * (teams.length - 1) / (mode.value === 'double' ? 1 : 2);
    if (custom) {
      try { const data = JSON.parse(schedule.value), rows = Array.isArray(data) ? data : data.matches; count = Array.isArray(rows) ? rows.length : 0; } catch { count = 0; }
    }
    const targets = format.value === 'ODI' ? {easy:[220,4], medium:[275,7], hard:[330,12]} :
      {easy:[140,4], medium:[170,7], hard:[200,12]};
    const [runs, sixes] = targets[difficulty.value];
    const goals = runs + ' runs (or chase target), ' + sixes + ' sixes';
    find('[data-summary]').textContent = (count ? count + (count === 1 ? ' match · ' : ' matches · ') : '') + 'Default goals — win, ' + goals;
  }

  function draw() {
    const list = find('[data-teams]');
    list.replaceChildren();
    teams.forEach(({name, count}, i) => {
      const row = document.createElement('div');
      row.className = 'studio-toolbar';
      row.textContent = 'Team ' + (i + 1) + ' · ' + name + ' (' + count + ' players)';
      for (const delta of [-1, 1]) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'btn btn-ghost btn-sm';
        button.textContent = delta < 0 ? '↑' : '↓';
        button.setAttribute('aria-label', 'Move ' + name + (delta < 0 ? ' up' : ' down'));
        button.disabled = !teams[i + delta] || Boolean(mode.value === 'json' && (schedule.value.trim() || schedule.readOnly) || event_missions.value.trim());
        button.onclick = () => {
          teams.splice(i + delta, 0, ...teams.splice(i, 1));
          draw();
        };
        row.append(button);
      }
      list.append(row);
    });
    summarize();
  }

  async function loadTeams() {
    const current = ++revision;
    reading++;
    setup.hidden = true;
    upload.value = schedule.value = event_missions.value = status.textContent = '';
    schedule.readOnly = save.disabled = false;
    find('[data-reload]').hidden = !league.value;
    if (!league.value) return;
    status.textContent = 'Loading teams and squads…';
    try {
      const data = await send('teams');
      if (current !== revision) return;
      ({teams, snapshot} = data);
      draw();
      setup.hidden = false;
      status.textContent = '';
    } catch (error) {
      if (current === revision) status.textContent = error.message;
    }
  }
  league.onchange = find('[data-reload]').onclick = loadTeams;
  mode.onchange = schedule.oninput = draw;
  format.onchange = difficulty.onchange = summarize;
  event_missions.oninput = draw;
  upload.onchange = async () => {
    const file = upload.files[0];
    if (!file) return;
    const current = ++reading;
    schedule.value = status.textContent = '';
    schedule.readOnly = save.disabled = true;
    draw();
    try {
      if (file.size > 300000) throw Error('Choose a JSON file under 300 KB.');
      const raw = await file.text();
      if (current === reading) schedule.value = raw;
    } catch (error) {
      if (current === reading) status.textContent = error.message;
    } finally {
      if (current === reading) {
        schedule.readOnly = save.disabled = false;
        upload.value = '';
        draw();
      }
    }
  };
  find('[data-template]').onclick = () => {
    const today = new Date(Date.now() + 330 * 60000); // IST calendar, independent of browser timezone.
    const rows = teams.slice(1).map((_, i) => {
      const day = new Date(today.getTime() + (i + 1) * 86400000).toISOString().slice(0, 10);
      return {match: i + 1, home: 1, away: i + 2, start: day + ' 18:00', end: day + ' 21:00', objectives: ['win','batter_runs:50','bowler_wickets:2']};
    });
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob([JSON.stringify(rows, null, 2)], {type:'application/json'}));
    link.download = 'tour-schedule.json';
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  };
  form.onsubmit = async event => {
    event.preventDefault();
    if (setup.hidden || save.disabled) return;
    status.textContent = 'Checking schedule…';
    const result = send('draft');
    form.inert = true;
    try {
      location.assign((await result).url);
    } catch (error) {
      form.inert = false;
      status.textContent = error.message;
    }
  };
  if (league.value) loadTeams();
})();

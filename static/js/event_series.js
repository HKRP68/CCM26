/* Real Series: choose a league, paste the schedule, check it, create the event. */
(() => {
  const form = document.getElementById('real-series');
  if (!form) return;
  const find = selector => form.querySelector(selector);
  const {league, schedule} = form.elements;
  const status = find('[role=status]');
  const result = find('[data-result]');
  const create = find('[data-create]');
  const box = find('[data-teams]');
  const submission = Array.from(crypto.getRandomValues(new Uint8Array(12)), n => n.toString(16).padStart(2, '0')).join('');
  let stage = 0;

  function node(tag, text) {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = text;
    return item;
  }

  async function send(action) {
    const body = new FormData(form);
    body.set('action', action);
    body.set('submission', submission);
    if (action === 'teams') body.delete('schedule');
    const response = await fetch(form.action, {method: 'POST', body});
    if (!response.headers.get('content-type')?.includes('application/json'))
      throw Error('Could not reach Event Studio. Reload the page and check that you are signed in.');
    const data = await response.json();
    if (!response.ok) throw Error(data.error || 'Check the schedule.');
    return data;
  }

  // Any edit makes the last check out of date.
  function reset() {
    stage++;
    create.hidden = result.hidden = true;
    status.textContent = '';
  }

  league.onchange = async () => {
    reset();
    box.hidden = true;
    if (!league.value) return;
    const current = stage;
    status.textContent = 'Loading teams…';
    try {
      const {teams} = await send('teams');
      if (current !== stage) return;
      const list = box.querySelector('div');
      list.replaceChildren(...teams.map((team, i) => {
        const label = node('label');
        label.className = 'inline';
        const tick = node('input');
        tick.type = 'checkbox'; tick.value = team.name; tick.checked = i < 2;
        label.append(tick, ` ${team.name}`);
        return label;
      }));
      box.hidden = false;
      status.textContent = '';
    } catch (error) {
      if (current === stage) status.textContent = error.message;
    }
  };

  find('[data-example]').onclick = () => {
    const teams = Array.from(box.querySelectorAll('input:checked'), tick => tick.value);
    if (teams.length < 2) { status.textContent = 'Tick at least two teams.'; return; }
    if (schedule.value.trim() && !confirm('Replace the schedule you have now?')) return;
    const pairs = [];
    for (let a = 0; a < teams.length; a++) for (let b = a + 1; b < teams.length; b++) pairs.push([teams[a], teams[b]]);
    if (teams.length === 2) pairs.push([teams[1], teams[0]], [teams[0], teams[1]]);
    const rows = pairs.map(([home, away], i) => {
      const day = new Date(Date.now() + 330 * 60000 + (3 + i * 2) * 86400000).toISOString().slice(0, 10);
      return '  ' + JSON.stringify({date: day, time: '19:30', home, away, stadium: 'Wankhede Stadium'});
    });
    schedule.value = '[\n' + rows.join(',\n') + '\n]';
    reset();
    status.textContent = 'Example written. Put in the real dates and stadiums, then check it.';
  };

  find('[type=file]').onchange = async event => {
    const file = event.target.files[0];
    if (!file) return;
    reset();
    if (file.size > 300000) { status.textContent = 'Choose a file under 300 KB.'; return; }
    schedule.value = await file.text();
    event.target.value = '';
  };

  form.addEventListener('input', event => { if (event.target.type !== 'file' && event.target.name !== 'name' && !box.contains(event.target)) reset(); });

  function show(data) {
    const scroll = node('div');
    scroll.className = 'studio-scroll';
    scroll.tabIndex = 0;
    const table = node('table');
    const winners = data.matches.some(match => match.winner);
    const head = table.createTHead().insertRow();
    for (const text of ['Match', 'Teams', 'Opens', 'Open until', 'Stadium', ...(winners ? ['In real life'] : [])]) head.append(node('th', text));
    const body = table.createTBody();
    for (const match of data.matches) {
      const row = body.insertRow();
      for (const text of [match.label, match.teams, match.opens, match.until,
        match.stadium + (match.given ? '' : ' (chosen for you)'), ...(winners ? [match.winner || '—'] : [])]) row.insertCell().textContent = text;
    }
    scroll.append(table);
    const count = data.matches.length;
    result.replaceChildren(node('p', `${data.teams.join(', ')} · ${count} match${count === 1 ? '' : 'es'}`), scroll);
    if (data.unknown_stadiums.length) result.append(node('p',
      `Not in your Stadium Data, so only the name is shown: ${data.unknown_stadiums.join(', ')}.`));
    if (data.switched_off) result.append(node('p', data.switched_off));
    result.hidden = create.hidden = false;
  }

  form.onsubmit = async event => {
    event.preventDefault();
    reset();
    const current = stage;
    status.textContent = 'Checking…';
    try {
      const data = await send('check');
      if (current !== stage) return;
      show(data);
      status.textContent = 'This schedule works.';
    } catch (error) {
      if (current === stage) status.textContent = error.message;
    }
  };

  create.onclick = async () => {
    if (!form.reportValidity()) return;
    create.disabled = true;
    status.textContent = 'Creating…';
    try {
      location.assign((await send('create')).url);
    } catch (error) {
      create.disabled = false;
      status.textContent = error.message;
    }
  };
})();

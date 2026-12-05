/* global echarts, escapeHtml */
let odiChart;
let odiChartLoad;
let odiSignature;
let odiCurrent;
let odiChartObserver;

function odiLoadCharts() {
  if (window.echarts) return Promise.resolve();
  if (!odiChartLoad) {
    odiChartLoad = new Promise((resolve, reject) => {
      const library = document.createElement('script');
      library.src = 'vendor/echarts-6.0.0.simple.min.js';
      library.onload = resolve;
      library.onerror = reject;
      document.head.appendChild(library);
    }).catch(error => {
      odiChartLoad = null;
      throw error;
    });
  }
  return odiChartLoad;
}

function odiSeries(data, metric) {
  const size = Math.max(...data.innings.map(inn => inn.overs.length), 0);
  let labels = Array.from({ length: size }, (_, i) => String(i + 1));
  const names = ['Innings 1', 'Innings 2'];
  let series;
  if (metric === 'projection') {
    const current = data.innings[data.currentInnings - 1].overs;
    const finish = Math.max(current.length, data.scheduledOvers);
    const p = data.projection;
    labels = Array.from({length: finish}, (_, i) => String(i + 1));
    const actual = current.map(row => row.total);
    const line = value => labels.map((_, i) => i === finish - 1 ? value
      : i === current.length - 1 ? actual.at(-1) : null);
    series = [{name: 'Score', type: 'line', data: actual},
      {name: 'Projection', type: 'line', connectNulls: true, data: line(p.total)},
      {name: 'Low', type: 'line', connectNulls: true, lineStyle: {type: 'dashed'}, data: line(p.low)},
      {name: 'High', type: 'line', connectNulls: true, lineStyle: {type: 'dashed'}, data: line(p.high)}];
  } else if (metric === 'chance') {
    labels = data.chance.map(row => String(row.over));
    series = [{ name: 'Chasing side', type: 'line', data: data.chance.map(row => row.chance) }];
  } else if (metric === 'five') {
    labels = Array.from({ length: Math.ceil(size / 5) }, (_, i) => `${i * 5 + 1}–${i * 5 + 5}`);
    series = data.innings.map((inn, i) => ({ name: names[i], type: 'bar', data: labels.map((_, j) =>
      inn.overs.slice(j * 5, j * 5 + 5).reduce((sum, over) => sum === null ? over.runs : sum + over.runs, null)) }));
  } else if (metric === 'partnerships') {
    const n = Math.max(...data.innings.map(inn => inn.partnerships.length));
    labels = Array.from({length: n}, (_, i) => String(i + 1));
    series = data.innings.map((inn, i) => ({ name: names[i], type: 'bar',
      data: inn.partnerships.map(row => ({ value: row[2], name: `${row[0]} & ${row[1]}` })) }));
  } else {
    const field = {worm: 'total', manhattan: 'runs', rates: 'rate', wickets: 'wickets'}[metric];
    const type = ['worm', 'rates'].includes(metric) ? 'line' : 'bar';
    series = data.innings.map((inn, i) => ({name: names[i], type, data: inn.overs.map(row => row[field])}));
    if (metric === 'rates' && data.innings[1].overs.length) {
      series.push({ name: 'Required', type: 'line', data: data.innings[1].overs.map(row => row.required) });
    }
  }
  return {labels, series};
}

function odiTable(title, label, groups) {
  return `<h3>${title}</h3>` + groups.map((group, i) => group.length
    ? `<p>Innings ${i + 1}</p><table><thead><tr><th>${label}</th><th>Balls</th><th>Runs</th><th>Wkts</th></tr></thead>
      <tbody>${group.map(row => `<tr>${row.map(cell => `<td>${escapeHtml(String(cell))}</td>`).join('')}</tr>`).join('')}</tbody></table>`
    : '').join('');
}

async function renderOdiAnalysis(state, force = false) {
  const mount = document.getElementById('odi-analysis');
  const data = state.approach?.odiAnalytics;
  mount.classList.toggle('hidden', !data);
  // The ODI charts replace the two equivalent charts in this tab.
  document.getElementById('arena-run-progression').parentElement.classList.toggle('hidden', !!data);
  document.getElementById('manhattan-chart-container').parentElement.classList.toggle('hidden', !!data);
  if (!data) return;
  odiCurrent = state;
  const metric = document.getElementById('odi-chart-metric');
  metric.onchange = () => renderOdiAnalysis(odiCurrent, true);
  const next = JSON.stringify([state.matchId, metric.value, data]);
  if (!force && next === odiSignature) return;
  odiSignature = next;
  const p = data.projection;
  const projected = p.win_probability === null
    ? `Projected total ${p.total} · likely range ${p.low}–${p.high}`
    : `Chase win chance ${Math.round(p.win_probability * 100)}%`;
  document.getElementById('odi-analysis-projection').textContent =
    `${projected} · ${p.remaining_wickets} expected wickets remaining to fall`;
  document.getElementById('odi-analysis-tables').innerHTML = [
    odiTable('Phase performance', 'Phase', data.innings.map(row => row.phases)),
    odiTable('Bowling spells', 'Bowler · overs', data.innings.map(row => row.bowlingSpells)),
    data.approachScope === 'hidden' ? '' : data.approachScope === 'own'
      ? odiTable('Your approaches', 'Approach', data.innings.map(row => row.approaches))
      : odiTable('Approach combinations', 'Batting / bowling', data.innings.map(row => row.approaches)),
  ].join('');
  const graph = document.getElementById('odi-analysis-chart');
  const empty = document.getElementById('odi-analysis-empty');
  const { labels, series } = odiSeries(data, metric.value);
  const hidden = labels.length === 0;
  graph.classList.toggle('hidden', hidden);
  empty.classList.toggle('hidden', !hidden);
  if (hidden) {
    odiChart?.clear();
    return;
  }
  try {
    await odiLoadCharts();
  } catch {
    graph.classList.add('hidden');
    empty.classList.remove('hidden');
    empty.textContent = 'The chart is unavailable. You can still view the over-by-over figures.';
    return;
  }
  if (odiSignature !== next) return;
  if (!odiChart) {
    odiChart = echarts.init(graph, null, {renderer: 'canvas'});
    if (typeof ResizeObserver === 'function') {
      odiChartObserver = new ResizeObserver(() => odiChart.resize());
      odiChartObserver.observe(graph);
    } else {
      window.addEventListener('resize', () => odiChart.resize());
    }
  }
  graph.setAttribute('aria-label', metric.selectedOptions[0].textContent);
  const colors = getComputedStyle(mount);
  const text = colors.color;
  odiChart.setOption({
    animation: false,
    color: ['#34a47c', '#5686e5', '#d09034'],
    textStyle: {color: text},
    legend: {textStyle: {color: text}, top: 0},
    grid: {left: 52, right: 12, top: 44, bottom: 36},
    tooltip: {trigger: 'axis', confine: true, renderMode: 'richText'},
    xAxis: {type: 'category', data: labels, axisLabel: {color: text}},
    yAxis: {type: 'value', ...(metric.value === 'chance' ? {min: 0, max: 100} : {}),
      axisLabel: {color: text}, splitLine: {lineStyle: {opacity: 0.22}}},
    series,
  }, {notMerge: true});
  odiChart.resize();
}

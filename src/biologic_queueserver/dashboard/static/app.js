'use strict';
const $ = id => document.getElementById(id);
let view = 'experiments', generation = 0, busy = false, timer;
let experiment = '', revision = null, experimentOffset = 0, runOffset = 0;
let run = '', runLoaded = '', rawGeneration = 0;
const config = {responsive: true, displaylogo: false};
const words = text => (text || '').replaceAll('_', ' ');
async function get(path, params = {}) {
  const response = await fetch(path + '?' + new URLSearchParams(params), {
    cache: 'no-store', signal: AbortSignal.timeout(20000),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}
function options(id, items, selected, label, value) {
  const select = $(id);
  select.replaceChildren();
  for (const item of items) {
    const option = document.createElement('option');
    option.value = value(item); option.textContent = label(item);
    option.selected = option.value === selected; select.appendChild(option);
  }
  if (selected && !items.some(item => value(item) === selected)) {
    const option = new Option(selected, selected, true, true); select.appendChild(option);
  }
}
function plot(id, figure) {
  $(id).hidden = !figure;
  if (!figure) { Plotly.purge($(id)); return Promise.resolve(); }
  // Plotly's region-menu relayouts are not retained by uirevision alone.
  const previous = $(id).layout;
  if (id === 'surface' && previous?.uirevision === figure.layout.uirevision) {
    for (const axis of ['xaxis', 'xaxis2', 'yaxis', 'yaxis2']) {
      figure.layout[axis] = {...figure.layout[axis],
        range: previous[axis].range.slice(), autorange: previous[axis].autorange};
    }
    const menu = previous.updatemenus[0];
    const label = menu.buttons[menu.active || 0]?.label;
    figure.layout.updatemenus[0].active = Math.max(0,
      figure.layout.updatemenus[0].buttons.findIndex(button => button.label === label));
  }
  return Plotly.react($(id), figure.data, figure.layout, config);
}
function rawFigure(payload, key) {
  return {data: payload.curves.map(curve => ({
    x: curve.potential, y: curve.current.map(y => y * 1e6), type: 'scatter',
    mode: 'lines', name: curve.name, connectgaps: false,
  })), layout: {template: 'plotly_white', height: 460, uirevision: key,
    xaxis: {title: {text: 'Potential (V)'}}, yaxis: {title: {text: 'Current (µA)'}}}};
}
function renderState(state) {
  $('progress').textContent = `${state.count} / ${state.requested} scans`;
  $('progress-bar').max = state.requested || 1; $('progress-bar').value = state.count;
  $('activity').textContent = words(state.status);
  const timestamp = new Date(state.updated_at * 1000).toLocaleString();
  $('freshness').textContent = state.freshness === 'unknown'
    ? `Activity unknown · last update ${timestamp}` : `${state.freshness} · ${timestamp}`;
  const trial = state.current_trial;
  $('current').textContent = trial
    ? `Scan ${trial.trial + 1} · ${words(trial.stage)} · ${JSON.stringify(trial.parameters)}`
    : (state.note || '');
  $('failure').textContent = state.error || '';
}
async function renderExperiment(data) {
  $('duration').textContent = data.rows.reduce((sum, row) => sum + (row.scan_seconds || 0), 0).toFixed(2) + ' s';
  $('phases').textContent = ['space-filling', 'adaptive'].map(
    phase => data.rows.filter(row => row.phase === phase).length).join(' / ');
  $('peak-heading').textContent = `Observed peaks (${data.peak_count})`;
  $('no-peaks').hidden = data.peak_count !== 0;
  $('configuration').textContent = JSON.stringify(data.config, null, 2);
  $('notes').textContent = data.notes;
  const updatingSurface = !data.response_surface && data.status === 'processing'
    && $('surface').layout?.uirevision === data.experiment_id;
  $('surface-status').textContent = data.response_surface
    ? `Model updated through scan ${data.response_surface.record_count}. Uncertainty is the latent current standard deviation (µA).`
    : (data.status === 'processing'
      ? `Updating the model with ${data.records.length} completed scan(s)…${updatingSurface ? ' Showing the previous model and its measured points until the update is ready.' : ''}`
      : data.records.length
      ? 'No model heatmap saved for these measurements. New experiments save a heatmap after each scan is processed.'
      : 'Waiting for the first processed measurement to learn the current surface.');
  const table = $('trials'); table.replaceChildren();
  const header = table.createTHead().insertRow();
  for (const column of data.columns) {
    const th = document.createElement('th'); th.textContent = words(column); header.appendChild(th);
  }
  const body = table.createTBody();
  for (const row of data.rows) {
    const tr = body.insertRow();
    for (const column of data.columns) {
      const cell = tr.insertCell(), value = row[column];
      if (column === 'run_uid' && value) {
        const link = document.createElement('a'); link.href = '#'; link.textContent = value.slice(0, 8);
        link.onclick = event => {
          event.preventDefault(); run = value; $('run-follow').checked = false;
          runLoaded = ''; switchView('runs');
        };
        cell.appendChild(link);
      } else cell.textContent = value == null ? 'not recorded'
        : (typeof value === 'number' && !Number.isInteger(value) ? Number(value.toPrecision(6)) : value);
    }
  }
  const scans = data.records.filter(record => record.run_uid);
  const previous = $('raw-scans').value;
  const selected = scans.some(record => record.run_uid === previous) ? previous : scans.at(-1)?.run_uid || '';
  options('raw-scans', scans, selected,
    record => `Scan ${record.trial + 1} · ${record.run_uid.slice(0, 8)} · ${record.phase || 'phase unavailable'}`,
    record => record.run_uid);
  $('load-raw').disabled = !scans.length;
  await Promise.all(['curves', 'overview', 'surface', 'peaks']
    .filter(id => id !== 'surface' || !updatingSurface)
    .map(id => plot(id, data.figures[id])));
}
async function refreshExperiments(token) {
  const list = await get('/api/experiments', {q: $('experiment-search').value, offset: experimentOffset});
  if (token !== generation) return;
  $('experiment-count').textContent = `${list.total} experiments`;
  $('experiment-newer').disabled = experimentOffset === 0;
  $('experiment-older').disabled = experimentOffset + 20 >= list.total;
  if (experimentOffset && experimentOffset >= list.total) { experimentOffset = 0; changed(); return; }
  const next = ($('follow').checked || !experiment) ? list.experiments[0]?.experiment_id || '' : experiment;
  if (next !== experiment) {
    experiment = next; revision = null; rawGeneration++;
    $('raw-curves').hidden = true; Plotly.purge($('raw-curves')); $('raw-message').textContent = '';
  }
  options('experiments', list.experiments, experiment,
    item => `${new Date(item.created_at * 1000).toLocaleString()} · ${item.experiment_id.slice(0, 8)} · ${words(item.status)} · ${item.count}/${item.requested}`,
    item => item.experiment_id);
  $('empty').hidden = !!experiment; $('experiment-content').hidden = !experiment;
  $('download').disabled = !experiment;
  if (experiment) {
    const state = await get('/api/state', {id: experiment});
    if (token !== generation) return;
    renderState(state);
    if (revision !== state.revision) {
      const data = await get('/api/experiment', {id: experiment});
      if (token !== generation) return;
      await renderExperiment(data);
      if (token !== generation) return;
      revision = data.revision;
    }
  }
  $('experiment-error').textContent = list.errors.map(item => `${item.experiment_id}: ${item.error}`).join('; ');
}
async function refreshRuns(token) {
  const list = await get('/api/runs', {q: $('run-search').value, offset: runOffset});
  if (token !== generation) return;
  $('run-count').textContent = `${list.total} CV runs`;
  $('run-newer').disabled = runOffset === 0; $('run-older').disabled = runOffset + 20 >= list.total;
  if (runOffset && runOffset >= list.total) { runOffset = 0; changed(); return; }
  if ($('run-follow').checked || !run) run = list.runs[0]?.uid || '';
  options('runs', list.runs, run, item => `${new Date(item.time * 1000).toLocaleString()} · ${item.label} · ${item.status}`, item => item.uid);
  const summary = list.runs.find(item => item.uid === run);
  const signature = JSON.stringify(summary || run);
  if (!run) {
    $('run-status').textContent = 'No matching CV runs.'; Plotly.purge($('run-plot'));
    $('run-details').textContent = ''; runLoaded = '';
  } else if (runLoaded !== signature) {
    const payload = await get('/api/curve', {uid: run});
    if (token !== generation) return;
    $('run-status').textContent = `${payload.status} · ${payload.reason || (payload.ready ? 'Full-resolution trajectory' : 'Waiting for buffered CV arrays')}`;
    $('run-details').textContent = `${payload.uid}\n${JSON.stringify(payload.parameters, null, 2)}`;
    await plot('run-plot', rawFigure(payload, payload.uid));
    if (payload.ready && payload.status !== 'running') runLoaded = signature;
  }
  $('run-error').textContent = '';
}
async function refresh() {
  if (busy) return;
  busy = true; const token = generation;
  try { if (view === 'experiments') await refreshExperiments(token); else await refreshRuns(token); }
  catch (error) {
    if (token === generation) $(view === 'experiments' ? 'experiment-error' : 'run-error').textContent = error.message;
  } finally { busy = false; clearTimeout(timer); timer = setTimeout(refresh, token === generation ? 1500 : 0); }
}
function changed() { generation++; clearTimeout(timer); refresh(); }
function switchView(next) {
  view = next;
  for (const key of ['experiments', 'runs']) {
    $(key + '-view').hidden = key !== view; $(key + '-tab').setAttribute('aria-pressed', String(key === view));
  }
  changed(); window.dispatchEvent(new Event('resize'));
}
$('experiments-tab').onclick = () => switchView('experiments');
window.addEventListener('follow-experiment', event => {
  experiment = event.detail || ''; revision = null; experimentOffset = 0;
  $('follow').checked = !experiment;
  rawGeneration++; $('raw-curves').hidden = true; $('raw-message').textContent = '';
  switchView('experiments');
});
$('download').onclick = () => {
  if (experiment) window.location.assign('/api/report?' + new URLSearchParams({id: experiment}));
};
$('runs-tab').onclick = () => switchView('runs');
$('experiments').onchange = () => {
  experiment = $('experiments').value; revision = null; $('follow').checked = false;
  rawGeneration++; $('raw-curves').hidden = true; $('raw-message').textContent = ''; changed();
};
$('follow').onchange = () => { if ($('follow').checked) experimentOffset = 0; changed(); };
$('experiment-search').oninput = () => { experimentOffset = 0; experiment = ''; revision = null; changed(); };
$('runs').onchange = () => { run = $('runs').value; $('run-follow').checked = false; runLoaded = ''; changed(); };
$('run-follow').onchange = () => { if ($('run-follow').checked) runOffset = 0; changed(); };
$('run-search').oninput = () => { runOffset = 0; run = ''; runLoaded = ''; changed(); };
for (const [prefix, newer] of [['experiment', true], ['experiment', false], ['run', true], ['run', false]]) {
  $(prefix + (newer ? '-newer' : '-older')).onclick = () => {
    if (prefix === 'experiment') {
      experimentOffset = Math.max(0, experimentOffset + (newer ? -20 : 20));
      experiment = ''; revision = null; $('follow').checked = false;
    } else {
      runOffset = Math.max(0, runOffset + (newer ? -20 : 20)); run = ''; runLoaded = ''; $('run-follow').checked = false;
    }
    changed();
  };
}
$('raw-scans').onchange = () => { rawGeneration++; $('raw-message').textContent = ''; $('raw-curves').hidden = true; };
$('load-raw').onclick = async () => {
  const token = ++rawGeneration, selectedExperiment = experiment, uid = $('raw-scans').value;
  if (!uid) return;
  $('raw-message').textContent = 'Loading full-resolution trajectory…';
  try {
    const payload = await get('/api/curve', {uid});
    if (token !== rawGeneration || selectedExperiment !== experiment) return;
    $('raw-message').textContent = payload.ready ? `${uid} · full-resolution trajectory` : payload.reason;
    await plot('raw-curves', rawFigure(payload, uid));
  } catch (error) {
    if (token === rawGeneration) $('raw-message').textContent = error.message;
  }
};
refresh();

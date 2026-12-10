'use strict';
(() => {
  const el = id => document.getElementById('control-' + id);
  let state, configured = false, polling = false, mutating = false, timer, pendingStart, pendingScan;
  const words = value => String(value || '').replaceAll('_', ' ');
  async function request(path, payload) {
    const response = await fetch('/api/control/' + path, {
      method: payload === undefined ? 'GET' : 'POST', cache: 'no-store',
      headers: {'Content-Type': 'application/json'},
      body: payload === undefined ? undefined : JSON.stringify(payload),
      signal: AbortSignal.timeout(16000),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    return data;
  }
  function configure(data) {
    for (const device of data.devices) {
      el('device').appendChild(new Option(device.label, device.id));
      document.getElementById('scan-device').appendChild(new Option(device.label, device.id));
    }
    for (const [name, spec] of Object.entries(data.cv_options)) {
      const label = document.createElement('label'), input = document.createElement('input');
      label.textContent = spec.label; input.name = name; input.type = 'number';
      input.min = spec.min; input.max = spec.max; input.value = spec.default;
      input.step = name === 'cycles' ? '1' : 'any'; input.required = true;
      label.appendChild(input); document.getElementById('scan-options').appendChild(label);
    }
    for (const [name, spec] of Object.entries(data.options)) {
      const label = document.createElement('label'), input = document.createElement('input');
      label.textContent = spec.label; input.name = name; input.type = 'number';
      input.min = spec.min; input.max = spec.max; input.value = spec.default;
      input.step = name === 'timeout' ? 'any' : '1'; input.required = true;
      label.appendChild(input); el('options').appendChild(label);
    }
    for (const [name, value] of Object.entries(data.fixed_settings)) {
      const term = document.createElement('dt'), description = document.createElement('dd');
      term.textContent = words(name); description.textContent = Array.isArray(value) ? value.join(' to ') : value;
      el('fixed').append(term, description);
    }
    configured = true;
  }
  function buttons() {
    for (const action of ['start', 'stop', 'open', 'close', 'resolve']) {
      el(action).disabled = mutating || !state?.actions[action];
    }
    el('fields').disabled = mutating || !configured || !!state?.operation &&
      ['starting', 'running', 'stopping', 'unknown'].includes(state.operation.status);
    el('view').disabled = !state?.operation?.snapshot_ready;
    el('resolve').hidden = !state?.actions.resolve;
    document.getElementById('scan-fields').disabled = mutating || !configured || !state?.actions.scan;
    document.getElementById('scan-submit').disabled = mutating || !state?.actions.scan;
  }
  function render(data) {
    state = data;
    if (!configured) configure(data);
    const queue = data.queue, op = data.operation;
    el('queue').textContent = queue.connected
      ? `QueueServer: ${words(queue.manager_state)} · environment ${queue.worker_environment_exists ? 'open' : 'closed'} · ${queue.items_in_queue ?? 0} queued`
      : `QueueServer unavailable: ${queue.error}`;
    if (op) {
      const device = data.devices.find(device => device.id === op.settings.device);
      el('operation').textContent = `${words(op.status)} · ${op.count} / ${op.requested} scans · ${device?.label || op.settings.device} · ${words(op.stage)} · ${op.experiment_id}`;
      el('message').textContent = op.error || (op.stop_requested && op.status === 'stopping'
        ? 'Stopping: waiting scans are cancelled; an acquiring scan will finish and be saved.' : '');
      if (pendingStart?.operation_id === op.operation_id) pendingStart = undefined;
    } else el('operation').textContent = 'No active experiment.';
    buttons();
  }
  async function refresh() {
    if (polling) return;
    polling = true;
    try { render(await request('status')); }
    catch (error) {
      state = undefined; buttons();
      el('queue').textContent = error.message;
    } finally {
      polling = false; clearTimeout(timer); timer = setTimeout(refresh, 2000);
    }
  }
  async function act(path, payload) {
    if (mutating) return;
    mutating = true; buttons(); el('error').textContent = '';
    try {
      await request(path, payload);
      if (path === 'start') {
        pendingStart = undefined;
        window.dispatchEvent(new CustomEvent('follow-experiment', {detail: ''}));
      }
    } catch (error) { el('error').textContent = error.message; }
    finally { mutating = false; buttons(); clearTimeout(timer); refresh(); }
  }
  el('form').addEventListener('submit', event => {
    event.preventDefault();
    if (!state?.actions.start || mutating) return;
    const fields = new FormData(el('form')), settings = {device: fields.get('device')};
    for (const name of Object.keys(state.options)) settings[name] = Number(fields.get(name));
    if (!pendingStart || JSON.stringify(pendingStart.settings) !== JSON.stringify(settings)) {
      pendingStart = {operation_id: crypto.randomUUID().replaceAll('-', ''), settings};
    }
    act('start', pendingStart);
  });
  document.getElementById('scan-form').addEventListener('submit', async event => {
    event.preventDefault();
    if (!state?.actions.scan || mutating) return;
    const fields = new FormData(event.currentTarget), settings = {device: fields.get('device')};
    for (const name of Object.keys(state.cv_options)) settings[name] = Number(fields.get(name));
    if (!pendingScan || JSON.stringify(pendingScan.settings) !== JSON.stringify(settings)) {
      pendingScan = {operation_id: crypto.randomUUID().replaceAll('-', ''), settings};
    }
    mutating = true; buttons();
    const message = document.getElementById('scan-message'), error = document.getElementById('scan-error');
    message.textContent = ''; error.textContent = '';
    try {
      await request('scan', pendingScan);
      pendingScan = undefined;
      message.textContent = 'CV scan submitted. Find its results in CV run history.';
    } catch (e) { error.textContent = e.message; }
    finally { mutating = false; buttons(); clearTimeout(timer); refresh(); }
  });
  for (const action of ['open', 'close']) el(action).onclick = () => act('environment/' + action, {});
  for (const action of ['stop', 'resolve']) el(action).onclick = () => {
    if (state?.operation) act(action, {operation_id: state.operation.operation_id});
  };
  el('view').onclick = () => {
    if (state?.operation) window.dispatchEvent(new CustomEvent('follow-experiment', {detail: state.operation.experiment_id}));
  };
  refresh();
})();

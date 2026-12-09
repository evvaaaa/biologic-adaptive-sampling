# Potentiostat simulator

The in-process `simulation_biologic` device is connected automatically when
the QueueServer worker environment opens. It requires no SECoP server or
hardware and is separate from the real `biologic` device.
See the [README quick-start](README.md#run-a-simulated-cv-scan) to run a scan.

Use `simulation_biologic.queue` as the detector argument to `biologic_cv` or
`biologic_techniques`. The simulator supports **CV only**: OCV, CA, CP, EIS,
and every other non-CV technique raise an error before acquisition starts.
Linked queues of CV items are supported; mixed-technique submissions fail
atomically. Unsupported settings and queue operations raise errors.

## Run a simulated CV scan

The test device, `simulation_biologic`, is always available without hardware
or a simulation environment variable. Start QueueServer using the setup above,
then submit a CV scan:

```bash
docker compose exec queueserver qserver queue add plan \
  '{"name":"biologic_cv","args":["simulation_biologic.queue"],"kwargs":{"initial_potential":0.1,"upper_vertex_potential":1,"lower_vertex_potential":-1,"final_potential":0.1,"scan_rate":0.1,"step_size":0.002}}'
docker compose exec queueserver qserver queue start
```

If `qserver` is installed on your host, the same commands work without
`docker compose exec queueserver`. Its default address is
`tcp://localhost:60615`; change `QSERVER_ZMQ_CONTROL_ADDRESS` for a different port.
Starting the queue also runs any previously queued items.

## Feature curves

There are ten features, each a single rounded Gaussian current peak. At the
reference scan rate of 0.1 V/s, the unweighted curve is:

```text
G_k(E) = amplitude_k * exp(-0.5 * ((E - peak_k) / width_k)**2)
```

| Feature | Anchor start (V) | Peak position (V) | Width, sigma (V) | Amplitude (microampere) |
| --- | --- | --- | --- | --- |
| 1 | -0.9 | -0.27 | 0.018 | 1.0 |
| 2 | -0.7 | -0.21 | 0.020 | 1.1 |
| 3 | -0.5 | -0.15 | 0.022 | 1.2 |
| 4 | -0.3 | -0.09 | 0.024 | 1.3 |
| 5 | -0.1 | -0.03 | 0.018 | 1.4 |
| 6 | 0.1 | 0.03 | 0.020 | 1.5 |
| 7 | 0.3 | 0.09 | 0.022 | 1.6 |
| 8 | 0.5 | 0.15 | 0.024 | 1.7 |
| 9 | 0.7 | 0.21 | 0.018 | 1.8 |
| 10 | 0.9 | 0.27 | 0.020 | 1.9 |

For initial potential `s`, feature weights and returned current are:

```text
w_k(s) = max(0, 1 - abs(s - anchor_k) / 0.45)
I(E) = sqrt(scan_rate / 0.1) * sum(w_k(s) * G_k(E))
```

This is a **weighted sum**, not mathematical convolution. The features overlap,
so their combined peaks can shift or merge; starting-potential anchors remain
separate from peak positions.

For a full [-1, 1] V sweep:

- Start -0.9 V activates features 1-3.
- Start 0.1 V activates features 4-8.
- Start 0.9 V activates features 8-10.

Weights outside each feature's starting-potential activation region are
exactly zero. Narrowing the vertex window limits which peak centers are
sampled, although tails of peaks outside the window can still contribute.
Use a sufficiently small `step_size`, such as 0.002 V, to resolve the peaks.

## Trajectory and returned data

Each cycle follows initial -> upper vertex -> lower vertex -> initial, then
the scan moves to the final potential. `initial_scan_direction="negative"`
swaps the vertices. Segment endpoints are exact and potential increments are
no larger than `step_size`.

The `t` array advances by `abs(delta_potential) / scan_rate`, without waiting
for wall-clock scan time. Cycle indices start at zero and linked-technique
sequence numbers at one. Frequency is zero-filled for channel compatibility.

The plan emits buffered potential, current, time, cycle, sequence, and
frequency arrays after acquisition completes. Their names use the device
prefix, for example `simulation_biologic-queue-current-get_data`. Tiled stores
the runs, and the web plotter reads the potential/current arrays from Tiled.
Run-start metadata includes `biologic_simulation=true` for simulated scans
and `false` for real-device scans.

Measurement arrays are deterministic; identifiers and wall-clock history
timestamps are not. This is a feature-discovery model, not an electrochemical
model: there is no noise, hysteresis, or difference between forward/reverse
reaction currents.

## Supported settings and limits

| Setting | Default | Limits / meaning |
| --- | --- | --- |
| `initial_potential` | 0 V | Between the vertices |
| `upper_vertex_potential` | 1 V | Above the lower vertex |
| `lower_vertex_potential` | -1 V | Below the upper vertex |
| `final_potential` | 0 V | Between the vertices |
| `scan_rate` | 0.1 V/s | 1e-6 to 1e3 V/s |
| `step_size` | 0.001 V | 1e-6 to 1 V |
| `cycles` | 1 | Integer, 1 to 100,000 |
| `initial_scan_direction` | `"positive"` | `"positive"` or `"negative"` |

All potentials must be within [-1, 1] V. An acquisition, including all linked
items, is limited to 100,000 total points. Unknown settings are rejected.
Use `biologic_techniques` to pass `initial_scan_direction`; the other settings
are arguments of `biologic_cv`.

The supported queue operations are `submit`, `go`, `clear`, and `get_schema`,
plus buffered channel reads. Other queue commands raise `NotImplementedError`.

## Direct Python usage

The numerical model can be used without QueueServer or a device connection:

```python
from biologic_queueserver.simulation import CVSettings, simulate_cv

data = simulate_cv(CVSettings(initial_potential=0.1, step_size=0.002))
potential = data["potential"]  # V
current = data["current"]  # A
```

`simulate_cv` returns NumPy arrays for `potential`, `current`, `t`, and `cycle`.
The device adds `sequence` and `frequency`.
The same module exposes `FEATURES`, `feature_weights`, `feature_curves`,
`current_response`, and `point_count` for inspecting individual features and
their combined response.

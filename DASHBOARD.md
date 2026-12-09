# Adaptive CV dashboard

The dashboard brings live experiment monitoring, CV comparisons, learning analytics, and scan history into one place. Open <http://localhost:8080> while the dashboard is running to follow an experiment or explore previous measurements.

Experiment history comes from versioned JSON snapshots and remains available
without Tiled. Both live snapshots and standalone completed, failed, or
interrupted snapshots are supported.
See [Saved experiment history](POTENTIOSTAT_ADAPTIVE_SCANNING.md#saved-experiment-history)
for the persisted fields and reconstruction limits.

## Follow an experiment

The **Experiments** view shows the selected experiment's progress, including completed and requested scans, the current stage, recent activity, failures, scan phases, and cumulative acquisition time.

Enable **Follow latest** to follow the newest experiment automatically. Selecting a historical experiment turns this off so you can keep reviewing it as new experiments arrive.

Plots and progress update after each completed measurement. Plot zoom and selections stay in place as results arrive. Curves do not stream point by point during a measurement. **Activity unknown** means recent activity cannot be confirmed; it does not establish that an experiment has failed.

## Compare CV scans

**Measured CV curves** overlays the measured current–potential curves, with current displayed in microamps (µA). Use the plot controls to zoom and compare regions of interest. Click legend entries to show or hide curves, or double-click an entry to isolate it. Gaps indicate missing measurements and are not treated as zero current.

For a closer look at an individual scan, choose a **Full-resolution scan** and select **Load from Tiled**. Full-resolution trajectories require access to the measurement service; saved comparison curves remain available without it.

## Understand scan selection

**Scan selection and learning** helps you see where the experiment has measured and how its adaptive choices develop:

- Voltage windows and initial potentials show which regions each scan explores.
- Blue marks initial space-filling scans; orange marks adaptive scans.
- Per-scan acquisition durations show the time cost of each measurement.
- Expected uncertainty reduction per acquisition second shows the predicted benefit of an adaptive choice relative to its acquisition time. Initial scans do not have an adaptive selection score.

The selection score describes a prediction, not measured novelty or a confirmed discovery. Mean current is available as a measurement summary and is not the scan selection criterion.

## Planned experiment controls

The experiment start/stop card is not implemented yet. Its submission form must
include a BioLogic device selector for `biologic.queue` and
`simulation_biologic.queue`, alongside the initial scan count, adaptive scan
count, candidate pool size, random seed, and acquisition timeout.

The dashboard treats the selected device as a backend-provided identifier and
label. It passes the identifier with the submission and displays the saved
configuration and measured results without branching on device type. All labels,
plots, and exported reports use device-neutral terms such as "seconds" and
"acquisition time".

The backend must validate the chosen device, use it for acquisition, read its
matching data channels, and record the choice in the experiment configuration.
The current optimizer still explicitly selects one device and enforces
simulation-only input; implementing the selector requires updating that backend
contract. The model's existing assumptions about deterministic measurements and
absence of hysteresis remain a separate constraint; see
[the model documentation](POTENTIOSTAT_ADAPTIVE_SCANNING.md#gp-configuration-and-fitting).

The card should also expose worker-environment open/close controls and a graceful
stop that finishes the current scan without submitting another. Only one
experiment may run at a time, and the worker cannot be closed during an active
experiment. Model execution runs separately from dashboard request handling.

## Explore observed peaks

**Observed peaks** groups nearby resolved maxima for comparison across scans. Other observations appear in gray, and the largest measured prominence is highlighted in red.

These panels help you inspect how observed peak features vary between measurements. The maxima come from the saved comparison curves; their count is not a count of confirmed independent chemical features.

## Browse history and measurement details

Search and page through previous experiments in **Experiments**. Review individual scan settings and results in **Trial settings and observations**, and expand **Experiment configuration** for the selected experiment's settings.

The separate **CV run history** tab includes both standalone CV measurements and scans collected during adaptive experiments. Search for runs, follow the newest run, or open a run's measurement view for more detail.

Saved experiment plots and analytics remain available after acquisition stops and when the measurement service is unavailable. Older experiments may have fewer diagnostics; unavailable values are shown as missing.

## Save an offline report

Select **Download offline report** to save an interactive report containing the experiment's plots, saved comparison curves, trial table, and configuration.

Open the report later to review or share the experiment with the dashboard and measurement services stopped. Full-resolution trajectories loaded separately from the measurement service are not included.

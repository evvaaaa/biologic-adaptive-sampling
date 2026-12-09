# Adaptive potentiostat scanning

The [`biologic_queueserver.optimizer`](src/biologic_queueserver/optimizer) package
is a simulation-only playground using bluesky-adaptive, Ax experiment tracking,
and a BoTorch Gaussian process.

## Run from the container

From this directory:

```bash
mkdir -p out
docker compose up -d --build
docker compose exec queueserver qserver environment open
# Wait for an open, idle worker. The queue must be empty.
docker compose exec queueserver qserver status
docker compose exec --user "$(id -u):$(id -g)" -e HOME=/tmp queueserver \
  python -m biologic_queueserver.optimizer
```

Keep an already-open environment open; do not issue another open request.
The explicit execution user makes files in the bind-mounted `./out:/app/out`
host-owned without changing the QueueServer worker's user. Create `out/` before
Compose starts, rather than allowing Docker to create a root-owned directory.

Rebuild the container image after changing dependencies, optimizer code, report
templates, or startup plans.

The default experiment performs **8 Sobol space-filling scans, then 8 GP-guided
scans**, one at a time. To change the budget:

```bash
docker compose exec --user "$(id -u):$(id -g)" -e HOME=/tmp queueserver \
  python -m biologic_queueserver.optimizer --initial-scans 8 --adaptive-scans 8 \
  --candidates 128 --seed 42 --timeout 180
```

Run `python -m biologic_queueserver.optimizer --help` inside the container for all arguments.
The optimizer refuses a busy/closed worker, existing queued work, and looping or
ignore-failures queue modes. It temporarily enables queue autostart and restores
its previous setting afterward. Avoid submitting other work during an experiment.
On timeout, inspect QueueServer history: an in-flight plan is intentionally not
aborted or removed automatically.

The device-agnostic `biologic_cv_suggestions` plan accepts either `biologic.queue`
or `simulation_biologic.queue`; its caller chooses. This optimizer currently
selects **`simulation_biologic.queue`** and validates simulated data. Its model
and preprocessing assume no hysteresis and are not ready for real CV experiments.

## What it learns

1. Vary initial potential and both voltage vertices within [-1, 1] V, keeping
   initial potential inside a window at least 0.1 V wide.
2. Run one cycle at 0.1 V/s and 0.002 V resolution; final potential equals initial.
3. Read the matching successful run's buffered arrays from Tiled, allowing for
   writer lag. Interpolate currents onto a fixed 65-point voltage grid, **only
   where the scan actually measured**. Missing regions are not zero-filled.
4. Fit a GP for `current(initial potential, measurement potential)`. This assumes
   vertices affect coverage but not current at a covered point, as in this
   simulator. Repeated trajectory samples are not independent measurements.
5. Score a feasible Sobol candidate pool by joint expected integrated **latent
   variance reduction** over a fixed reference set, divided by simulated
   acquisition seconds. Joint covariance prevents correlated samples from being
   counted independently. With these settings:

   ```text
   scan seconds = 2 * (upper vertex - lower vertex) / scan rate
   selection score = expected variance reduction / scan seconds
   ```

The cost is physical simulated scan duration, not container wall time. The GP
uses a tiny fixed numerical noise floor, not actual simulated noise. The learner
does not access the simulator's hidden features or analytic current function.
Model uncertainty is not a guarantee of discovering all ten features; sixteen
scans are a playground budget, and the representation is coarser than acquired data.

Ax's `mean_current` objective is a stable recording metric, **not the quantity
the policy maximizes**. The script specializes bluesky-adaptive's `AxOptimizer`
to select scans using the current GP instead of fitting obsolete novelty scores
or using default scalar-objective expected improvement.

## Outputs and dashboard

Open the [dashboard](http://localhost:8080) to follow progress, overlay scan curves,
and inspect selection scores, voltage windows, durations, observed peaks, and trial
settings. The optimizer publishes state independently of the dashboard service.

Every experiment has a unique ID and writes:

- `out/<id>.partial.json`: native Ax Client checkpoint, updated after each scan.
- `out/<id>.completed.json`: native Ax Client export, verified on successful completion.
- `out/<id>.runs.json`: versioned dashboard snapshot with configuration, measured
  descriptors, per-trial Tiled run IDs, selection diagnostics, phase labels, and
  current trial/lifecycle state. Written atomically at each stage.
- `out/<id>.heartbeat.json`: activity timestamp, refreshed every three seconds.

The dashboard shows progress during acquisition. Buffered CV curves appear after
acquisition finishes and Tiled stores the arrays. Saved grid curves and analytics
remain available without Tiled; raw trajectories require the retained Tiled store.
Observed peaks compare resolved maxima in the saved grid, not a confirmed count of
underlying simulator features. Mean current is not the policy's selection score.

Offline HTML reports are now exported by the dashboard rather than the optimizer:

```bash
docker compose run --rm --no-deps --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "$PWD/out:/app/out:rw" dashboard \
  python -m biologic_queueserver.dashboard --report-only
```

You can also download a report for the selected experiment from the web interface.
See [DASHBOARD.md](DASHBOARD.md) for more options and compatibility with older files.

Raw curves remain in Tiled. Each acquired run records `optimizer_experiment`
and suggestion/correlation metadata. Partial snapshots remain useful after failure;
there is no resume command yet. Native Ax JSON stores observations and experiment
configuration, not the live external GP or document listener. Load it using the
modern `ax.Client` API:

```python
from ax import Client

client = Client.load_from_json_file("/app/out/<id>.completed.json")
print(client.summarize())
```

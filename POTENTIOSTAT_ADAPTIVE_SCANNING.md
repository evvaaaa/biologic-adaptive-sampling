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

## Outputs and HTML plots

Every experiment has a unique ID and writes:

- `out/<id>.partial.json`: native Ax Client checkpoint, updated after each scan.
- `out/<id>.completed.json`: native Ax Client JSON, written only on successful
  completion and verified by reloading.
- `out/<id>.runs.json`: configuration, per-trial measurements, selection
  diagnostics, phase labels, and ordered Tiled run UIDs.
- `out/<id>.html`: self-contained interactive plots, generated after completion.

Open the HTML directly in a browser. It shows the scan settings and results,
plus one plot per peak detected in the saved measurements. Each plot compares
the scans that measured that peak and highlights the clearest observed peak.
These are observed peaks, not a confirmed count of the simulator's underlying
features; the saved curves have lower resolution than the raw CV measurements.

To generate reports from existing clients without performing any new scans:

```bash
docker compose exec --user "$(id -u):$(id -g)" -e HOME=/tmp queueserver \
  python -m biologic_queueserver.optimizer --report-only
```

This scans `--out` and prefers completed snapshots over their duplicate partial
checkpoints. When the services are stopped, use the built image with the output mount:

```bash
docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "$PWD/out:/app/out" biologic-queueserver-queueserver:latest \
  python -m biologic_queueserver.optimizer --report-only
```

Raw curves remain in Tiled. Each acquired run also records `optimizer_experiment`
and the runner's suggestion/correlation metadata. Partial snapshots remain useful
after a failure but are not labeled completed. There is no resume command yet.
The JSON is from modern `ax.Client`, not the legacy `AxClient` API:

```python
from ax import Client

client = Client.load_from_json_file("/app/out/<id>.completed.json")
print(client.summarize())
```

Native Ax JSON stores observations and experiment configuration, not the live
external GP or document listener. The companion manifest documents the policy
and grid so the learning data can be reconstructed.

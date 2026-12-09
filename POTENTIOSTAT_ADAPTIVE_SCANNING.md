# Adaptive potentiostat scanning

The [`biologic_queueserver.optimizer`](src/biologic_queueserver/optimizer) package
uses bluesky-adaptive's generic optimizer
interface, a BoTorch Gaussian process, and explicit JSON experiment history.
Experiments can be launched and stopped from the dashboard's
[Experiment control card](DASHBOARD.md#start-and-stop-an-experiment).

## Run from the container

From this directory:

```bash
mkdir -p experiment_models
docker compose up -d --build
docker compose exec queueserver qserver environment open
# Wait for an open, idle worker. The queue must be empty.
docker compose exec queueserver qserver status
docker compose exec --user "$(id -u):$(id -g)" -e HOME=/tmp queueserver \
  python -m biologic_queueserver.optimizer
```

Keep an already-open environment open; do not issue another open request.
The explicit execution user makes files in the bind-mounted `./experiment_models:/app/experiment_models`
host-owned without changing the QueueServer worker's user. Create `experiment_models/` before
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
or `simulation_biologic.queue`; its caller chooses. The optimizer's `--device`
option selects either device and defaults to `simulation_biologic.queue` for CLI
compatibility. The dashboard requires an explicit selection. The reader verifies
the experiment ID and detector metadata and reads only that detector's channels.
Device and acquisition timeout are saved in the experiment configuration.

Selecting hardware does not change the mathematical model: preprocessing still
rejects differing currents at repeated potentials, and fitting assumes
deterministic measurements without hysteresis. Ordinary noisy/hysteretic CV
measurements require a model/preprocessing extension. Device selection does not
silently average or discard that disagreement.

When connecting to a separate QueueServer container, set
`QSERVER_CONTROL_ADDRESS=tcp://queueserver:60615`. Dashboard experiments run in
the separate dispatcher service with bounded resources, persisted operation IDs,
and coordinated stop/submission locking. CLI SIGINT/SIGTERM also request a stop
after the current scan; no acquisition is forcibly aborted.

## Mathematical model and optimizer configuration

The custom [ActiveLearningOptimizer](src/biologic_queueserver/optimizer/policy.py)
implements bluesky-adaptive's generic `Optimizer` and `Checkpointable` protocols.
A BoTorch GP chooses scans by expected uncertainty reduction per
acquisition second. Trial IDs are assigned locally and observations are saved
directly in the experiment history.

### Experiment configuration

| Setting | Configuration |
| --- | --- |
| Parameters | Initial potential $s$, lower vertex $l$, upper vertex $u$; continuous floats in $[-1,1]$ V |
| Constraints | $l \le s \le u$ and $u-l \ge 0.1$ V |
| Scan selection criterion | Maximize expected GP variance reduction per acquisition second |
| Observations | Covered measurements from `current_000` through `current_064`, plus `scan_seconds` and descriptive `mean_current` |
| Default budget | 8 initial space-filling scans, then 8 adaptive scans |
| Candidate pool / seed | 128 feasible Sobol candidates per adaptive choice / seed 42 |
| Execution | One scan at a time; no uncertainty-based stopping threshold |

### GP configuration and fitting

One shared `SingleTaskGP` learns $I(s,v)$, where $v$ is measurement potential.
Each acquired curve is interpolated onto the covered portion of a fixed
65-point grid spanning $[-1,1]$ V. Missing regions are omitted, and identical
$(s,v)$ inputs are deduplicated. Vertices determine coverage rather than the
current at a covered point. This assumes deterministic measurements without
hysteresis; conflicting repeated measurements are rejected.

Inputs are normalized to $[0,1]^2$; currents remain in µA and are standardized
across the pooled observations. With BoTorch 0.18.1 defaults, the model uses a
constant mean and an RBF kernel with a separate learned length scale for each
input, default log-normal length-scale priors, and no separate kernel amplitude.
The fixed observation variance is $10^{-6}$ µA² for numerical regularization;
noise is not learned. After each scan, the GP is rebuilt from all measurements
and fitted by exact marginal likelihood with priors, using L-BFGS-B. The next
adaptive choice reuses that fit. See [model.py](src/biologic_queueserver/optimizer/model.py).

Each fit also produces a saved response surface over 41 initial potentials and
the 65 measurement potentials. Posterior mean current and latent standard
deviation are stored in µA, with rows indexing initial potential and columns
indexing measurement potential. Predictions are evaluated in batches to bound
temporary covariance memory. The final scan receives the same update as earlier
scans. These grids support live heatmaps and offline reports without refitting.

### Scan selection

For candidate $p=(s,l,u)$, let $X_p$ be its covered GP inputs, $C_n$ the current
latent posterior covariance in µA², and $R$ a fixed set of 256 Sobol reference
points over the normalized input square (seed `seed + 1`). The average predicted
variance reduction is

$$
\Delta_n(p)=\frac{1}{256}\operatorname{tr}\!\left[
C_n(R,X_p)\left(C_n(X_p,X_p)+10^{-6}I\right)^{-1}C_n(X_p,R)
\right].
$$

This scores the scan jointly, accounting for correlations between its samples.
For one cycle $s\rightarrow u\rightarrow l\rightarrow s$ at $r=0.1$ V/s,

$$
T(p)=\frac{2(u-l)}{r},\qquad
p_{n+1}=\underset{p\in\mathcal P_n}{\arg\max}\;\frac{\Delta_n(p)}{T(p)}.
$$

Initial scans take feasible Sobol points without GP ranking. Adaptive choices
maximize this score over the unused candidate pool, replenished after each
selection. Cost is simulated acquisition time, excluding computation and
transfer time. Peak detection does not drive selection, and reduced model
uncertainty does not guarantee discovery of every underlying feature.

```mermaid
flowchart TD
    A[Initial feasible Sobol scans] --> B[Measured grid currents]
    B --> C[Refit GP of current versus initial and measurement potential]
    C --> D[Score candidates by joint variance reduction per second]
    D --> E[Select next scan]
    E --> B
    E -. Save pending scan and policy state .-> F[Versioned JSON experiment history]
    B -. Save measurements and run UID .-> F
```

## Saved experiment history

The live experiment document is `experiment_models/<id>.runs.json`, with
`schema_version: 2`. The document is atomically replaced after each selection, acquisition
stage update, and successful ingestion. Writes are flushed to disk before
replacement. Terminal state is also copied to `<id>.completed.json`,
`<id>.failed.json`, or `<id>.interrupted.json`. Each terminal document can be
opened independently by the dashboard. Heartbeats use a separate file.

Each experiment document contains:

- Identity, lifecycle status, revision, timestamps, units, and any error details.
- Scan budget, seed, voltage grid, bounds and constraints, fixed scan settings,
  GP configuration, and selection criterion.
- Completed scan records with local trial IDs, parameters, observed grid currents
  in µA, scan duration, descriptive mean current, Tiled run UID, phase, and
  selection diagnostics. Unmeasured regions are omitted, never filled with zeros.
- The pending scan, acquisition stage, and run UID when available.
- Policy state: the next trial ID, ordered remaining candidates, and the actual
  normalized integration reference points.
- Application version, optimizer source SHA-256, optional `APPLICATION_REVISION`
  environment value, and relevant dependency versions.
- Optional `response_surface`: the fitted record count, physical potential axes,
  and posterior `mean` and `std` grids in µA. A missing or null surface means no
  prediction was saved or the latest measurements are still being processed.
  Acquired records are saved before fitting; a failed fit cannot discard them.

Raw buffered curves remain in Tiled and require retaining Tiled's storage. The
JSON contains all observations used for GP fitting, allowing offline inspection
and model reconstruction without Tiled. For example:

```python
import json
from pathlib import Path
from biologic_queueserver.optimizer.model import fit_response_model

experiment = json.loads(Path("experiment_models/<id>.completed.json").read_text())
model = fit_response_model(experiment["records"])
```

Use the recorded configuration and matching code/dependency versions when
reconstructing a historical model. Fitted GP parameters are not serialized;
refitting does not promise a bit-for-bit identical posterior. Automatic
acquisition resumption is not implemented, and pending scans must not be replayed
without checking acquisition history.

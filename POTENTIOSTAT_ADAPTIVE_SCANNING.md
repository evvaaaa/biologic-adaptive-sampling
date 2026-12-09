# Adaptive potentiostat scanning

The [`biologic_queueserver.optimizer`](src/biologic_queueserver/optimizer) package
is a simulation-only playground using bluesky-adaptive, Ax experiment tracking,
and a BoTorch Gaussian process.

## Run from the container

From this directory:

```bash
mkdir -p ax_model_out
docker compose up -d --build
docker compose exec queueserver qserver environment open
# Wait for an open, idle worker. The queue must be empty.
docker compose exec queueserver qserver status
docker compose exec --user "$(id -u):$(id -g)" -e HOME=/tmp queueserver \
  python -m biologic_queueserver.optimizer
```

Keep an already-open environment open; do not issue another open request.
The explicit execution user makes files in the bind-mounted `./ax_model_out:/app/ax_model_out`
host-owned without changing the QueueServer worker's user. Create `ax_model_out/` before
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

## Mathematical model and Ax configuration

The custom [ActiveLearningOptimizer](src/biologic_queueserver/optimizer/policy.py)
uses Ax to record trials and measurements. A separate BoTorch GP chooses scans
by expected uncertainty reduction per simulated acquisition second.

### Ax configuration

| Setting | Configuration |
| --- | --- |
| Parameters | Initial potential $s$, lower vertex $l$, upper vertex $u$; continuous floats in $[-1,1]$ V |
| Constraints | $l \le s \le u$ and $u-l \ge 0.1$ V |
| Scan selection criterion | Maximize expected GP variance reduction per simulated acquisition second |
| Ax bookkeeping objective | `mean_current` (voltage-averaged current); unused for scan selection |
| Tracking metrics | `current_000` through `current_064`, plus `scan_seconds` |
| Default budget | 8 initial space-filling scans, then 8 adaptive scans |
| Candidate pool / seed | 128 feasible Sobol candidates per adaptive choice / seed 42 |
| Execution | One scan at a time; no uncertainty-based stopping threshold |

We do not try to maximize mean current. The `AxOptimizer` wrapper requires an
objective configuration, so `mean_current` supplies a recorded scalar metric
for that configuration. The custom `suggest()` bypasses Ax's default generation
and selects scans using uncertainty reduction per second. It registers choices
with `Client.attach_trial()` and records results with `Client.complete_trial()`.
Ax's own best-trial query would rank mean current and should not be used to
assess this learning policy.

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
noise is not learned. Before each adaptive choice, the GP is rebuilt from all
measurements and fitted by exact marginal likelihood with priors, using
L-BFGS-B. See [model.py](src/biologic_queueserver/optimizer/model.py).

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
    E -. Register parameters .-> F[Ax trials and outcomes]
    B -. Complete trial .-> F
```

## Saved Ax state

The Ax experiment state is written to `ax_model_out/<id>.partial.json` and
updated after each new reading (completed scan). A successful experiment also
writes `ax_model_out/<id>.completed.json`. These files contain the Ax configuration
and recorded observations; the external GP is rebuilt from measurements.

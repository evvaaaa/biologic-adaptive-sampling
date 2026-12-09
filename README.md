# BioLogic Bluesky QueueServer

A queueserver with a device for connecting to the biologic SP200 potenitostat through a secnode.

This repository will allow testing machine learning agents for more intelligent scan options - selecting CV scan arguments optimizing for how much additional information can be learned over the course of an experiment.

## Setup

From this directory (keep an existing `.env` and add any missing settings):

```bash
cp .env.example .env
python3 -c 'import secrets; print("TILED_API_KEY=" + secrets.token_hex(32))' >> .env
printf 'LOCAL_UID=%s\nLOCAL_GID=%s\n' "$(id -u)" "$(id -g)" >> .env
mkdir -p tiled-data experiment_models
docker compose up -d --build
docker compose exec queueserver qserver environment open
docker compose exec queueserver qserver status
```

Wait for `worker_environment_exists=True` and `manager_state='idle'`.

What the environment contains:

- A queueserver with cv and ocv plans, as well as an ophyd instance for the secop potenitostat,
  and a simulation potenitostat spoofing data for use in cv scans.
  * See [POTENTIOSTAT_SIMULATOR.md](POTENTIOSTAT_SIMULATOR.md) for information about the potenitostat simulation.
- **Dashboard:** [localhost:8080](http://localhost:8080). Open/close the worker
  environment, select a BioLogic device, and start or gracefully stop adaptive experiments.
  Follow adaptive experiments,
  compare CV curves and learning diagnostics, or browse previous experiments and
  standalone CV runs. Curves update after each acquisition completes.
  * See [DASHBOARD.md](DASHBOARD.md) for dashboard setup, historical browsing, and offline reports.
- Data persisting in `tiled-data/`; keep the whole directory when backing up.
- A separate experiment dispatcher service which uses a Gaussian process to determine
  what scans to use to learn more about the sample.
  * See [POTENTIOSTAT_ADAPTIVE_SCANNING.md](POTENTIOSTAT_ADAPTIVE_SCANNING.md) for more information about the machine learning model.

## Connecting to the potenitostat

Set `SECOP_HOST` and `SECOP_PORT` in `.env`, then recreate QueueServer:

```bash
docker compose up -d queueserver
docker compose exec queueserver qserver environment open
```

Use `biologic.queue` instead of `simulation_biologic.queue` in the scan command.
Startup attempts the real connection for one second; if unavailable, a warning
is logged and the simulator remains usable.

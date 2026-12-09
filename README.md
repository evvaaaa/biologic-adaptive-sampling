# BioLogic Bluesky QueueServer

A queueserver with a device for connecting to the biologic SP200 potenitiostat through a secnode.

This repository will allow testing machine learning agents for more intelligent scan options - selecting CV scan arguments optimizing for how much additional information can be learned over the course of an experiment.

## Setup

From this directory (keep an existing `.env` and add any missing settings):

```bash
cp .env.example .env
python3 -c 'import secrets; print("TILED_API_KEY=" + secrets.token_hex(32))' >> .env
printf 'LOCAL_UID=%s\nLOCAL_GID=%s\n' "$(id -u)" "$(id -g)" >> .env
mkdir -p tiled-data out
docker compose up -d --build
docker compose exec queueserver qserver environment open
docker compose exec queueserver qserver status
```

Wait for `worker_environment_exists=True` and `manager_state='idle'`.

- **Dashboard:** [localhost:8080](http://localhost:8080). Follow adaptive experiments,
  compare CV curves and learning diagnostics, or browse previous experiments and
  standalone CV runs. Curves update after each acquisition completes.
- **Tiled data browser:** [localhost:8000](http://localhost:8000).
- Data persist in `tiled-data/`; keep the whole directory when backing up.

The Docker-managed `scan-data` volume is mounted at `/data` in QueueServer.
Despite its name, it stores worker metadata (`existing_plans_and_devices.yaml`)
and SECoP logs, not the measured CV runs. Those live in `tiled-data/`;
optimizer snapshots and exported HTML reports live in `out/`.

See [DASHBOARD.md](DASHBOARD.md) for dashboard setup, historical browsing, and
offline reports.

Host ports can be changed in `.env`.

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

See [POTENTIOSTAT_SIMULATOR.md](POTENTIOSTAT_SIMULATOR.md) for the simulated
features, how they combine, supported settings, and direct Python usage.

## Play with adaptive scanning

See [POTENTIOSTAT_ADAPTIVE_SCANNING.md](POTENTIOSTAT_ADAPTIVE_SCANNING.md) for details on the machine learning adaptive scans packaged here.

## Use real hardware

Set `SECOP_HOST` and `SECOP_PORT` in `.env`, then recreate QueueServer while idle:

```bash
docker compose up -d queueserver
docker compose exec queueserver qserver environment open
```

Use `biologic.queue` instead of `simulation_biologic.queue` in the scan command.
Startup attempts the real connection for one second; if unavailable, a warning
is logged and the simulator remains usable.

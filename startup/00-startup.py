import os

from bluesky import RunEngine
from ophyd_async.core import init_devices

from biologic_queueserver.biologic import Biologic_potentiostat
from biologic_queueserver.plans import biologic_cv, biologic_ocv, biologic_techniques  # noqa: F401

RE = RunEngine()

with init_devices(timeout=float(os.environ.get("SECOP_CONNECT_TIMEOUT", "30"))):
    biologic = Biologic_potentiostat(
        f"{os.environ.get('SECOP_HOST', 'host.docker.internal')}:"
        f"{int(os.environ.get('SECOP_PORT', '10809'))}",
        name="biologic",
        logdir="/data/secop-logs",
    )

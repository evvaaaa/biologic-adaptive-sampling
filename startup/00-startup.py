import asyncio
import atexit
import logging
import os
from collections.abc import Awaitable

from bluesky import RunEngine
from bluesky.callbacks.zmq import Publisher
from ophyd_async.core import NotConnectedError, init_devices

from biologic_queueserver.biologic import Biologic_potentiostat
from biologic_queueserver.plans import (  # noqa: F401
    biologic_cv,
    biologic_cv_suggestions,
    biologic_ocv,
    biologic_techniques,
)
from biologic_queueserver.simulation import SimulatedBiologic

RE = RunEngine()


async def _connect_device(name: str, connect: Awaitable[None]) -> None:
    if name != "biologic":
        await connect
        return
    try:
        async with asyncio.timeout(1):
            await connect
    except (TimeoutError, OSError, NotConnectedError) as exc:
        logging.getLogger(__name__).warning(
            "BioLogic hardware connection failed (1 s limit); biologic is unavailable. "
            "Use simulation_biologic.queue for simulated scans. %s",
            exc,
        )


with init_devices(on_connect_hook=_connect_device, timeout=1):
    simulation_biologic = SimulatedBiologic(name="simulation_biologic", logdir="/data/secop-logs")
    biologic = Biologic_potentiostat(
        f"{os.environ.get('SECOP_HOST', 'host.docker.internal')}:"
        f"{int(os.environ.get('SECOP_PORT', '10809'))}",
        name="biologic",
        logdir="/data/secop-logs",
    )

publisher = Publisher(os.environ["BLUESKY_ZMQ_PUBLISH"], prefix=b"biologic")
atexit.register(publisher.close)
RE.subscribe(publisher)

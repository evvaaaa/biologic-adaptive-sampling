import json
import math
from functools import partial
from typing import Any

from bluesky import plan_stubs as bps
from bluesky import preprocessors as bpp
from bluesky.utils import MsgGenerator
from bluesky_queueserver import parameter_annotation_decorator

from .biologic import BiologicQueueQueue
from .biologic import BiologicQueueQueue_Status_0_Enum as QueueStatus
from .simulation import SimulatedBiologic

_queue_annotation = {
    "parameters": {
        "detector": {
            "annotation": "BiologicQueue",
            "devices": {"BiologicQueue": ["biologic.queue", "simulation_biologic.queue"]},
        }
    }
}


async def _check_idle(detector: BiologicQueueQueue) -> None:
    status = await detector.status_0.get_value()
    if status != QueueStatus.IDLE:
        raise RuntimeError(
            f"{detector.name} must be IDLE, not {status}: {await detector.status_1.get_value()}"
        )
    if await detector.queue_length.get_value() != 0:
        raise RuntimeError(
            f"{detector.name} has pending techniques. Resolve them through SECoP before scanning."
        )
    if not await detector.connected.get_value():
        raise RuntimeError(
            f"{detector.name} is disconnected: {await detector.connection_error.get_value()}"
        )


@parameter_annotation_decorator(_queue_annotation)
def biologic_techniques(
    detector: BiologicQueueQueue,
    items: list[dict[str, Any]],
    timeout: float = 3600,
    md: dict[str, Any] | None = None,
) -> MsgGenerator[str]:
    """Execute a linked technique queue and record all buffered acquisition channels.

    Parameters
    ----------
    detector : BiologicQueueQueue
        ``biologic.queue`` for hardware or ``simulation_biologic.queue`` for simulation.
    items : list[dict]
        SECoP queue items with ``technique`` and ``parameters`` keys.
        The server validates technique settings in SI units.
    timeout : float
        Maximum seconds for queue upload/start and acquisition together.
    md : dict, optional
        Additional Bluesky run metadata.
    """
    if not items:
        raise ValueError("At least one technique is required.")
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be finite and greater than zero.")
    payload = json.dumps(items, allow_nan=False)
    checked = yield from bps.wait_for([partial(_check_idle, detector)])
    checked[0].result()

    @bpp.stage_decorator([detector])
    def submit_and_run() -> MsgGenerator[str]:
        # Replaying a checkpoint could submit the same physical experiment twice.
        yield from bps.clear_checkpoint()
        futures = yield from bps.wait_for(
            [partial(detector.submit.execute, items=payload, position=-1)]
        )
        submitted_ids = futures[0].result()
        queued = yield from bps.rd(detector.queue)
        metadata = {
            **(md or {}),
            "plan_name": "biologic_techniques",
            "detectors": [detector.name],
            "techniques": json.loads(queued),
            "technique_ids": submitted_ids,
            "biologic_simulation": isinstance(detector.parent, SimulatedBiologic),
        }

        @bpp.run_decorator(md=metadata)
        def acquire() -> MsgGenerator[str]:
            group = "biologic-acquisition"
            # BioLogic's prepare command replaces pending items with its queue file.
            # trigger sends go directly, which loads and runs the submitted items.
            yield from bps.trigger(detector, group=group)
            yield from bps.wait(group=group, timeout=timeout)
            yield from bps.create(name="primary")
            yield from bps.read(detector)
            yield from bps.save()

            yield from bps.create(name="technique_history")
            history_reading = yield from bps.read(detector.history)
            yield from bps.save()
            history = json.loads(history_reading[detector.history.name]["value"])
            if (
                {entry["id"] for entry in history} != set(submitted_ids)
                or any(entry["state"] != "done" for entry in history)
                or (yield from bps.rd(detector.queue_length)) != 0
            ):
                raise RuntimeError(f"Technique queue did not finish as submitted: {history}")

        return (yield from acquire())

    return (yield from submit_and_run())


@parameter_annotation_decorator(_queue_annotation)
def biologic_ocv(
    detector: BiologicQueueQueue,
    duration: float = 60,
    sample_period: float = 1,
    timeout: float = 3600,
    md: dict[str, Any] | None = None,
) -> MsgGenerator[str]:
    """Record open-circuit potential; duration and sample period are in seconds."""
    return (
        yield from biologic_techniques(
            detector,
            [
                {
                    "technique": "OCV",
                    "parameters": {
                        "duration": duration,
                        "sample_period": sample_period,
                    },
                }
            ],
            timeout=timeout,
            md={**(md or {}), "requested_plan": "biologic_ocv"},
        )
    )


@parameter_annotation_decorator(_queue_annotation)
def biologic_cv(
    detector: BiologicQueueQueue,
    initial_potential: float,
    upper_vertex_potential: float,
    lower_vertex_potential: float,
    final_potential: float,
    scan_rate: float,
    step_size: float = 0.001,
    cycles: int = 1,
    timeout: float = 3600,
    md: dict[str, Any] | None = None,
) -> MsgGenerator[str]:
    """Run cyclic voltammetry; potentials are in V and scan rate is in V/s.

    The first sweep goes towards the upper vertex. Use ``biologic_techniques``
    for other settings, including reference, direction, and current range.
    """
    parameters = {
        "initial_potential": initial_potential,
        "upper_vertex_potential": upper_vertex_potential,
        "lower_vertex_potential": lower_vertex_potential,
        "final_potential": final_potential,
        "scan_rate": scan_rate,
        "step_size": step_size,
        "cycles": cycles,
    }
    return (
        yield from biologic_techniques(
            detector,
            [{"technique": "CV", "parameters": parameters}],
            timeout=timeout,
            md={**(md or {}), "requested_plan": "biologic_cv"},
        )
    )


@parameter_annotation_decorator(_queue_annotation)
def biologic_cv_suggestions(
    suggestions: list[dict[str, Any]],
    actuators: list[str],
    sensors: list[str],
    detector: BiologicQueueQueue,
    experiment_id: str | None = None,
    md: dict[str, Any] | None = None,
    timeout: float = 3600,
) -> MsgGenerator[str]:
    """Adapt one bluesky-adaptive suggestion to CV on the caller's detector."""
    # The released runner supplies these three positional arguments. Scan settings
    # are plan arguments, not movable actuators or independently triggered sensors.
    if len(suggestions) != 1 or actuators or sensors:
        raise ValueError("This playground accepts one suggestion and no actuators/sensors.")
    suggestion = suggestions[0]
    required = {"_id", "initial_potential", "lower_vertex_potential", "upper_vertex_potential"}
    if set(suggestion) != required:
        raise ValueError(f"A suggestion must contain exactly {sorted(required)}.")

    # Preserve the runner's correlation UID so its listener can match this run.
    return (
        yield from biologic_cv(
            detector,
            initial_potential=suggestion["initial_potential"],
            lower_vertex_potential=suggestion["lower_vertex_potential"],
            upper_vertex_potential=suggestion["upper_vertex_potential"],
            final_potential=suggestion["initial_potential"],
            scan_rate=0.1,
            step_size=0.002,
            cycles=1,
            timeout=timeout,
            md={**(md or {}), "optimizer_experiment": experiment_id},
        )
    )

"""QueueServer acquisition, Tiled reads, and listener lifecycle."""

import argparse
import asyncio
import logging
import os
import time
from concurrent.futures import TimeoutError as FutureTimeoutError

from bluesky.callbacks.zmq import RemoteDispatcher
from bluesky_adaptive.protocols import QueueserverOptimizationProblem
from bluesky_adaptive.queueserver import QueueserverClient, QueueserverOptimizationRunner
from bluesky_queueserver_api.zmq import REManagerAPI
from tiled.client import from_uri

from .model import describe_curve
from .policy import ActiveLearningOptimizer

LOG = logging.getLogger(__name__)


def read_outcomes(client, uid: str, parameters: dict[str, float], timeout: float) -> dict:
    # A stop document can reach the adaptive listener BEFORE the independent
    # Tiled writer has committed the run and its arrays. Poll only that exact UID.
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            run = client[uid]
            metadata = dict(run.metadata)
            if metadata["start"].get("biologic_simulation") is not True:
                raise ValueError("Refusing data not explicitly marked as simulation.")
            stop = metadata.get("stop")
            if stop and stop.get("exit_status") != "success":
                raise RuntimeError(f"Run {uid} failed: {stop}")
            if stop and "primary" in run:
                primary = run["primary"]
                prefix = "simulation_biologic-queue"
                potential_key, current_key = (
                    f"{prefix}-potential-get_data",
                    f"{prefix}-current-get_data",
                )
                if potential_key in primary and current_key in primary:
                    potentials, currents = (
                        primary[potential_key].read(),
                        primary[current_key].read(),
                    )
                    if len(potentials) != 1 or len(currents) != 1:
                        raise ValueError("Expected one buffered CV event per suggested scan.")
                    return describe_curve(potentials[0], currents[0], parameters)
        except KeyError:
            # Missing run/stream is expected only during bounded writer lag.
            LOG.debug("Waiting for Tiled to commit run %s", uid)
        time.sleep(0.2)
    raise TimeoutError(f"Tiled did not commit complete data for run {uid} within {timeout}s.")


def checked_reply(reply: dict) -> dict:
    if not reply.get("success", True):
        raise RuntimeError(f"QueueServer request failed: {reply}")
    return reply


def preflight(manager: REManagerAPI) -> dict:
    # Do not silently open environments or execute someone else's queued work.
    status = checked_reply(manager.status())
    if not status.get("worker_environment_exists"):
        raise RuntimeError("Worker is closed. Run 'qserver environment open' first.")
    if (
        status.get("manager_state") != "idle"
        or status.get("items_in_queue") != 0
        or status.get("running_item_uid")
    ):
        raise RuntimeError("Optimizer requires an idle worker and an empty QueueServer queue.")
    mode = status.get("plan_queue_mode", {})
    if mode.get("loop") or mode.get("ignore_failures"):
        raise RuntimeError("Disable queue loop and ignore_failures modes before optimization.")
    return status


class StoppableDispatcher(RemoteDispatcher):
    """Treat explicit listener cancellation as normal shutdown, not a thread error."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.stop_requested = False

    def start(self) -> None:
        try:
            super().start()
        except asyncio.CancelledError:
            # RemoteDispatcher cleans up in its own finally but propagates this
            # expected cancellation out of the released adaptive listener thread.
            if not self.stop_requested:
                raise

    def stop(self) -> None:
        self.stop_requested = True
        super().stop()


def run(args: argparse.Namespace) -> None:
    """Run the requested sequential experiment and export its results."""
    manager = REManagerAPI(zmq_control_addr="tcp://127.0.0.1:60615")
    status = preflight(manager)
    client = from_uri(os.environ.get("TILED_URI", "http://tiled:8000"))
    optimizer = ActiveLearningOptimizer(
        args.initial_scans, args.adaptive_scans, args.seed, args.candidates, args.out
    )
    run_uids: list[str] = []
    completed = False

    def evaluate(uid: str, suggestions: list[dict]) -> list[dict]:
        suggestion = suggestions[0]
        optimizer.state.stage("waiting_for_data", run_uid=uid)
        outcomes = read_outcomes(client, uid, suggestion, args.timeout)
        optimizer.state.stage("processing", run_uid=uid)
        run_uids.append(uid)
        LOG.info("Read simulated run %s", uid)
        return [{"_id": suggestion["_id"], **outcomes}]

    original_autostart = status.get("queue_autostart_enabled", False)
    transport = None
    optimizer.state.start_heartbeat()
    error = None
    interrupted = False
    try:
        # The released API consumes the existing document proxy with this prefix.
        dispatcher = StoppableDispatcher(
            os.environ.get("BLUESKY_ZMQ_SUBSCRIBE", "document-proxy:60606"),
            prefix=b"biologic",
        )

        def progress(name, document):
            if name == "start" and document.get("optimizer_experiment") == optimizer.experiment_id:
                optimizer.state.stage("acquiring", run_uid=document["uid"])

        dispatcher.subscribe(progress)
        transport = QueueserverClient(manager, dispatcher)
        problem = QueueserverOptimizationProblem(
            optimizer=optimizer,
            actuators=[],
            sensors=[],
            evaluation_function=evaluate,
            acquisition_plan="biologic_cv_suggestions",
            acquisition_plan_kwargs={
                "detector": "simulation_biologic.queue",
                "experiment_id": optimizer.experiment_id,
            },
        )
        runner = QueueserverOptimizationRunner(problem, transport)
        time.sleep(1)  # Allow the SUB socket handshake before a fast simulation.
        if not original_autostart:
            checked_reply(manager.queue_autostart(enable=True))
        for _ in range(args.initial_scans + args.adaptive_scans):
            future = runner.run(iterations=1, num_points=1)
            try:
                future.result(timeout=args.timeout)
            except FutureTimeoutError as exc:
                if future.done():
                    raise
                runner.stop()
                raise TimeoutError(
                    "Adaptive acquisition timed out; inspect QueueServer history. "
                    "Any queued/running plan is deliberately left untouched."
                ) from exc
            optimizer.export(run_uids, completed=False)
        completed = True
    except BaseException as exc:
        error = str(exc) or type(exc).__name__
        interrupted = isinstance(exc, (KeyboardInterrupt, SystemExit))
        raise
    finally:
        # Ensure checkpoint publication even if listener/autostart cleanup fails.
        try:
            try:
                if transport is not None:
                    transport.stop_listener()
            finally:
                if not original_autostart:
                    checked_reply(manager.queue_autostart(enable=False))
        except BaseException as exc:
            error = error or str(exc) or type(exc).__name__
            completed = False
            raise
        finally:
            try:
                path = optimizer.export(run_uids, completed=completed)
                LOG.info("Saved %s Ax state: %s", "completed" if completed else "partial", path)
                LOG.info("Host output: ax_model_out/%s", path.name)
            except BaseException as exc:
                error = error or str(exc) or type(exc).__name__
                completed = False
                raise
            finally:
                if not completed:
                    optimizer.state.publish(
                        status="interrupted" if interrupted else "failed",
                        error=error or "Optimizer stopped before completing the experiment.",
                    )
                optimizer.state.close()

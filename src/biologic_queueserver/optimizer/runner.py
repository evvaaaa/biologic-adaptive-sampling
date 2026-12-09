"""QueueServer acquisition, Tiled reads, and listener lifecycle."""

import argparse
import asyncio
import logging
import os
import time

from bluesky.callbacks.zmq import RemoteDispatcher
from bluesky_adaptive.protocols import QueueserverOptimizationProblem
from bluesky_adaptive.queueserver import QueueserverClient, QueueserverOptimizationRunner
from bluesky_queueserver_api.zmq import REManagerAPI
from tiled.client import from_uri

from ..execution import ExperimentQueue, StopRequested, SubmissionGate, checked_reply, preflight
from .model import describe_curve
from .policy import ActiveLearningOptimizer

LOG = logging.getLogger(__name__)


def read_outcomes(
    client,
    uid: str,
    parameters: dict[str, float],
    timeout: float,
    *,
    device: str,
    experiment_id: str,
) -> dict:
    # A stop document can reach the adaptive listener BEFORE the independent
    # Tiled writer has committed the run and its arrays. Poll only that exact UID.
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            run = client[uid]
            metadata = dict(run.metadata)
            prefix = device.replace(".", "-")
            start = metadata["start"]
            if start.get("optimizer_experiment") != experiment_id or start.get("detectors") != [
                prefix
            ]:
                raise ValueError("Acquisition does not match the selected experiment and device.")
            stop = metadata.get("stop")
            if stop and stop.get("exit_status") != "success":
                raise RuntimeError(f"Run {uid} failed: {stop}")
            if stop and "primary" in run:
                primary = run["primary"]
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


class ControlledClient(QueueserverClient):
    def __init__(self, manager, dispatcher, gate, stop_event):
        super().__init__(manager, dispatcher)
        self.gate = gate
        self.stop_event = stop_event

    def submit_plan(self, plan):
        with self.gate.submission():
            if self.stop_event.is_set():
                raise StopRequested()
            preflight(self._rm)
            checked_reply(self._rm.item_add(plan))


def wait_for_scan(future, runner, queue, gate, stop_event, timeout):
    """Watch QueueServer even when a failed plan never emits run documents."""
    deadline = time.monotonic() + timeout
    while True:
        if (gate.directory / "scan_cancelled").exists():
            runner.stop()
            raise StopRequested()
        waiting, running = queue.view()
        failed = next(
            (
                item
                for item in waiting
                if item.get("result", {}).get("exit_status")
                in {"failed", "aborted", "stopped", "halted"}
            ),
            None,
        )
        if failed:
            queue.cancel_waiting()
            runner.stop()
            result = failed["result"]
            detail = result.get("traceback", "").strip().splitlines()
            reason = detail[-1] if detail else result.get("msg", "Plan failed")
            raise RuntimeError(f"Acquisition failed: {reason}. Its queued scan was removed.")
        if (gate.requested() or stop_event.is_set()) and queue.cancel_waiting():
            runner.stop()
            raise StopRequested()
        if future.done():
            # RunStop/ingestion can finish just before QueueServer becomes idle.
            if not waiting and not running:
                status = checked_reply(queue.manager.status())
                if status.get("manager_state") == "idle":
                    future.result()  # Propagate evaluation/ingestion errors.
                    return
        if time.monotonic() >= deadline:
            runner.stop()
            raise TimeoutError(
                "Adaptive acquisition timed out. Waiting scans were cancelled; "
                "an acquisition already running is allowed to finish."
            )
        time.sleep(0.25)


def run(args: argparse.Namespace) -> None:
    """Run the requested sequential experiment and export its results."""
    manager = REManagerAPI(
        zmq_control_addr=os.getenv("QSERVER_CONTROL_ADDRESS", "tcp://127.0.0.1:60615"),
        zmq_info_addr=os.getenv("QSERVER_INFO_ADDRESS", "tcp://127.0.0.1:60625"),
        timeout_recv=3000,
    )
    status = preflight(manager)
    client = from_uri(os.environ.get("TILED_URI", "http://tiled:8000"))
    optimizer = ActiveLearningOptimizer(
        args.initial_scans,
        args.adaptive_scans,
        args.seed,
        args.candidates,
        args.out,
        device=args.device,
        experiment_id=args.experiment_id,
        timeout=args.timeout,
    )
    gate = SubmissionGate(args.control_dir or args.out / ".dispatcher" / "cli")
    queue = ExperimentQueue(manager, optimizer.experiment_id)
    if args.control_dir is None:
        gate.marker.unlink(missing_ok=True)
    run_uids: list[str] = []
    completed = False

    def evaluate(uid: str, suggestions: list[dict]) -> list[dict]:
        suggestion = suggestions[0]
        optimizer.state.stage("waiting_for_data", run_uid=uid)
        outcomes = read_outcomes(
            client,
            uid,
            suggestion,
            args.timeout,
            device=args.device,
            experiment_id=optimizer.experiment_id,
        )
        optimizer.state.stage("processing", run_uid=uid)
        run_uids.append(uid)
        LOG.info("Read run %s from %s", uid, args.device)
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
        transport = ControlledClient(manager, dispatcher, gate, args.stop_event)
        problem = QueueserverOptimizationProblem(
            optimizer=optimizer,
            actuators=[],
            sensors=[],
            evaluation_function=evaluate,
            acquisition_plan="biologic_cv_suggestions",
            acquisition_plan_kwargs={
                "detector": args.device,
                "experiment_id": optimizer.experiment_id,
                "timeout": args.timeout,
            },
            acquisition_run_filter=lambda start: (
                start.get("optimizer_experiment") == optimizer.experiment_id
            ),
        )
        runner = QueueserverOptimizationRunner(problem, transport)
        time.sleep(1)  # Allow the SUB socket handshake before a fast simulation.
        if not original_autostart:
            checked_reply(manager.queue_autostart(enable=True))
        for _ in range(args.initial_scans + args.adaptive_scans):
            if gate.requested() or args.stop_event.is_set():
                raise StopRequested()
            future = runner.run(iterations=1, num_points=1)
            wait_for_scan(future, runner, queue, gate, args.stop_event, args.timeout)
        completed = True
    except StopRequested:
        interrupted = True
        LOG.info("Stopped before submitting another scan")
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
                try:
                    queue.cancel_waiting()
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
                LOG.info(
                    "Saved %s experiment state: %s", "completed" if completed else "partial", path
                )
                LOG.info("Host output: experiment_models/%s", path.name)
            except BaseException as exc:
                error = error or str(exc) or type(exc).__name__
                completed = False
                raise
            finally:
                if not completed:
                    optimizer.state.publish(
                        status="interrupted" if interrupted else "failed",
                        error=error
                        if interrupted
                        else (error or "Optimizer stopped before completing the experiment."),
                        note="Stopped before submitting another scan." if interrupted else None,
                    )
                optimizer.state.close()

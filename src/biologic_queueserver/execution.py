"""Lightweight execution contract shared by the dispatcher and optimizer."""

import fcntl
import math
from contextlib import contextmanager
from pathlib import Path

DEVICES = (
    {"id": "biologic.queue", "label": "BioLogic"},
    {"id": "simulation_biologic.queue", "label": "BioLogic (simulation)"},
)
OPTIONS = {
    "initial_scans": {"label": "Initial scans", "default": 8, "min": 2, "max": 100},
    "adaptive_scans": {"label": "Adaptive scans", "default": 8, "min": 1, "max": 100},
    "candidates": {"label": "Candidate pool", "default": 128, "min": 1, "max": 4096},
    "seed": {"label": "Random seed", "default": 42, "min": 0, "max": 2**32 - 2},
    "timeout": {"label": "Acquisition timeout (seconds)", "default": 180, "min": 1, "max": 86400},
}
FIXED_SETTINGS = {
    "potential_bounds_v": [-1, 1],
    "minimum_window_width_v": 0.1,
    "scan_rate_v_per_second": 0.1,
    "step_size_v": 0.002,
    "cycles": 1,
    "final_potential": "initial potential",
}

CV_OPTIONS = {
    "initial_potential": {"label": "Initial potential (V)", "default": 0, "min": -1, "max": 1},
    "upper_vertex_potential": {"label": "Upper vertex (V)", "default": 1, "min": -1, "max": 1},
    "lower_vertex_potential": {"label": "Lower vertex (V)", "default": -1, "min": -1, "max": 1},
    "final_potential": {"label": "Final potential (V)", "default": 0, "min": -1, "max": 1},
    "scan_rate": {"label": "Scan rate (V/s)", "default": 0.1, "min": 0.000001, "max": 1000},
    "step_size": {"label": "Step size (V)", "default": 0.002, "min": 0.000001, "max": 1},
    "cycles": {"label": "Cycles", "default": 1, "min": 1, "max": 100000},
    "timeout": OPTIONS["timeout"],
}


def validate_cv_settings(settings):
    if not isinstance(settings, dict) or set(settings) != {"device", *CV_OPTIONS}:
        raise ValueError("Provide a device and exactly the supported CV settings.")
    if settings["device"] not in [device["id"] for device in DEVICES]:
        raise ValueError("Select a supported BioLogic device.")
    for name, spec in CV_OPTIONS.items():
        value = settings[name]
        if (type(value) not in ((int,) if name == "cycles" else (int, float))
                or not math.isfinite(value) or not spec["min"] <= value <= spec["max"]):
            raise ValueError(f"{spec['label']} must be between {spec['min']} and {spec['max']}.")
    low, high = settings["lower_vertex_potential"], settings["upper_vertex_potential"]
    if low >= high or not all(low <= settings[key] <= high for key in
                              ("initial_potential", "final_potential")):
        raise ValueError("The lower vertex must be below the upper vertex, and initial and final potentials must lie between them.")
    return dict(settings)


def checked_reply(reply: dict) -> dict:
    if not reply.get("success", True):
        raise RuntimeError(f"QueueServer request failed: {reply}")
    return reply


def preflight(manager) -> dict:
    status = checked_reply(manager.status())
    if not status.get("worker_environment_exists"):
        raise RuntimeError("Open the QueueServer environment first.")
    if (
        status.get("manager_state") != "idle"
        or status.get("items_in_queue") != 0
        or status.get("running_item_uid")
    ):
        raise RuntimeError("An idle worker and an empty QueueServer queue are required.")
    mode = status.get("plan_queue_mode", {})
    if mode.get("loop") or mode.get("ignore_failures"):
        raise RuntimeError("Disable queue loop and ignore_failures modes first.")
    return status


class ExperimentQueue:
    """Inspect and remove only this experiment's plans, including requeued failures.

    QueueServer assigns a new item UID when a failed plan is requeued. Ownership
    therefore follows the plan's experiment ID rather than the original item UID.
    Removing by UID is atomic and cannot remove a plan that has started running.
    """

    def __init__(self, manager, experiment_id):
        self.manager = manager
        self.experiment_id = experiment_id

    def owns(self, item):
        return bool(
            item
            and item.get("name") == "biologic_cv_suggestions"
            and item.get("kwargs", {}).get("experiment_id") == self.experiment_id
        )

    def view(self):
        reply = checked_reply(self.manager.queue_get())
        return (
            [item for item in reply["items"] if self.owns(item)],
            self.owns(reply.get("running_item")),
        )

    def cancel_waiting(self):
        waiting, _ = self.view()
        removed = False
        for item in waiting:
            reply = self.manager.item_remove(uid=item["item_uid"])
            if not reply.get("success", True):
                # The worker may have taken it since queue_get. Let a running
                # acquisition finish; never fall back to clearing the queue.
                remaining, _ = self.view()
                if any(other["item_uid"] == item["item_uid"] for other in remaining):
                    checked_reply(reply)
            else:
                removed = True
        return removed


def validate_settings(settings: dict) -> dict:
    if not isinstance(settings, dict) or set(settings) != {"device", *OPTIONS}:
        raise ValueError("Provide a device and exactly the supported experiment settings.")
    if settings["device"] not in [device["id"] for device in DEVICES]:
        raise ValueError("Select a supported BioLogic device.")
    for name, spec in OPTIONS.items():
        value = settings[name]
        types = (int, float) if name == "timeout" else (int,)
        if (
            type(value) not in types
            or not spec["min"] <= value <= spec["max"]
            or not math.isfinite(value)
        ):
            raise ValueError(f"{spec['label']} must be between {spec['min']} and {spec['max']}.")
    return dict(settings)


class StopRequested(Exception):
    """The user stopped execution before another scan was submitted."""


class SubmissionGate:
    """Serialize stop requests and scan submission across processes.

    Selection never holds this lock. Once request() returns, no new submission
    can begin; a submission that already holds the lock is allowed to finish.
    """

    def __init__(self, directory: Path):
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)
        self.marker = directory / "stop"

    @contextmanager
    def locked(self):
        with (self.directory / "submission.lock").open("a") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)

    def requested(self):
        return self.marker.exists()

    def request(self):
        with self.locked():
            self.marker.touch()

    @contextmanager
    def submission(self):
        with self.locked():
            if self.requested():
                raise StopRequested()
            yield

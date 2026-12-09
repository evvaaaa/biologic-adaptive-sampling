"""Atomic monitoring snapshots, independent of plotting or dashboard availability."""

import copy
import json
import logging
import threading
import time
from pathlib import Path

LOG = logging.getLogger(__name__)


def save_json(path: Path, value: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")
    temporary.replace(path)


class ExperimentState:
    """One writer lock covers lifecycle updates and the independent heartbeat."""

    def __init__(self, output: Path, experiment_id: str, config: dict):
        output.mkdir(parents=True, exist_ok=True)
        self.path = output / f"{experiment_id}.runs.json"
        self.heartbeat_path = output / f"{experiment_id}.heartbeat.json"
        self.lock = threading.RLock()
        self.stopped = threading.Event()
        self.thread = None
        now = time.time()
        self.data = {
            "schema_version": 1,
            "experiment_id": experiment_id,
            "name": f"simulation-active-learning-{experiment_id}",
            "revision": 0,
            "created_at": now,
            "updated_at": now,
            "status": "starting",
            "completed": False,
            "config": config,
            "units": {"potential": "V", "current": "µA", "scan_seconds": "s"},
            "records": [],
            "current_trial": None,
            "error": None,
        }
        self.publish()

    def publish(self, **changes) -> None:
        with self.lock:
            if self.data["status"] in {"completed", "failed", "interrupted"}:
                return  # A late acquisition callback cannot overwrite terminal state.
            self.data.update(copy.deepcopy(changes))
            self.data["revision"] += 1
            self.data["updated_at"] = time.time()
            self.data["completed"] = self.data["status"] == "completed"
            save_json(self.path, self.data)

    def stage(self, status: str, **trial_changes) -> None:
        with self.lock:
            current = copy.deepcopy(self.data["current_trial"])
            if current is not None:
                current.update(trial_changes)
                current["stage"] = status
            self.publish(status=status, current_trial=current)

    def start_heartbeat(self) -> None:
        def beat():
            while not self.stopped.is_set():
                try:
                    save_json(
                        self.heartbeat_path,
                        {
                            "experiment_id": self.data["experiment_id"],
                            "time": time.time(),
                        },
                    )
                except OSError:
                    LOG.exception("Cannot write optimizer heartbeat")
                self.stopped.wait(3)

        self.thread = threading.Thread(target=beat, name="experiment-heartbeat", daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.stopped.set()
        if self.thread is not None:
            self.thread.join(timeout=5)

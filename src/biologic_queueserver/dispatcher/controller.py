"""Persisted, single-experiment supervisor; never imports model libraries."""

import copy
import fcntl
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from ..control_http import ControlError
from ..execution import (
    DEVICES,
    CV_OPTIONS,
    FIXED_SETTINGS,
    OPTIONS,
    ExperimentQueue,
    SubmissionGate,
    checked_reply,
    preflight,
    validate_settings,
    validate_cv_settings,
)
from ..optimizer.state import save_json

ACTIVE = {"starting", "running", "stopping", "unknown"}
TERMINAL = {"completed", "interrupted", "failed"}


def operation_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{32}", value):
        raise ValueError("Invalid operation identifier.")
    return value


class Controller:
    def __init__(self, output: Path, manager, *, popen=subprocess.Popen):
        self.output = output
        self.directory = output / ".dispatcher"
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lease = (self.directory / "service.lock").open("a")
        try:
            fcntl.flock(self.lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.lease.close()
            raise RuntimeError("Another dispatcher owns this experiment directory.") from None
        self.manager = manager
        self.popen = popen
        self.lock = threading.RLock()
        self.process = None
        self.log_thread = None
        self.job = None
        self.snapshot_signature = None
        self.snapshot_cache = None
        self.closing = False
        self.log = RotatingFileHandler(
            self.directory / "optimizer.log", maxBytes=1024 * 1024, backupCount=2
        )
        self.log.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        current = self.directory / "current.json"
        if current.exists():
            self.job = json.loads(current.read_text())
            operation_id(self.job["operation_id"])
            if self.job["status"] in ACTIVE:
                # Do not adopt or replay a child after restart. A surviving child
                # sees this marker before it can submit another acquisition.
                SubmissionGate(self.job_directory).request()
                self.job.update(
                    status="unknown",
                    stop_requested=True,
                    error=(
                        "Dispatcher restarted. Inspect QueueServer, then resolve this operation."
                    ),
                )
                self._save()

    @property
    def job_directory(self):
        return self.directory / "operations" / self.job["operation_id"]

    def _save(self):
        self.job["updated_at"] = time.time()
        save_json(self.job_directory / "state.json", self.job)
        save_json(self.directory / "current.json", self.job)

    def _snapshot(self):
        if not self.job:
            return None
        try:
            path = self.output / f"{self.job['experiment_id']}.runs.json"
            stat = path.stat()
            signature = (path, stat.st_mtime_ns, stat.st_size)
            if signature != self.snapshot_signature:
                self.snapshot_cache = json.loads(path.read_text())
                self.snapshot_signature = signature
            return self.snapshot_cache
        except FileNotFoundError:
            return None

    def _refresh(self):
        if self.process is None:
            return
        code = self.process.poll()
        snapshot = self._snapshot()
        if code is None:
            if snapshot and self.job["status"] == "starting":
                self.job["status"] = "running"
                self._save()
            return
        self.process = None
        if self.log_thread:
            self.log_thread.join(timeout=1)
        status = snapshot.get("status") if snapshot else None
        if code == 0 and status in TERMINAL:
            self.job.update(status=status, error=snapshot.get("error"))
        else:
            self.job.update(
                status="unknown" if snapshot and status not in TERMINAL else "failed",
                error=(snapshot or {}).get("error")
                or (
                    f"Optimizer exited with code {code}. Inspect QueueServer and dispatcher logs; "
                    "queued or running acquisitions were left untouched."
                ),
            )
        self.job["returncode"] = code
        self._save()

    def _public_job(self):
        if not self.job:
            return None
        result = copy.deepcopy(self.job)
        snapshot = self._snapshot()
        result.update(
            snapshot_ready=snapshot is not None,
            stage=snapshot.get("status", "starting") if snapshot else "starting",
            count=len(snapshot["records"]) if snapshot else 0,
            requested=sum(self.job["settings"][key] for key in ("initial_scans", "adaptive_scans")),
            current_trial=snapshot.get("current_trial") if snapshot else None,
        )
        return result

    def status(self):
        with self.lock:
            self._refresh()
            try:
                status = checked_reply(self.manager.status())
                queue = {
                    "connected": True,
                    **{
                        key: status.get(key)
                        for key in (
                            "worker_environment_exists",
                            "manager_state",
                            "items_in_queue",
                            "running_item_uid",
                            "plan_queue_mode",
                            "queue_autostart_enabled",
                        )
                    },
                }
            except Exception as exc:
                queue = {"connected": False, "error": str(exc)}
            active = bool(self.job and self.job["status"] in ACTIVE)
            idle = queue.get("manager_state") == "idle"
            empty = queue.get("items_in_queue") == 0 and not queue.get("running_item_uid")
            exists = queue.get("worker_environment_exists", False)
            mode = queue.get("plan_queue_mode") or {}
            waiting = False
            if self.job and queue.get("items_in_queue"):
                try:
                    waiting = bool(
                        ExperimentQueue(self.manager, self.job["experiment_id"]).view()[0]
                    )
                except Exception as exc:
                    queue.update(connected=False, error=str(exc))
            return {
                "devices": DEVICES,
                "options": OPTIONS,
                "cv_options": CV_OPTIONS,
                "fixed_settings": FIXED_SETTINGS,
                "queue": queue,
                "operation": self._public_job(),
                "actions": {
                    "start": not self.closing
                    and queue.get("connected", False)
                    and not active
                    and idle
                    and exists
                    and empty
                    and not mode.get("loop")
                    and not mode.get("ignore_failures"),
                    "scan": not self.closing and queue.get("connected", False)
                    and not active and idle and exists and empty
                    and not mode.get("loop") and not mode.get("ignore_failures"),
                    "open": not self.closing and not active and idle and not exists,
                    "close": not self.closing and not active and idle and exists and empty,
                    "stop": bool(
                        self.job and (self.job["status"] in {"starting", "running"} or waiting)
                    ),
                    "resolve": bool(self.job and self.job["status"] == "unknown"),
                },
            }

    def _drain(self, stream):
        # Always drain the pipe, including after a logging failure. Output cannot
        # fill a pipe and stall model execution; each record is bounded to 4 KiB.
        with stream:
            while chunk := stream.read(4096):
                try:
                    self.log.handle(
                        logging.LogRecord(
                            "optimizer",
                            logging.INFO,
                            "",
                            0,
                            chunk.decode(errors="replace").rstrip(),
                            (),
                            None,
                        )
                    )
                except OSError:
                    logging.getLogger(__name__).exception("Cannot write optimizer log")

    def start(self, payload):
        if set(payload) != {"operation_id", "settings"}:
            raise ValueError("Provide operation_id and settings.")
        identifier = operation_id(payload["operation_id"])
        settings = validate_settings(payload["settings"])
        with self.lock:
            self._refresh()
            previous = self.directory / "operations" / identifier / "state.json"
            if previous.exists():
                saved = json.loads(previous.read_text())
                if saved["settings"] != settings:
                    raise ControlError(409, "This operation identifier has different settings.")
                return saved  # A retry cannot start a second experiment.
            if any(self.output.glob(f"{identifier}.*.json")):
                raise ControlError(409, "This identifier already belongs to a saved experiment.")
            if self.closing or self.job and self.job["status"] in ACTIVE:
                raise ControlError(409, "An experiment is active or requires reconciliation.")
            try:
                status = preflight(self.manager)
            except RuntimeError as exc:
                raise ControlError(409, str(exc)) from exc
            now = time.time()
            self.job = {
                "operation_id": identifier,
                "experiment_id": identifier,
                "settings": settings,
                "status": "starting",
                "stop_requested": False,
                "created_at": now,
                "updated_at": now,
                "error": None,
                "original_autostart": status.get("queue_autostart_enabled", False),
            }
            self.job_directory.mkdir(parents=True)
            self._save()  # Persist identity before launching any child.
            command = [
                sys.executable,
                "-m",
                "biologic_queueserver.optimizer",
                "--out",
                str(self.output),
                "--experiment-id",
                identifier,
                "--control-dir",
                str(self.job_directory),
            ]
            for name, value in settings.items():
                command.extend(["--" + name.replace("_", "-"), str(value)])
            # Pass the already-held lease to the child. Recovery sees it even
            # before Python starts, including a crash immediately after spawn.
            try:
                with (self.job_directory / "runner.lock").open("a") as lease:
                    fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    command.extend(["--lease-fd", str(lease.fileno())])
                    env = dict(os.environ)
                    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
                        env[name] = os.getenv("OPTIMIZER_THREADS", "2")
                    self.process = self.popen(
                        command,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        env=env,
                        pass_fds=(lease.fileno(),),
                        start_new_session=True,
                    )
                self.log_thread = threading.Thread(
                    target=self._drain,
                    args=(self.process.stdout,),
                    daemon=True,
                    name="optimizer-log",
                )
                self.log_thread.start()
            except Exception as exc:
                self.job.update(status="failed", error=f"Could not launch optimizer: {exc}")
                self._save()
                raise ControlError(503, self.job["error"]) from exc
            return copy.deepcopy(self.job)

    def scan(self, payload):
        if set(payload) != {"operation_id", "settings"}:
            raise ValueError("Provide operation_id and settings.")
        identifier = operation_id(payload["operation_id"])
        settings = validate_cv_settings(payload["settings"])
        with self.lock:
            self._refresh()
            path = self.directory / "scans" / f"{identifier}.json"
            if path.exists():
                saved = json.loads(path.read_text())
                if saved["settings"] != settings:
                    raise ControlError(409, "This scan identifier has different settings.")
                if saved["status"] != "submitted":
                    raise ControlError(409, "Scan submission is uncertain. Inspect QueueServer before submitting again.")
                return saved
            if self.closing or self.job and self.job["status"] in ACTIVE:
                raise ControlError(409, "An experiment is active or requires reconciliation.")
            try:
                status = preflight(self.manager)
            except RuntimeError as exc:
                raise ControlError(409, str(exc)) from exc
            path.parent.mkdir(parents=True, exist_ok=True)
            saved = {"operation_id": identifier, "settings": settings, "status": "submitting"}
            save_json(path, saved)
            kwargs = {key: value for key, value in settings.items() if key != "device"}
            kwargs.update(detector=settings["device"], md={"dashboard_scan_id": identifier})
            checked_reply(self.manager.item_add({"item_type": "plan", "name": "biologic_cv", "kwargs": kwargs}))
            if not status.get("queue_autostart_enabled"):
                checked_reply(self.manager.queue_start())
            saved["status"] = "submitted"
            save_json(path, saved)
            return saved

    def stop(self, payload):
        with self.lock:
            self._refresh()
            if set(payload) != {"operation_id"}:
                raise ValueError("Provide operation_id.")
            if not self.job or operation_id(payload["operation_id"]) != self.job["operation_id"]:
                raise ControlError(409, "This is not the current operation.")
            SubmissionGate(self.job_directory).request()
            self.job["stop_requested"] = True
            if self.job["status"] in {"starting", "running"}:
                self.job["status"] = "stopping"
            self._save()
            # Also works after a failed/old runner has exited. Preserve the
            # failure and its saved history while releasing its queued retry.
            if ExperimentQueue(self.manager, self.job["experiment_id"]).cancel_waiting():
                (self.job_directory / "scan_cancelled").touch()
            return copy.deepcopy(self.job)

    def environment(self, action, payload):
        if payload:
            raise ValueError("Environment controls take an empty JSON object.")
        with self.lock:
            self._refresh()
            if self.closing or self.job and self.job["status"] in ACTIVE:
                raise ControlError(409, "Resolve or stop the active experiment first.")
            status = checked_reply(self.manager.status())
            if status.get("manager_state") != "idle":
                raise ControlError(409, "QueueServer is busy.")
            exists = status.get("worker_environment_exists", False)
            if action == "open":
                reply = {"success": True} if exists else self.manager.environment_open()
            elif action == "close":
                if status.get("items_in_queue") or status.get("running_item_uid"):
                    raise ControlError(409, "Cannot close a worker with queued or running work.")
                reply = self.manager.environment_close() if exists else {"success": True}
            else:
                raise ValueError("Unknown environment action.")
            return checked_reply(reply)

    def resolve(self, payload):
        with self.lock:
            if set(payload) != {"operation_id"}:
                raise ValueError("Provide operation_id.")
            if not self.job or operation_id(payload["operation_id"]) != self.job["operation_id"]:
                raise ControlError(409, "This is not the current operation.")
            if self.job["status"] != "unknown":
                raise ControlError(409, "Only an uncertain operation can be resolved.")
            with (self.job_directory / "runner.lock").open("a") as lease:
                try:
                    fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise ControlError(
                        409, "The previous optimizer is still shutting down."
                    ) from None
                status = checked_reply(self.manager.status())
                if (
                    status.get("manager_state") != "idle"
                    or status.get("items_in_queue") != 0
                    or status.get("running_item_uid")
                ):
                    raise ControlError(
                        409, "Inspect QueueServer; it must be idle with an empty queue."
                    )
                checked_reply(self.manager.queue_autostart(enable=self.job["original_autostart"]))
                snapshot = self._snapshot()
                if snapshot and snapshot["status"] not in TERMINAL:
                    snapshot.update(
                        status="interrupted",
                        completed=False,
                        error=("Dispatcher restarted; reconciled without replaying acquisition."),
                        updated_at=time.time(),
                        revision=snapshot["revision"] + 1,
                    )
                    save_json(self.output / f"{self.job['experiment_id']}.runs.json", snapshot)
                    save_json(
                        self.output / f"{self.job['experiment_id']}.interrupted.json", snapshot
                    )
                self.job.update(
                    status=snapshot["status"] if snapshot else "interrupted",
                    error=(
                        snapshot.get("error")
                        if snapshot
                        else "Interrupted before a snapshot was saved."
                    ),
                )
                self._save()
            return copy.deepcopy(self.job)

    def shutdown(self):
        with self.lock:
            self.closing = True
            if self.process and self.process.poll() is None:
                self.stop({"operation_id": self.job["operation_id"]})

    def close(self):
        if self.log_thread and (self.process is None or self.process.poll() is not None):
            self.log_thread.join(timeout=1)
        self.log.close()
        self.lease.close()

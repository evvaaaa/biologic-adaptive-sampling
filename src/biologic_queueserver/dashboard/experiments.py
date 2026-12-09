"""Validated discovery and caching of versioned experiment snapshots."""

import json
import math
import re
import threading
import time
from pathlib import Path

from .analytics import PARAMETERS

ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
STATUSES = {
    "starting",
    "selecting",
    "submitting",
    "acquiring",
    "waiting_for_data",
    "processing",
    "ready",
    "completed",
    "failed",
    "interrupted",
    "unknown",
}


def identifier(value: str) -> str:
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError("Invalid experiment or run identifier.")
    return value


def read_json(path: Path) -> dict:
    def invalid(value):
        raise ValueError(f"Non-finite JSON value: {value}")

    data = json.loads(path.read_text(), parse_constant=invalid)
    if not isinstance(data, dict):
        raise ValueError("Snapshot must be a JSON object.")
    return data


def validate_surface(surface: dict, record_count: int, voltage: list) -> None:
    """Reject stale or malformed posterior grids before constructing figures."""
    if not isinstance(surface, dict) or type(surface.get("record_count")) is not int:
        raise ValueError("Invalid response surface metadata.")
    if surface["record_count"] != record_count or record_count == 0:
        raise ValueError("Response surface must describe all recorded scans.")
    axes = []
    for key in ("initial_potential", "measurement_potential"):
        axis = surface.get(key)
        if (
            not isinstance(axis, list)
            or len(axis) < 2
            or any(type(x) not in (int, float) or not math.isfinite(x) for x in axis)
            or any(a >= b for a, b in zip(axis, axis[1:], strict=False))
        ):
            raise ValueError("Expected increasing finite response surface axes.")
        axes.append(axis)
    if axes[1] != voltage:
        raise ValueError("Response surface must use the experiment voltage grid.")
    for key in ("mean", "std"):
        matrix = surface.get(key)
        if (
            not isinstance(matrix, list)
            or len(matrix) != len(axes[0])
            or any(
                not isinstance(row, list)
                or len(row) != len(axes[1])
                or any(
                    type(value) not in (int, float)
                    or not math.isfinite(value)
                    or (key == "std" and value < 0)
                    for value in row
                )
                for row in matrix
            )
        ):
            raise ValueError("Invalid response surface mean or standard deviation.")


def validate(data: dict, experiment_id: str) -> dict:
    if data.get("schema_version") not in (1, 2):
        raise ValueError(f"Unsupported snapshot schema: {data.get('schema_version')}")
    if data.get("experiment_id") != experiment_id:
        raise ValueError("Snapshot experiment ID does not match its filename.")
    if not isinstance(data.get("name"), str):
        raise ValueError("Expected an experiment name.")
    if data.get("error") is not None and not isinstance(data["error"], str):
        raise ValueError("Expected textual error details.")
    if not isinstance(data.get("status"), str) or data["status"] not in STATUSES:
        raise ValueError("Unknown experiment status.")
    if type(data.get("revision")) is not int or data["revision"] < 0:
        raise ValueError("Snapshot revision must be a nonnegative integer.")
    for key in ("created_at", "updated_at"):
        if not isinstance(data.get(key), (int, float)) or not math.isfinite(data[key]):
            raise ValueError(f"Invalid {key} timestamp.")
    config = data.get("config")
    if not isinstance(config, dict):
        raise ValueError("Expected experiment configuration.")
    grid = config.get("voltage_grid")
    if (
        not isinstance(grid, list)
        or not grid
        or any(not isinstance(x, (int, float)) or not math.isfinite(x) for x in grid)
        or any(a >= b for a, b in zip(grid, grid[1:], strict=False))
    ):
        raise ValueError("Expected an increasing finite voltage grid.")
    for key in ("initial_scans", "adaptive_scans"):
        if type(config.get(key)) is not int or config[key] < 0:
            raise ValueError(f"Invalid scan budget: {key}")
    records = data.get("records")
    if not isinstance(records, list):
        raise ValueError("Expected trial records.")
    seen = set()
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("Invalid trial record.")
        trial = record.get("trial")
        if type(trial) is not int or trial < 0 or trial in seen:
            raise ValueError("Trial IDs must be unique nonnegative integers.")
        seen.add(trial)
        parameters = record.get("parameters", {})
        if not isinstance(parameters, dict) or any(
            not isinstance(parameters.get(key), (int, float)) or not math.isfinite(parameters[key])
            for key in PARAMETERS
        ):
            raise ValueError("Expected finite scan parameters.")
        outcomes = record.get("outcomes")
        if not isinstance(outcomes, dict) or any(
            value is not None and (not isinstance(value, (int, float)) or not math.isfinite(value))
            for value in outcomes.values()
        ):
            raise ValueError("Expected finite measured outcomes or null gaps.")
        if record.get("phase", "not recorded") not in {"space-filling", "adaptive", "not recorded"}:
            raise ValueError("Invalid scan phase.")
        for key in ("expected_reduction_per_second", "expected_variance_reduction"):
            value = record.get(key)
            if value is not None and (
                not isinstance(value, (int, float)) or not math.isfinite(value)
            ):
                raise ValueError("Invalid selection diagnostic.")
        if record.get("run_uid") is not None:
            identifier(record["run_uid"])
    if data.get("response_surface") is not None:
        validate_surface(data["response_surface"], len(records), grid)
    current = data.get("current_trial")
    if current is not None:
        if not isinstance(current, dict) or type(current.get("trial")) is not int:
            raise ValueError("Invalid current trial.")
        if current.get("run_uid") is not None:
            identifier(current["run_uid"])
    if data["status"] == "completed" and len(records) != sum(
        config[key] for key in ("initial_scans", "adaptive_scans")
    ):
        raise ValueError("Completed snapshot does not contain its requested scan budget.")
    if data["schema_version"] == 2:
        policy = data.get("policy")
        if not isinstance(policy, dict) or type(policy.get("next_trial_id")) is not int:
            raise ValueError("Expected versioned optimizer policy state.")
        if policy["next_trial_id"] < 0 or any(trial >= policy["next_trial_id"] for trial in seen):
            raise ValueError("Next trial ID must follow recorded trial IDs.")
        candidates = policy.get("remaining_candidates")
        if not isinstance(candidates, list) or any(
            not isinstance(candidate, dict)
            or any(
                type(candidate.get(key)) not in (int, float) or not math.isfinite(candidate[key])
                for key in PARAMETERS
            )
            for candidate in candidates
        ):
            raise ValueError("Expected finite remaining candidate parameters.")
        reference = policy.get("reference_points")
        if (
            not isinstance(reference, list)
            or not reference
            or any(
                not isinstance(point, list)
                or len(point) != 2
                or any(
                    type(value) not in (int, float)
                    or not math.isfinite(value)
                    or not 0 <= value <= 1
                    for value in point
                )
                for point in reference
            )
        ):
            raise ValueError("Expected normalized two-dimensional integration reference points.")
        if not isinstance(data.get("provenance"), dict):
            raise ValueError("Expected experiment provenance.")
    return data


class Experiments:
    def __init__(self, directory: Path):
        self.directory = directory
        self.lock = threading.RLock()
        self.cache: dict[str, tuple[tuple, dict]] = {}

    def _paths(self, experiment_id: str) -> list[Path]:
        identifier(experiment_id)
        return [
            self.directory / f"{experiment_id}.{suffix}.json"
            for suffix in ("runs", "completed", "failed", "interrupted")
        ]

    def load(self, experiment_id: str) -> dict:
        paths = self._paths(experiment_id)
        # Never follow symlinks out of the configured catalog.
        if any(p.is_symlink() for p in paths):
            raise ValueError("Symlinked experiment files are not supported.")
        signature = tuple(
            (p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in paths if p.exists()
        )
        if not signature:
            raise KeyError(experiment_id)
        with self.lock:
            cached = self.cache.get(experiment_id)
            if cached and cached[0] == signature:
                return cached[1]
            snapshot = next(path for path in paths if path.exists())
            data = validate(read_json(snapshot), experiment_id)
            if len(self.cache) >= 128:
                self.cache.pop(next(iter(self.cache)))
            self.cache[experiment_id] = signature, data
            return data

    def state(self, experiment: dict) -> dict:
        keys = (
            "experiment_id",
            "name",
            "revision",
            "created_at",
            "updated_at",
            "status",
            "current_trial",
            "error",
            "note",
        )
        result = {key: experiment.get(key) for key in keys}
        result["count"] = sum(
            r.get("status", "COMPLETED") == "COMPLETED" for r in experiment["records"]
        )
        result["requested"] = sum(
            experiment["config"][key] for key in ("initial_scans", "adaptive_scans")
        )
        result["freshness"] = "historical"
        if experiment["status"] not in {"completed", "failed", "interrupted", "unknown"}:
            result["freshness"] = "unknown"
            heartbeat = self.directory / f"{experiment['experiment_id']}.heartbeat.json"
            try:
                if not heartbeat.is_symlink():
                    beat = read_json(heartbeat)
                    if (
                        beat.get("experiment_id") == experiment["experiment_id"]
                        and 0 <= time.time() - beat["time"] < 15
                    ):
                        result["freshness"] = "live"
            except (OSError, ValueError, KeyError, TypeError):
                pass
        return result

    def search(self, query: str = "", offset: int = 0) -> dict:
        if offset < 0:
            raise ValueError("offset must be nonnegative.")
        ids = {
            p.name.removesuffix(f".{suffix}.json")
            for suffix in ("runs", "completed", "failed", "interrupted")
            for p in self.directory.glob(f"*.{suffix}.json")
        }
        items, errors = [], []
        for experiment_id in ids:
            try:
                data = self.load(experiment_id)
                if query.casefold() in json.dumps(data).casefold():
                    items.append(self.state(data))
            except (ValueError, KeyError, OSError, TypeError) as exc:
                errors.append({"experiment_id": experiment_id, "error": str(exc)})
        items.sort(key=lambda item: (item["created_at"], item["experiment_id"]), reverse=True)
        return {"experiments": items[offset : offset + 20], "total": len(items), "errors": errors}

"""Validated snapshot discovery and cached compatibility with older Ax exports."""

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


def validate(data: dict, experiment_id: str) -> dict:
    if data.get("schema_version") != 1:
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
            for suffix in ("runs", "completed", "partial")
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
            manifest = read_json(paths[0]) if paths[0].exists() else None
            if manifest is not None and "schema_version" in manifest:
                data = validate(manifest, experiment_id)
            else:
                data = validate(self._legacy(experiment_id, paths, manifest), experiment_id)
            if len(self.cache) >= 128:
                self.cache.pop(next(iter(self.cache)))
            self.cache[experiment_id] = signature, data
            return data

    def _legacy(self, experiment_id: str, paths: list[Path], manifest: dict | None) -> dict:
        native = next((p for p in paths[1:] if p.exists()), None)
        if native is None and manifest is None:
            raise KeyError(experiment_id)
        config = manifest.get("config") if manifest else None
        records = []
        name = f"simulation-active-learning-{experiment_id}"
        if native is not None:
            # Ax is intentionally loaded only for old exports, never for live polling.
            from ax import Client

            saved = read_json(native)["experiment"]
            config = json.loads(saved["description"])
            name = saved["name"]
            summary = Client.load_from_json_file(str(native)).summarize()
            diagnostics = {r["trial"]: r for r in manifest["records"]} if manifest else {}
            uids = (
                dict(
                    zip(
                        [r["trial"] for r in manifest["records"]],
                        manifest.get("run_uids", []),
                        strict=False,
                    )
                )
                if manifest
                else {}
            )
            rows = (
                summary.sort_values("trial_index").to_dict("records") if not summary.empty else []
            )
            for row in rows:
                trial = int(row["trial_index"])
                records.append(
                    {
                        "trial": trial,
                        "status": row["trial_status"],
                        "parameters": {key: float(row[key]) for key in PARAMETERS},
                        "outcomes": {
                            key: float(value)
                            for key, value in row.items()
                            if (
                                key.startswith("current_")
                                or key in {"mean_current", "scan_seconds"}
                            )
                            and value is not None
                            and math.isfinite(float(value))
                        },
                        "phase": diagnostics.get(trial, {}).get("phase", "not recorded"),
                        "expected_reduction_per_second": diagnostics.get(trial, {}).get(
                            "expected_reduction_per_second"
                        ),
                        "run_uid": uids.get(trial),
                    }
                )
        else:
            uids = manifest.get("run_uids", [])
            records = [
                {**r, "run_uid": uids[i] if i < len(uids) else None}
                for i, r in enumerate(manifest["records"])
            ]
        updated = max(p.stat().st_mtime for p in paths if p.exists())
        completed = bool(
            (native and native.name.endswith(".completed.json"))
            or (manifest and manifest.get("completed"))
        )
        return {
            "schema_version": 1,
            "experiment_id": experiment_id,
            "name": name,
            "revision": max(p.stat().st_mtime_ns for p in paths if p.exists()),
            "created_at": min(p.stat().st_mtime for p in paths if p.exists()),
            "updated_at": updated,
            "status": "completed" if completed else "unknown",
            "completed": completed,
            "config": config,
            "records": records,
            "current_trial": None,
            "error": None,
            "legacy": True,
            "note": "Imported legacy state; missing diagnostics are shown as unavailable.",
        }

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
            for suffix in ("runs", "partial", "completed")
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

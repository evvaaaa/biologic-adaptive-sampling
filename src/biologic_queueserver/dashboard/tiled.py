"""Lazy Tiled access; saved experiments remain available without this backend."""

import json
import threading
import time
from typing import Any

import numpy as np
from tiled.client import from_uri
from tiled.client.container import Container


def _is_cv(start: dict[str, Any]) -> bool:
    techniques = start.get("techniques", [])
    return bool(techniques) and all(item.get("technique") == "CV" for item in techniques)


def _summary(uid: str, metadata: dict[str, Any]) -> dict[str, Any]:
    start = metadata["start"]
    stop = metadata.get("stop", {})
    parameters = [item.get("parameters", {}) for item in start["techniques"]]
    return {
        "uid": uid,
        "time": start["time"],
        "status": stop.get("exit_status", "running"),
        "reason": stop.get("reason", ""),
        "parameters": parameters,
        "label": f"{uid[:8]} | start {parameters[0].get('initial_potential', '?')} V",
    }


class TiledRuns:
    """Search Tiled run metadata and read the original buffered CV channels."""

    def __init__(self, uri: str | None = None, client: Container | None = None):
        self.uri = uri
        self._client = client
        self._curves: dict[str, dict] = {}
        self._lock = threading.RLock()
        self._expires = 0.0
        self._runs: list[tuple[dict[str, Any], str]] = []

    @property
    def client(self):
        if self._client is None:
            if not self.uri:
                raise RuntimeError(
                    "Tiled is not configured. Saved experiment analytics are available."
                )
            client = from_uri(self.uri)
            if not isinstance(client, Container):
                raise TypeError("TILED_URI must target the run catalog.")
            self._client = client
        return self._client

    def invalidate(self, *args: Any) -> None:
        with self._lock:
            self._expires = 0.0

    def search(self, query: str = "", offset: int = 0) -> dict[str, Any]:
        if offset < 0:
            raise ValueError("offset must be nonnegative.")
        with self._lock:
            if time.monotonic() >= self._expires:
                runs = []
                for uid, run in self.client.items():
                    metadata = dict(run.metadata)
                    if _is_cv(metadata.get("start", {})):
                        runs.append(
                            (
                                _summary(uid, metadata),
                                (uid + " " + json.dumps(metadata, sort_keys=True)).casefold(),
                            )
                        )
                self._runs = sorted(runs, key=lambda row: row[0]["time"], reverse=True)
                # Reconcile acquisition writes and Tiled/writer restarts.
                self._expires = time.monotonic() + 5
            matches = [run for run, text in self._runs if query.casefold() in text]
            return {"runs": matches[offset : offset + 20], "total": len(matches)}

    def curve(self, uid: str) -> dict[str, Any]:
        with self._lock:
            return self._curve(uid)

    def _curve(self, uid: str) -> dict[str, Any]:
        if uid in self._curves:
            return self._curves[uid]
        run = self.client[uid]
        metadata = dict(run.metadata)
        if not _is_cv(metadata.get("start", {})):
            raise ValueError("This run is not CV-only.")
        result = {**_summary(uid, metadata), "curves": [], "ready": False}
        if "primary" not in run:
            result["reason"] = result["reason"] or "Waiting for CV data to be written to Tiled."
            return result
        primary = run["primary"]
        for key in primary.metadata["data_keys"]:
            if not key.endswith("-potential-get_data"):
                continue
            prefix = key.removesuffix("-potential-get_data")
            current_key = f"{prefix}-current-get_data"
            if key not in primary or current_key not in primary:
                result["reason"] = "Waiting for paired CV channels in Tiled."
                return result
            potentials = primary[key].read()
            currents = primary[current_key].read()
            if len(potentials) != len(currents):
                raise ValueError("Stored CV channels have different event counts.")
            for index in range(len(potentials)):
                potential = np.asarray(potentials[index], dtype=float)
                current = np.asarray(currents[index], dtype=float)
                if (
                    potential.ndim != 1
                    or current.ndim != 1
                    or not potential.size
                    or potential.shape != current.shape
                    or not np.isfinite(potential).all()
                    or not np.isfinite(current).all()
                ):
                    raise ValueError(
                        "Stored CV channels must be paired, finite, nonempty 1D arrays."
                    )
                result["curves"].append(
                    {
                        "name": f"{prefix} / event {index + 1}",
                        "potential": potential.tolist(),
                        "current": current.tolist(),
                    }
                )
        result["ready"] = bool(result["curves"])
        if not result["ready"]:
            result["reason"] = result["reason"] or "Waiting for buffered CV arrays in Tiled."
        if result["ready"] and result["status"] != "running":
            if len(self._curves) >= 64:
                self._curves.pop(next(iter(self._curves)))
            self._curves[uid] = result
        return result

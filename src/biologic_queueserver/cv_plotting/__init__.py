"""CV web plotter. Reads history and live notifications from Tiled only."""

import json
import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from typing import Any
from urllib.parse import parse_qs, urlsplit

import numpy as np
from bluesky_tiled_plugins.streaming import subscribe_to_streams
from tiled.client import from_uri
from tiled.client.container import Container

_HTML = files(__package__).joinpath("index.html").read_bytes()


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


class CVPlotter:
    """Search Tiled run metadata and read the original buffered CV channels."""

    def __init__(self, client: Container):
        self.client = client
        self._lock = threading.Lock()
        self._expires = 0.0
        self._runs: list[tuple[dict[str, Any], str]] = []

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
                # Reconcile after missed notifications and Tiled/writer restarts.
                self._expires = time.monotonic() + 5
            matches = [run for run, text in self._runs if query.casefold() in text]
            return {"runs": matches[offset : offset + 20], "total": len(matches)}

    def curve(self, uid: str) -> dict[str, Any]:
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
        return result


def make_server(
    plotter: CVPlotter, host: str = "127.0.0.1", port: int = 8080
) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            request = urlsplit(self.path)
            status, content_type = 200, "application/json"
            try:
                query = parse_qs(request.query)
                if request.path == "/":
                    content_type, body = "text/html; charset=utf-8", _HTML
                elif request.path == "/favicon.ico":
                    status, body = 204, b""
                elif request.path == "/api/runs":
                    data = plotter.search(
                        query.get("q", [""])[0], int(query.get("offset", ["0"])[0])
                    )
                    body = json.dumps(data, allow_nan=False).encode()
                elif request.path == "/api/curve":
                    uid = query.get("uid", [""])[0]
                    if not uid or "/" in uid:
                        raise ValueError("A run UID is required.")
                    body = json.dumps(plotter.curve(uid), allow_nan=False).encode()
                else:
                    status, body = 404, b'{"error":"Not found"}'
            except KeyError:
                status, body = 404, b'{"error":"Run or channel not found in Tiled"}'
                logging.getLogger(__name__).exception("Missing Tiled run or channel")
            except ValueError as exc:
                status, body = 400, json.dumps({"error": str(exc)}).encode()
                logging.getLogger(__name__).exception("Invalid CV plot request or data")
            except Exception:
                # HTTP boundary: report upstream failure, never return an empty success.
                logging.getLogger(__name__).exception("Tiled plot request failed")
                status, body = 503, b'{"error":"Cannot read Tiled; see web-plotter logs"}'
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            logging.getLogger(__name__).debug(format, *args)

    return ThreadingHTTPServer((host, port), Handler)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    client = from_uri(os.environ["TILED_URI"])
    if not isinstance(client, Container):
        raise TypeError("TILED_URI must target the run catalog.")
    plotter = CVPlotter(client)
    with (
        subscribe_to_streams(
            client,
            plotter.invalidate,
            streams={"primary": None},
            metadata_filter=_is_cv,
            on_run_stop=plotter.invalidate,
            start=None,
        ),
        make_server(
            plotter,
            os.environ.get("CV_PLOT_HOST", "127.0.0.1"),
            int(os.environ.get("CV_PLOT_PORT", "8080")),
        ) as server,
    ):
        logging.info("CV plotter listening on %s:%s", *server.server_address)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass

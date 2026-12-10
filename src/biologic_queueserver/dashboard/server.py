"""Experiment analytics and a proxy to the independent execution service."""

import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from urllib.parse import parse_qs, urlsplit

from plotly.offline import get_plotlyjs
from plotly.utils import PlotlyJSONEncoder

from ..control_http import ControlError, DispatcherClient, read_body, send_json
from .experiments import Experiments, identifier
from .figures import build_figures
from .reports import COLUMNS, NOTES, render_report
from .tiled import TiledRuns

LOG = logging.getLogger(__name__)


class Dashboard:
    def __init__(self, experiments: Experiments, tiled: TiledRuns, dispatcher_uri=None):
        self.experiments = experiments
        self.tiled = tiled
        self.lock = threading.Lock()
        self.cache = {}
        self.plotly = get_plotlyjs().encode()
        self.dispatcher = DispatcherClient(dispatcher_uri)

    def detail(self, experiment_id: str) -> dict:
        experiment = self.experiments.load(experiment_id)
        signature = (experiment_id, experiment["revision"])
        with self.lock:
            if signature not in self.cache:
                built = build_figures(experiment)
                self.cache = {
                    signature: json.loads(
                        json.dumps(
                            {
                                **experiment,
                                **built,
                                "columns": COLUMNS,
                                "notes": NOTES,
                            },
                            cls=PlotlyJSONEncoder,
                            allow_nan=False,
                        )
                    )
                }
            return self.cache[signature]


def make_server(dashboard: Dashboard, host: str = "127.0.0.1", port: int = 8080):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            try:
                payload = read_body(self, same_origin=True)
                path = urlsplit(self.path).path
                actions = {
                    "/api/control/start": "/start",
                    "/api/control/scan": "/scan",
                    "/api/control/stop": "/stop",
                    "/api/control/resolve": "/resolve",
                    "/api/control/environment/open": "/environment/open",
                    "/api/control/environment/close": "/environment/close",
                }
                if path not in actions:
                    raise ControlError(404, "Not found")
                data = dashboard.dispatcher.request(actions[path], payload)
                status = 200
            except ControlError as exc:
                status, data = exc.status, {"error": str(exc)}
            except Exception:
                LOG.exception("Control request failed")
                status, data = (
                    503,
                    {"error": "Control request failed; refresh status before retrying."},
                )
            send_json(self, status, data)

        def do_GET(self):
            request = urlsplit(self.path)
            query = parse_qs(request.query)
            status, content_type, extra = 200, "application/json", {}
            try:
                experiment_id = query.get("id", [""])[0]

                def offset():
                    return int(query.get("offset", ["0"])[0])

                if request.path == "/healthz":
                    data = {"status": "ok"}
                elif request.path == "/api/control/status":
                    data = dashboard.dispatcher.request("/status")
                elif request.path in {"/", "/app.js", "/dispatcher.js", "/style.css"}:
                    asset, content_type = {
                        "/": ("index.html", "text/html; charset=utf-8"),
                        "/app.js": ("app.js", "application/javascript"),
                        "/dispatcher.js": ("dispatcher.js", "application/javascript"),
                        "/style.css": ("style.css", "text/css"),
                    }[request.path]
                    data = files(__package__).joinpath("static", asset).read_bytes()
                elif request.path == "/plotly.min.js":
                    content_type, data = "application/javascript", dashboard.plotly
                elif request.path == "/api/experiments":
                    data = dashboard.experiments.search(query.get("q", [""])[0], offset())
                elif request.path == "/api/state":
                    data = dashboard.experiments.state(dashboard.experiments.load(experiment_id))
                elif request.path == "/api/experiment":
                    data = dashboard.detail(experiment_id)
                elif request.path == "/api/report":
                    data = render_report(dashboard.experiments.load(experiment_id)).encode()
                    content_type = "text/html; charset=utf-8"
                    extra["Content-Disposition"] = f'attachment; filename="{experiment_id}.html"'
                elif request.path in {"/api/runs", "/api/curve"}:
                    # Tiled failures never prevent serving experiment snapshots.
                    if request.path == "/api/runs":
                        if offset() < 0:
                            raise ValueError("offset must be nonnegative.")
                    else:
                        identifier(query.get("uid", [""])[0])
                    try:
                        data = (
                            dashboard.tiled.search(query.get("q", [""])[0], offset())
                            if request.path == "/api/runs"
                            else dashboard.tiled.curve(query["uid"][0])
                        )
                    except (KeyError, ValueError):
                        raise
                    except Exception as exc:
                        LOG.exception("Tiled request failed")
                        status, data = (
                            503,
                            {
                                "error": "Tiled unavailable; saved analytics still work.",
                                "detail": str(exc),
                            },
                        )
                else:
                    status, data = 404, {"error": "Not found"}
            except ControlError as exc:
                status, data = exc.status, {"error": str(exc)}
            except (KeyError, FileNotFoundError):
                status, data = 404, {"error": "Experiment, run, or channel not found"}
            except (ValueError, TypeError) as exc:
                status, data = 400, {"error": str(exc)}
            except Exception:
                LOG.exception("Dashboard request failed")
                status, data = 500, {"error": "Dashboard request failed; see dashboard logs"}
            body = data if isinstance(data, bytes) else json.dumps(data, allow_nan=False).encode()
            self.send_response(status)
            for key, value in {
                "Content-Type": content_type,
                "Content-Length": str(len(body)),
                "Cache-Control": "no-store",
                **extra,
            }.items():
                self.send_header(key, value)
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, format, *args):
            LOG.debug(format, *args)

    return ThreadingHTTPServer((host, port), Handler)

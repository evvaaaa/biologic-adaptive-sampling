"""Internal dispatcher HTTP API. This port is not published by Compose."""

import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from ..control_http import ControlError, read_body, send_json

LOG = logging.getLogger(__name__)


def make_server(controller, host="127.0.0.1", port=8081):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/healthz":
                send_json(self, 200, {"status": "ok"})
            elif path == "/status":
                self.respond(controller.status)
            else:
                send_json(self, 404, {"error": "Not found"})

        def do_POST(self):
            def execute():
                payload = read_body(self)
                path = urlsplit(self.path).path
                if path == "/start":
                    return controller.start(payload)
                if path == "/scan":
                    return controller.scan(payload)
                if path == "/stop":
                    return controller.stop(payload)
                if path == "/resolve":
                    return controller.resolve(payload)
                if path in {"/environment/open", "/environment/close"}:
                    return controller.environment(path.rsplit("/", 1)[1], payload)
                raise ControlError(404, "Not found")

            self.respond(execute)

        def respond(self, operation):
            try:
                data = operation()
                status = 200
            except ControlError as exc:
                status, data = exc.status, {"error": str(exc)}
            except (ValueError, TypeError) as exc:
                status, data = 400, {"error": str(exc)}
            except Exception:
                LOG.exception("Dispatcher request failed")
                status, data = 503, {"error": "Dispatcher request failed; inspect dispatcher logs."}
            send_json(self, status, data)

        def log_message(self, format, *args):
            LOG.debug(format, *args)

    return ThreadingHTTPServer((host, port), Handler)

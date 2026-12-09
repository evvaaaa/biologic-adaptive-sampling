"""Bounded JSON HTTP helpers for the internal dispatcher and dashboard proxy."""

import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener


class ControlError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def read_body(handler, *, same_origin=False):
    if same_origin:
        origin = handler.headers.get("Origin")
        if origin:
            parsed = urlsplit(origin)
            if parsed.scheme not in {"http", "https"} or parsed.netloc != handler.headers.get(
                "Host"
            ):
                raise ControlError(403, "Cross-origin control requests are not allowed.")
        if handler.headers.get("Sec-Fetch-Site") == "cross-site":
            raise ControlError(403, "Cross-origin control requests are not allowed.")
    if handler.headers.get_content_type() != "application/json":
        raise ControlError(415, "Control requests require application/json.")
    if handler.headers.get("Transfer-Encoding"):
        raise ControlError(400, "Transfer encoding is not supported.")
    try:
        length = int(handler.headers.get("Content-Length", "0"))
        if not 0 < length <= 8192:
            raise ValueError()
        handler.connection.settimeout(5)

        def invalid(value):
            raise ValueError(f"Invalid JSON number: {value}")

        result = json.loads(handler.rfile.read(length), parse_constant=invalid)
        if not isinstance(result, dict):
            raise ValueError()
        return result
    except (ValueError, UnicodeError, TimeoutError) as exc:
        raise ControlError(400, "Provide a JSON object of at most 8192 bytes.") from exc


def send_json(handler, status, data):
    body = json.dumps(data, allow_nan=False).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.end_headers()
    try:
        handler.wfile.write(body)
    except (BrokenPipeError, ConnectionResetError):
        pass


class DispatcherClient:
    def __init__(self, uri):
        self.uri = uri.rstrip("/") if uri else None
        # Internal traffic must not depend on host HTTP proxy settings.
        self.opener = build_opener(ProxyHandler({}))

    def request(self, path, payload=None):
        if not self.uri:
            raise ControlError(503, "Experiment dispatcher is not configured.")
        request = Request(
            self.uri + path,
            data=json.dumps(payload, allow_nan=False).encode() if payload is not None else None,
            headers={"Content-Type": "application/json"},
        )
        try:
            with self.opener.open(request, timeout=12) as response:
                return json.load(response)
        except HTTPError as exc:
            try:
                message = json.load(exc).get("error", "Dispatcher request failed.")
            except (ValueError, AttributeError):
                message = "Dispatcher request failed."
            raise ControlError(exc.code, message) from exc
        except (URLError, OSError, ValueError) as exc:
            raise ControlError(
                503, "Dispatcher unavailable. Refresh status before retrying an action."
            ) from exc

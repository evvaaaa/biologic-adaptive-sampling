"""Receive Bluesky documents over ZMQ and write them to Tiled."""

import asyncio
import os
from pathlib import Path
from typing import Any

from bluesky.callbacks.zmq import RemoteDispatcher
from bluesky_tiled_plugins import TiledWriter
from tiled.client import from_uri
from tiled.client.container import Container


def main() -> None:
    ready = Path("/tmp/tiled-writer-ready")
    ready.unlink(missing_ok=True)
    client = from_uri(os.environ["TILED_URI"], api_key=os.environ["TILED_API_KEY"])
    if not isinstance(client, Container):
        raise TypeError("TILED_URI must target a writable catalog container.")
    writer = TiledWriter(client, batch_size=1)
    dispatcher = RemoteDispatcher(
        os.environ["BLUESKY_ZMQ_SUBSCRIBE"], prefix=b"biologic", strict=True
    )
    dispatcher.subscribe(writer)

    def fail(loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
        loop.default_exception_handler(context)
        ready.unlink(missing_ok=True)
        loop.stop()

    dispatcher.loop.set_exception_handler(fail)
    # RemoteDispatcher creates its SUB socket when start() enters the event loop.
    dispatcher.loop.call_later(1, ready.touch)
    try:
        dispatcher.start()
    finally:
        ready.unlink(missing_ok=True)


if __name__ == "__main__":
    main()

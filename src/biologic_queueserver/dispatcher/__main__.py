"""Serve experiment controls independently of the dashboard and model process."""

import logging
import os
import signal
import threading
import time
from pathlib import Path

from bluesky_queueserver_api.zmq import REManagerAPI

from .controller import Controller
from .server import make_server


def main():
    logging.basicConfig(level=logging.INFO)
    stopping = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stopping.set())
    manager = REManagerAPI(
        zmq_control_addr=os.getenv("QSERVER_CONTROL_ADDRESS", "tcp://queueserver:60615"),
        zmq_info_addr=os.getenv("QSERVER_INFO_ADDRESS", "tcp://queueserver:60625"),
        timeout_recv=3000,
    )
    controller = Controller(Path(os.getenv("DISPATCHER_OUT", "/app/experiment_models")), manager)
    with make_server(
        controller,
        os.getenv("DISPATCHER_HOST", "127.0.0.1"),
        int(os.getenv("DISPATCHER_PORT", "8081")),
    ) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        logging.info("Dispatcher listening on %s:%s", *server.server_address)
        try:
            while not stopping.wait(0.5):
                with controller.lock:
                    controller._refresh()
            controller.shutdown()
            # Keep serving status while the current scan is saved. Docker's stop
            # grace period bounds container shutdown; forced exits are reconciled
            # explicitly after restart, never automatically resumed.
            while controller.process is not None:
                time.sleep(0.5)
                with controller.lock:
                    controller._refresh()
        finally:
            server.shutdown()
            thread.join()
            controller.close()


if __name__ == "__main__":
    main()

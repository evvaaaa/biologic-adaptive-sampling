"""Run adaptive scans with BoTorch and versioned experiment snapshots."""

import argparse
import fcntl
import logging
import os
import re
import signal
import threading
from pathlib import Path

from ..execution import DEVICES, validate_settings

LOG = logging.getLogger(__package__)


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--initial-scans", type=int, default=8)
    parser.add_argument("--adaptive-scans", type=int, default=8)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--candidates", type=int, default=128)
    parser.add_argument("--timeout", type=float, default=180, help="Seconds per acquisition.")
    parser.add_argument("--out", type=Path, default=Path("/app/experiment_models"))
    parser.add_argument(
        "--device",
        choices=[device["id"] for device in DEVICES],
        default="simulation_biologic.queue",
    )
    parser.add_argument("--experiment-id", help="Dispatcher-assigned experiment identifier.")
    parser.add_argument("--control-dir", type=Path, help="Dispatcher lifecycle directory.")
    parser.add_argument("--lease-fd", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        validate_settings(
            {
                name: getattr(args, name)
                for name in (
                    "device",
                    "initial_scans",
                    "adaptive_scans",
                    "seed",
                    "candidates",
                    "timeout",
                )
            }
        )
        if args.experiment_id and not re.fullmatch(r"[a-f0-9]{32}", args.experiment_id):
            raise ValueError("Invalid experiment identifier.")
    except ValueError as exc:
        parser.error(str(exc))
    return args


def main() -> None:
    args = arguments()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    args.out.mkdir(parents=True, exist_ok=True)

    args.stop_event = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: args.stop_event.set())
    # Acquire before importing numerical libraries so recovery can detect a live
    # child even during a slow startup. Never infer ownership from a reused PID.
    directory = args.control_dir or args.out / ".dispatcher" / "cli"
    directory.mkdir(parents=True, exist_ok=True)
    lease = (
        os.fdopen(args.lease_fd, "a")
        if args.lease_fd is not None
        else (directory / "runner.lock").open("a")
    )
    with lease:
        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        import torch

        from .runner import run

        # Small exact GPs are much slower with excessive BLAS thread fan-out.
        torch.set_num_threads(int(os.getenv("OPTIMIZER_THREADS", "2")))
        torch.manual_seed(args.seed)
        run(args)


if __name__ == "__main__":
    main()

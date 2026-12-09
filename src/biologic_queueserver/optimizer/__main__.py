"""Run simulation-only adaptive scans with BoTorch and versioned experiment snapshots."""

import argparse
import logging
import math
from pathlib import Path

LOG = logging.getLogger(__package__)


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--initial-scans", type=int, default=8)
    parser.add_argument("--adaptive-scans", type=int, default=8)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--candidates", type=int, default=128)
    parser.add_argument("--timeout", type=float, default=180, help="Seconds per acquisition.")
    parser.add_argument("--out", type=Path, default=Path("/app/experiment_models"))
    args = parser.parse_args()
    if args.initial_scans < 2 or args.adaptive_scans < 1 or args.candidates < 1:
        parser.error("Require >=2 initial scans, >=1 adaptive scan, and >=1 candidate.")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be finite and positive.")
    return args


def main() -> None:
    args = arguments()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    args.out.mkdir(parents=True, exist_ok=True)

    import torch

    from .runner import run

    # Small exact GPs are much slower with excessive BLAS thread fan-out.
    torch.set_num_threads(2)
    torch.manual_seed(args.seed)
    run(args)


if __name__ == "__main__":
    main()

"""Run simulation-only adaptive scans or render reports of saved experiments."""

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
    parser.add_argument("--out", type=Path, default=Path("/app/out"))
    parser.add_argument(
        "--report-only",
        action="store_true",
        help="Create offline HTML reports for saved clients in --out; do not connect or scan.",
    )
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
    if args.report_only:
        from .plotter import write_report

        # Prefer completed snapshots over their duplicate partial checkpoints.
        snapshots = sorted(args.out.glob("*.completed.json"))
        snapshots += [
            path
            for path in sorted(args.out.glob("*.partial.json"))
            if not path.with_name(path.name.replace(".partial.json", ".completed.json")).exists()
        ]
        if not snapshots:
            raise FileNotFoundError(f"No saved Ax clients found in {args.out}.")
        for snapshot in snapshots:
            LOG.info("HTML report: %s", write_report(snapshot))
        return

    import torch

    from .runner import run

    # Small exact GPs are much slower with excessive BLAS thread fan-out.
    torch.set_num_threads(2)
    torch.manual_seed(args.seed)
    run(args)


if __name__ == "__main__":
    main()

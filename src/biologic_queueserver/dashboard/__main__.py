"""Serve live/historical CV analytics or export offline experiment reports."""

import argparse
import logging
import os
from pathlib import Path

from .experiments import Experiments


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, default=Path(os.getenv("DASHBOARD_OUT", "/app/experiment_models"))
    )
    parser.add_argument("--host", default=os.getenv("DASHBOARD_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("DASHBOARD_PORT", "8080")))
    parser.add_argument(
        "--report-only", action="store_true", help="Export reports without a server."
    )
    parser.add_argument("--experiment", help="Export only this experiment ID.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    experiments = Experiments(args.out)
    if args.report_only:
        from .reports import write_report

        if args.experiment:
            ids = [args.experiment]
        else:
            result = experiments.search()
            ids = [item["experiment_id"] for item in result["experiments"]]
            for offset in range(20, result["total"], 20):
                ids.extend(
                    item["experiment_id"]
                    for item in experiments.search(offset=offset)["experiments"]
                )
            if result["errors"]:
                raise ValueError(f"Invalid saved experiments: {result['errors']}")
        if not ids:
            raise FileNotFoundError(f"No saved experiments in {args.out}")
        for experiment_id in ids:
            logging.info("HTML report: %s", write_report(experiments.load(experiment_id), args.out))
        return
    from .server import Dashboard, make_server
    from .tiled import TiledRuns

    with make_server(
        Dashboard(experiments, TiledRuns(os.getenv("TILED_URI")), os.getenv("DISPATCHER_URI")),
        args.host,
        args.port,
    ) as server:
        logging.info("Dashboard listening on %s:%s", *server.server_address)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()

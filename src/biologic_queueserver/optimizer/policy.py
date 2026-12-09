"""Sequential scan selection, Ax bookkeeping, and experiment checkpoints."""

import json
import logging
import uuid
from pathlib import Path

import numpy as np
import torch
from ax import Client, RangeParameterConfig
from bluesky_adaptive.ax.optimizer import AxOptimizer
from scipy.stats import qmc

from .model import candidate_scans, fit_response_model, information_rate, variance_reduction
from .settings import CURRENT_KEYS, GRID, MIN_WIDTH, PARAMETERS, SCAN_RATE
from .state import ExperimentState

LOG = logging.getLogger(__name__)


class ActiveLearningOptimizer(AxOptimizer):
    """Use Ax experiment bookkeeping with a deliberately explicit GP policy."""

    def __init__(
        self, initial: int, adaptive: int, seed: int, pool_size: int, output: Path
    ) -> None:
        self.experiment_id = uuid.uuid4().hex
        self.output = output
        self.initial = initial
        self.pool_size = pool_size
        self.records: list[dict] = []
        self.pending: dict[int, dict] = {}
        self.selection: dict[int, dict] = {}
        self.candidates = candidate_scans(initial + adaptive + pool_size, seed)
        # A FIXED integration reference makes candidate scores comparable.
        self.reference = torch.tensor(
            qmc.Sobol(2, scramble=True, seed=seed + 1).random_base2(8),
            dtype=torch.double,
        )
        self.config = {
            "initial_scans": initial,
            "adaptive_scans": adaptive,
            "seed": seed,
            "candidate_pool": pool_size,
            "voltage_grid": GRID.tolist(),
            "scan_rate": SCAN_RATE,
            "step_size": 0.002,
            "cycles": 1,
            "criterion": "integrated_latent_variance_reduction_per_simulated_second",
            "model": "GP current(initial_potential, measurement_potential); units: microampere",
        }
        # Register standard Ax classes only. Native JSON therefore reloads with
        # ax.Client.load_from_json_file(), without a custom acquisition registry.
        super().__init__(
            parameters=[
                RangeParameterConfig(name=name, bounds=(-1.0, 1.0), parameter_type="float")
                for name in PARAMETERS
            ],
            parameter_constraints=[
                "lower_vertex_potential - initial_potential <= 0",
                "initial_potential - upper_vertex_potential <= 0",
                f"lower_vertex_potential - upper_vertex_potential <= {-MIN_WIDTH}",
            ],
            objective="mean_current",
            name=f"simulation-active-learning-{self.experiment_id}",
            description=json.dumps(self.config),
            client_kwargs={"random_seed": seed},
            checkpoint_path=str(output / f"{self.experiment_id}.partial.json"),
        )
        self.ax_client.configure_tracking_metrics(metric_names=[*CURRENT_KEYS, "scan_seconds"])
        self.checkpoint()
        self.state = ExperimentState(output, self.experiment_id, self.config)

    def suggest(self, num_points: int | None = None) -> list[dict]:
        if num_points not in (None, 1) or self.pending:
            raise ValueError("This sequential playground supports one in-flight scan.")
        self.state.publish(status="selecting", current_trial=None)
        if len(self.records) < self.initial:
            # First explore the feasible space without trusting an undertrained GP.
            parameters = self.candidates.pop(0)
            diagnostics = {"phase": "space-filling"}
        else:
            # Refit on MEASUREMENTS, not on obsolete acquisition/reward values.
            model = fit_response_model(self.records)
            # Keep the scored pool size fixed; unused Sobol points replenish it
            # after each selected candidate is removed.
            available = self.candidates[: self.pool_size]
            reductions = [variance_reduction(model, p, self.reference) for p in available]
            rates = [
                information_rate(gain, p) for gain, p in zip(reductions, available, strict=True)
            ]
            best = int(np.argmax(rates))
            parameters = self.candidates.pop(best)
            diagnostics = {
                "phase": "adaptive",
                "expected_variance_reduction": reductions[best],
                "expected_reduction_per_second": rates[best],
            }
        # Attach the policy's choice as an Ax trial. No scalar-objective generation
        # strategy is involved; Ax's nominal "best mean current" is not our goal.
        trial = self.ax_client.attach_trial(parameters=parameters)
        self.pending[trial] = parameters
        self.selection[trial] = diagnostics
        self.state.publish(
            status="submitting",
            current_trial={
                "trial": trial,
                "parameters": parameters,
                **diagnostics,
                "stage": "submitting",
            },
        )
        LOG.info("Suggest trial %s: %s %s", trial, parameters, diagnostics)
        return [{"_id": trial, **parameters}]

    def ingest(self, points: list[dict]) -> None:
        if len(points) != 1 or points[0]["_id"] not in self.pending:
            raise ValueError("Expected outcomes for the single pending trial.")
        point = points[0]
        trial = point["_id"]
        super().ingest(points)
        self.records.append(
            {
                "trial": trial,
                "run_uid": (self.state.data["current_trial"] or {}).get("run_uid"),
                "parameters": self.pending.pop(trial),
                "outcomes": {key: value for key, value in point.items() if key != "_id"},
                **self.selection.pop(trial),
            }
        )
        self.state.publish(status="ready", current_trial=None, records=self.records)
        # Save after EVERY successful ingestion, not just at program exit.
        self.checkpoint()
        LOG.info("Completed scan %s; checkpoint %s", len(self.records), self.checkpoint_path)

    def checkpoint(self) -> None:
        destination = Path(self.checkpoint_path)
        temporary = destination.with_suffix(".tmp")
        self.ax_client.save_to_json_file(str(temporary))
        temporary.replace(destination)

    def export(self, run_uids: list[str], completed: bool) -> Path:
        # The companion manifest links trial IDs to Tiled runs and documents the
        # external policy. Native Ax JSON does not serialize live GP/listener state.
        expected = self.config["initial_scans"] + self.config["adaptive_scans"]
        if completed and (len(self.records) != expected or len(run_uids) != expected):
            raise ValueError("Cannot export completed state without every requested scan.")
        stem = self.output / self.experiment_id
        self.checkpoint()
        if completed:
            destination = stem.with_suffix(".completed.json")
            temporary = destination.with_suffix(".tmp")
            self.ax_client.save_to_json_file(str(temporary))
            # Verify the native export is reloadable before calling it completed.
            Client.load_from_json_file(str(temporary))
            temporary.replace(destination)
            self.state.publish(status="completed", current_trial=None, records=self.records)
            return destination
        return Path(self.checkpoint_path)

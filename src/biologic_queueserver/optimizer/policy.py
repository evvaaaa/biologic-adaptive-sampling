"""BoTorch scan selection through the generic bluesky-adaptive optimizer protocol."""

import hashlib
import logging
import math
import os
import uuid
from importlib.metadata import version
from numbers import Real
from pathlib import Path

import numpy as np
import torch
from bluesky_adaptive.protocols import Optimizer
from scipy.stats import qmc

from .model import (
    candidate_scans,
    covered_indices,
    fit_response_model,
    information_rate,
    response_surface,
    scan_seconds,
    training_data,
    variance_reduction,
)
from .settings import CURRENT_KEYS, GRID, MIN_WIDTH, NOISE, PARAMETERS, SCAN_RATE
from .state import ExperimentState

LOG = logging.getLogger(__name__)


class ActiveLearningOptimizer(Optimizer):
    """Learn the current surface without assigning a scalar objective to scans."""

    def __init__(
        self,
        initial: int,
        adaptive: int,
        seed: int,
        pool_size: int,
        output: Path,
        *,
        device: str = "simulation_biologic.queue",
        experiment_id: str | None = None,
        timeout: float = 180,
    ) -> None:
        if initial < 2 or adaptive < 1 or pool_size < 1:
            raise ValueError("Require >=2 initial scans, >=1 adaptive scan, and >=1 candidate.")
        self.next_trial_id = 0
        self.experiment_id = experiment_id or uuid.uuid4().hex
        self.output = output
        self.initial = initial
        self.pool_size = pool_size
        self.records: list[dict] = []
        self.model = None
        self.pending: dict[int, dict] = {}
        self.selection: dict[int, dict] = {}
        self.candidates = candidate_scans(initial + adaptive + pool_size, seed)
        # A FIXED integration reference makes candidate scores comparable.
        self.reference = torch.tensor(
            qmc.Sobol(2, scramble=True, seed=seed + 1).random_base2(8),
            dtype=torch.double,
        )
        self.config = {
            "device": device,
            "acquisition_timeout": timeout,
            "parameter_bounds": {name: [-1.0, 1.0] for name in PARAMETERS},
            "minimum_window_width": MIN_WIDTH,
            "parameter_constraints": [
                "lower <= initial <= upper",
                "upper - lower >= minimum_window_width",
            ],
            "gp": {
                "class": "botorch.models.SingleTaskGP",
                "input_normalization": "(potential + 1) / 2",
                "output_transform": "Standardize",
                "observation_variance": NOISE,
                "fit": "exact marginal log likelihood with default priors",
                "model_defaults": "BoTorch defaults at the recorded dependency version",
            },
            "initial_scans": initial,
            "adaptive_scans": adaptive,
            "seed": seed,
            "candidate_pool": pool_size,
            "voltage_grid": GRID.tolist(),
            "scan_rate": SCAN_RATE,
            "step_size": 0.002,
            "cycles": 1,
            "criterion": "integrated_latent_variance_reduction_per_acquisition_second",
            "model": "GP current(initial_potential, measurement_potential); units: microampere",
        }
        source = hashlib.sha256()
        for path in sorted(Path(__file__).parent.glob("*.py")):
            source.update(path.name.encode())
            source.update(path.read_bytes())
        provenance = {
            "application_version": version("biologic-queueserver"),
            "application_revision": os.getenv("APPLICATION_REVISION"),
            "optimizer_source_sha256": source.hexdigest(),
            "dependencies": {
                name: version(name)
                for name in ("bluesky-adaptive", "botorch", "gpytorch", "torch", "numpy", "scipy")
            },
        }
        self.state = ExperimentState(
            output,
            self.experiment_id,
            self.config,
            policy=self.policy_state(),
            provenance=provenance,
        )
        self.checkpoint_path = self.state.path

    def policy_state(self) -> dict:
        """JSON state sufficient to inspect or reconstruct the selection inputs."""
        return {
            "next_trial_id": self.next_trial_id,
            "remaining_candidates": self.candidates,
            "reference_points": self.reference.tolist(),
        }

    def get_best_points(self) -> list:
        """Satisfy the generic optimizer protocol without ranking measured scans."""
        # This policy learns a surface; it has no scalar outcome objective or
        # best observed scan. mean_current is descriptive only. Assess learning
        # through observations and recorded selection diagnostics.
        return []

    def suggest(self, num_points: int | None = None) -> list[dict]:
        with self.state.lock:
            return self._suggest(num_points)

    def _suggest(self, num_points: int | None) -> list[dict]:
        if num_points not in (None, 1) or self.pending:
            raise ValueError("This sequential playground supports one in-flight scan.")
        if self.state.data["status"] in {"completed", "failed", "interrupted"}:
            raise ValueError("Experiment has already terminated.")
        if self.next_trial_id >= self.config["initial_scans"] + self.config["adaptive_scans"]:
            raise ValueError("Experiment scan budget is exhausted.")
        self.state.publish(status="selecting", current_trial=None)
        if len(self.records) < self.initial:
            # First explore the feasible space without trusting an undertrained GP.
            parameters = self.candidates.pop(0)
            diagnostics = {"phase": "space-filling"}
        else:
            # Use the latest fit to measured currents for adaptive selection.
            model = self.model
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
        trial = self.next_trial_id
        self.next_trial_id += 1
        self.pending[trial] = parameters
        self.selection[trial] = diagnostics
        self.state.publish(
            status="submitting",
            policy=self.policy_state(),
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
        with self.state.lock:
            self._ingest(points)

    def _ingest(self, points: list[dict]) -> None:
        if self.state.data["status"] in {"completed", "failed", "interrupted"}:
            raise ValueError("Cannot ingest into a terminated experiment.")
        if (
            len(points) != 1
            or type(points[0].get("_id")) is not int
            or points[0]["_id"] not in self.pending
        ):
            raise ValueError("Expected outcomes for the single pending trial.")
        point = points[0]
        trial = point["_id"]
        parameters = self.pending[trial]
        outcomes = {key: value for key, value in point.items() if key != "_id"}
        required = {CURRENT_KEYS[i] for i in covered_indices(parameters)} | {"scan_seconds"}
        if not required <= outcomes.keys() or outcomes.keys() - (required | {"mean_current"}):
            raise ValueError("Expected exactly the covered grid currents and scan descriptors.")
        if any(
            isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value)
            for value in outcomes.values()
        ):
            raise ValueError("Measured outcomes must be finite numbers.")
        if not math.isclose(outcomes["scan_seconds"], scan_seconds(parameters)):
            raise ValueError("Scan duration does not match the suggested parameters.")
        record = {
            "trial": trial,
            "status": "COMPLETED",
            "run_uid": (self.state.data["current_trial"] or {}).get("run_uid"),
            "parameters": dict(parameters),
            "outcomes": {key: float(value) for key, value in outcomes.items()},
            **self.selection[trial],
        }
        # Reject conflicting observations before accepting a trial into history.
        training_data([*self.records, record])
        records = [*self.records, record]
        # Persist the acquired data before fitting so a fit failure cannot lose it.
        self.state.publish(
            status="processing",
            records=records,
            response_surface=None,
            policy=self.policy_state(),
        )
        self.records = records
        self.pending.pop(trial)
        self.selection.pop(trial)
        # Reuse this exact fit for the next adaptive selection, including the final
        # scan in the displayed posterior even when no further scan is requested.
        self.model = fit_response_model(self.records)
        self.state.publish(
            status="ready",
            current_trial=None,
            response_surface=response_surface(self.model, len(self.records)),
        )
        LOG.info("Completed scan %s; snapshot %s", len(self.records), self.checkpoint_path)

    def checkpoint(self) -> None:
        with self.state.lock:
            self.state.publish(records=self.records, policy=self.policy_state())

    def export(self, run_uids: list[str], completed: bool) -> Path:
        with self.state.lock:
            expected = self.config["initial_scans"] + self.config["adaptive_scans"]
            if completed and (
                len(self.records) != expected
                or self.pending
                or run_uids != [record["run_uid"] for record in self.records]
                or any(uid is None for uid in run_uids)
            ):
                raise ValueError(
                    "Cannot export completed state without every requested scan and run UID."
                )
            if completed:
                self.state.publish(
                    status="completed",
                    current_trial=None,
                    records=self.records,
                    policy=self.policy_state(),
                )
                return self.state.terminal_path("completed")
            self.checkpoint()
            return self.state.path

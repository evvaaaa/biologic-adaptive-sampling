"""Measured curve descriptors and Gaussian-process information gain."""

import numpy as np
import torch
from botorch.fit import fit_gpytorch_mll
from botorch.models import SingleTaskGP
from gpytorch.mlls import ExactMarginalLogLikelihood
from scipy.stats import qmc

from .settings import CURRENT_KEYS, GRID, MIN_WIDTH, NOISE, PARAMETERS, SCAN_RATE


def scan_seconds(parameters: dict[str, float]) -> float:
    """Time for start -> upper -> lower -> start, with final == start."""
    return (
        2
        * (parameters["upper_vertex_potential"] - parameters["lower_vertex_potential"])
        / SCAN_RATE
    )


def candidate_scans(count: int, seed: int) -> list[dict[str, float]]:
    # Rejection sampling retains Sobol points inside the actual feasible polytope.
    # A finite candidate pool makes this example easier to inspect than continuous
    # acquisition-function optimization with three coupled potential constraints.
    power = max(10, int(np.ceil(np.log2(count * 16))))
    points = 2 * qmc.Sobol(3, scramble=True, seed=seed).random_base2(power) - 1
    valid = points[
        (points[:, 1] <= points[:, 0])
        & (points[:, 0] <= points[:, 2])
        & (points[:, 2] - points[:, 1] >= MIN_WIDTH)
    ]
    if len(valid) < count:
        raise ValueError("Sobol pool did not contain enough feasible scans.")
    return [dict(zip(PARAMETERS, map(float, row), strict=True)) for row in valid[:count]]


def covered_indices(parameters: dict[str, float]) -> np.ndarray:
    # Only actually measured voltage locations become GP observations.
    return np.flatnonzero(
        (GRID >= parameters["lower_vertex_potential"])
        & (GRID <= parameters["upper_vertex_potential"])
    )


def describe_curve(
    potential: np.ndarray, current: np.ndarray, parameters: dict[str, float]
) -> dict[str, float]:
    # Buffered CV arrays include repeated potentials on different trajectory legs.
    # They are identical in THIS simulator. Reject disagreement rather than average
    # real hysteresis away and accidentally apply this model to real experiments.
    potential, current = np.asarray(potential, float), np.asarray(current, float)
    if (
        potential.ndim != 1
        or current.shape != potential.shape
        or len(potential) < 2
        or not np.isfinite(potential).all()
        or not np.isfinite(current).all()
    ):
        raise ValueError("CV data must be paired, finite, nonempty 1D arrays.")
    voltage, indices, inverse = np.unique(potential, return_index=True, return_inverse=True)
    values = current[indices]
    if not np.allclose(current, values[inverse], rtol=1e-8, atol=1e-15):
        raise ValueError(
            "Repeated potentials have different currents; model assumes no hysteresis."
        )
    lower, upper = (parameters[name] for name in PARAMETERS[1:])
    if not np.isclose(voltage[0], lower, atol=1e-9, rtol=0) or not np.isclose(
        voltage[-1], upper, atol=1e-9, rtol=0
    ):
        raise ValueError("Acquired CV data do not span the requested window.")

    # Use microamperes for numerical conditioning, with the SAME scale for every
    # curve. Never normalize each curve's amplitude or impute unmeasured zeros.
    values = values * 1e6
    measured = covered_indices(parameters)
    sampled = np.interp(GRID[measured], voltage, values)
    outcomes = {CURRENT_KEYS[i]: float(y) for i, y in zip(measured, sampled, strict=True)}
    # Descriptive only; scan selection uses GP uncertainty reduction per second.
    outcomes["mean_current"] = float(np.trapezoid(values, voltage) / (upper - lower))
    outcomes["scan_seconds"] = scan_seconds(parameters)
    return outcomes


def training_data(records: list[dict]) -> tuple[torch.Tensor, torch.Tensor]:
    # Vertices determine coverage, not the current at a covered location. Thus
    # the GP learns I(initial potential, measurement potential), sharing evidence
    # between overlapping windows instead of relearning each window separately.
    samples: dict[tuple[float, float], float] = {}
    for record in records:
        start = record["parameters"]["initial_potential"]
        for voltage, key in zip(GRID, CURRENT_KEYS, strict=True):
            if key not in record["outcomes"]:
                continue
            point, value = (start, float(voltage)), record["outcomes"][key]
            if point in samples and not np.isclose(samples[point], value, atol=1e-9):
                raise ValueError("Deterministic observations disagree at the same GP input.")
            samples[point] = value
    if not samples:
        raise ValueError("Cannot fit a GP without observed currents.")
    # Normalize both input axes to [0, 1]; SingleTaskGP standardizes the output.
    x = (torch.tensor(list(samples), dtype=torch.double) + 1) / 2
    y = torch.tensor(list(samples.values()), dtype=torch.double).unsqueeze(-1)
    return x, y


def fit_response_model(records: list[dict]) -> SingleTaskGP:
    x, y = training_data(records)
    # Fixed tiny observation variance stabilizes linear algebra; fitting a noise
    # model to noiseless data would wrongly make noisy regions look informative.
    model = SingleTaskGP(x, y, train_Yvar=torch.full_like(y, NOISE))
    fit_gpytorch_mll(ExactMarginalLogLikelihood(model.likelihood, model))
    model.eval()
    return model


def response_surface(model: SingleTaskGP, record_count: int) -> dict:
    """Small, JSON-safe posterior snapshot; plotting never needs to refit a GP."""
    starts = np.linspace(-1, 1, 41)
    voltage, initial = np.meshgrid(GRID, starts)
    points = torch.tensor(np.column_stack((initial.ravel(), voltage.ravel())), dtype=torch.double)
    means, deviations = [], []
    # Independent batches bound temporary posterior covariance memory.
    with torch.no_grad():
        for batch in ((points + 1) / 2).split(256):
            posterior = model.posterior(batch)
            means.append(posterior.mean.squeeze(-1))
            deviations.append(posterior.variance.squeeze(-1).clamp_min(0).sqrt())
    mean = torch.cat(means).reshape(len(starts), len(GRID))
    std = torch.cat(deviations).reshape_as(mean)
    if not torch.isfinite(mean).all() or not torch.isfinite(std).all():
        raise ValueError("GP produced a nonfinite response surface.")
    return {
        "record_count": record_count,
        "initial_potential": starts.tolist(),
        "measurement_potential": GRID.tolist(),
        "mean": mean.tolist(),
        "std": std.tolist(),
    }


def variance_reduction(
    model: SingleTaskGP, parameters: dict[str, float], reference: torch.Tensor
) -> float:
    # A candidate scan is a JOINT observation of all covered grid locations.
    # Summing individual variances would reward correlated samples repeatedly.
    measured = GRID[covered_indices(parameters)]
    if not len(measured):
        raise ValueError("Candidate window contains no descriptor locations.")
    observations = torch.tensor(
        np.column_stack((np.full(len(measured), parameters["initial_potential"]), measured)),
        dtype=torch.double,
    )
    observations = (observations + 1) / 2
    with torch.no_grad():
        covariance = model.posterior(torch.cat((reference, observations))).mvn.covariance_matrix
        cross = covariance[: len(reference), len(reference) :]
        within = covariance[len(reference) :, len(reference) :]
        # Conditional Gaussian covariance:
        # reduction = K(reference, scan) @ inv(K(scan, scan) + noise) @ K(scan, reference).
        # Cholesky solves avoid explicitly inverting a matrix.
        chol = torch.linalg.cholesky(within + torch.eye(len(measured), dtype=torch.double) * NOISE)
        solved = torch.linalg.solve_triangular(chol, cross.T, upper=False)
        reduction = solved.square().sum() / len(reference)
    if not torch.isfinite(reduction):
        raise ValueError("GP produced a nonfinite uncertainty reduction.")
    return float(reduction)


def information_rate(reduction: float, parameters: dict[str, float]) -> float:
    # This is simulated physical scan time, NOT optimizer or container wall time.
    return reduction / scan_seconds(parameters)

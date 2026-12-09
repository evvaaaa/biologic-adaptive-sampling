"""Measured analytics shared by the dashboard and offline reports."""

import numpy as np
from scipy.signal import find_peaks

PARAMETERS = ("initial_potential", "lower_vertex_potential", "upper_vertex_potential")


def trial_rows(experiment: dict) -> list[dict]:
    return [
        {
            "trial_index": record["trial"],
            "trial_status": record.get("status", "COMPLETED"),
            **record["parameters"],
            **record["outcomes"],
            "phase": record.get("phase", "not recorded"),
            "expected_reduction_per_second": record.get("expected_reduction_per_second"),
            "run_uid": record.get("run_uid"),
        }
        for record in experiment["records"]
    ]


def observed_peaks(records: list[dict], voltage: list[float]) -> list[dict]:
    """Group local maxima in saved measured curves, without simulator knowledge."""
    traces = []
    for row in records:
        current = np.array([row.get(f"current_{i:03d}") for i in range(len(voltage))], dtype=float)
        valid = np.isfinite(current)
        # A peak at the edge of a measured window is not a resolved maximum.
        boundaries = np.flatnonzero(np.diff(np.r_[False, valid, False]))
        for start, stop in zip(boundaries[::2], boundaries[1::2], strict=True):
            segment = current[start:stop]
            if len(segment) < 3:
                continue
            peaks, properties = find_peaks(segment, prominence=0.02)
            for peak, prominence in zip(peaks, properties["prominences"], strict=True):
                traces.append(
                    {
                        "index": int(start + peak),
                        "trial": int(row["trial_index"]),
                        "prominence": float(prominence),
                    }
                )
    clusters: list[list[dict]] = []
    for peak in sorted(traces, key=lambda item: item["index"]):
        if clusters and peak["index"] - clusters[-1][0]["index"] <= 1:
            clusters[-1].append(peak)
        else:
            clusters.append([peak])
    return [
        {
            "index": max(cluster, key=lambda item: item["prominence"])["index"],
            "best": max(cluster, key=lambda item: item["prominence"]),
            "trials": {item["trial"] for item in cluster},
        }
        for cluster in clusters
    ]

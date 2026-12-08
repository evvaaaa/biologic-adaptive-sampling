"""Shared scan settings and measurement grid."""

import numpy as np

PARAMETERS = ("initial_potential", "lower_vertex_potential", "upper_vertex_potential")
SCAN_RATE = 0.1  # V/s; also fixed in the acquisition adapter.
MIN_WIDTH = 0.1  # V; prevents vanishing-duration candidate scans.
GRID = np.linspace(-1, 1, 65)
CURRENT_KEYS = tuple(f"current_{index:03d}" for index in range(len(GRID)))
NOISE = 1e-6  # microampere squared: numerical regularization, not simulated noise.


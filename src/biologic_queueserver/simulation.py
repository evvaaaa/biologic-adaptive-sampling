import json
import math
import time
import uuid
from dataclasses import dataclass
from functools import partial
from typing import Any, Literal, Self

import numpy as np
from numpy.typing import NDArray
from ophyd_async.core import callback_on_mock_execute, set_mock_value
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .biologic import Biologic_potentiostat
from .biologic import BiologicQueueQueue_Status_0_Enum as QueueStatus

ACTIVATION_RADIUS = 0.45
REFERENCE_SCAN_RATE = 0.1
MAX_POINTS = 100_000


@dataclass(frozen=True)
class Feature:
    id: int
    starting_potential: float
    peak_potential: float
    width: float
    amplitude: float


FEATURES = tuple(
    Feature(
        id=i + 1,
        starting_potential=round(-0.9 + 0.2 * i, 1),
        peak_potential=round(-0.27 + 0.06 * i, 2),
        width=0.018 + 0.002 * (i % 4),
        amplitude=(1 + 0.1 * i) * 1e-6,
    )
    for i in range(10)
)


class CVSettings(BaseModel):
    """Supported synthetic CV settings, in SI units."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, frozen=True)

    initial_potential: float = Field(0, ge=-1, le=1)
    upper_vertex_potential: float = Field(1, ge=-1, le=1)
    lower_vertex_potential: float = Field(-1, ge=-1, le=1)
    final_potential: float = Field(0, ge=-1, le=1)
    scan_rate: float = Field(0.1, ge=1e-6, le=1e3)
    step_size: float = Field(0.001, ge=1e-6, le=1)
    cycles: int = Field(1, ge=1, le=100_000, strict=True)
    initial_scan_direction: Literal["positive", "negative"] = "positive"

    @model_validator(mode="after")
    def validate_sweep(self) -> Self:
        lower, upper = self.lower_vertex_potential, self.upper_vertex_potential
        if lower >= upper:
            raise ValueError("lower_vertex_potential must be below upper_vertex_potential.")
        if not (
            lower <= self.initial_potential <= upper and lower <= self.final_potential <= upper
        ):
            raise ValueError("Initial and final potentials must lie between the vertices.")
        if point_count(self) > MAX_POINTS:
            raise ValueError(f"A simulated acquisition is limited to {MAX_POINTS} points.")
        return self


class _QueueItem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(default_factory=lambda: uuid.uuid4().hex, min_length=1)
    technique: Literal["CV"]
    parameters: CVSettings = Field(default_factory=CVSettings)


def feature_weights(initial_potential: float) -> NDArray[np.float64]:
    """Triangular feature activation, with exact zero outside each support."""
    if not math.isfinite(initial_potential) or not -1 <= initial_potential <= 1:
        raise ValueError("initial_potential must be finite and within [-1, 1] V.")
    anchors = np.array([feature.starting_potential for feature in FEATURES])
    return np.maximum(0, 1 - np.abs(initial_potential - anchors) / ACTIVATION_RADIUS)


def feature_curves(potential: NDArray[np.float64]) -> NDArray[np.float64]:
    """Ten independent Gaussian curves at the reference scan rate, shape (10, N)."""
    return np.array(
        [
            feature.amplitude
            * np.exp(-0.5 * ((potential - feature.peak_potential) / feature.width) ** 2)
            for feature in FEATURES
        ]
    )


def current_response(
    potential: NDArray[np.float64], initial_potential: float, scan_rate: float
) -> NDArray[np.float64]:
    """Deterministic weighted sum of features, in amperes."""
    if not math.isfinite(scan_rate) or not 1e-6 <= scan_rate <= 1e3:
        raise ValueError("scan_rate must be finite and within [1e-6, 1e3] V/s.")
    return (
        feature_weights(initial_potential)
        @ feature_curves(potential)
        * math.sqrt(scan_rate / REFERENCE_SCAN_RATE)
    )


def _cycle_vertices(settings: CVSettings) -> tuple[float, float, float, float]:
    first, second = settings.upper_vertex_potential, settings.lower_vertex_potential
    if settings.initial_scan_direction == "negative":
        first, second = second, first
    return settings.initial_potential, first, second, settings.initial_potential


def _segment_count(start: float, end: float, step: float) -> int:
    return math.ceil(abs(end - start) / step)


def point_count(settings: CVSettings) -> int:
    vertices = _cycle_vertices(settings)
    cycle_points = sum(
        _segment_count(start, end, settings.step_size)
        for start, end in zip(vertices[:-1], vertices[1:], strict=True)
    )
    return (
        1
        + settings.cycles * cycle_points
        + _segment_count(settings.initial_potential, settings.final_potential, settings.step_size)
    )


def simulate_cv(settings: CVSettings) -> dict[str, NDArray]:
    """Sample the full CV trajectory; simulated time advances without wall-clock waiting."""
    potentials = [np.array([settings.initial_potential])]
    cycles = [np.array([0], dtype=np.int64)]
    vertices = _cycle_vertices(settings)
    for cycle in range(settings.cycles):
        for start, end in zip(vertices[:-1], vertices[1:], strict=True):
            count = _segment_count(start, end, settings.step_size)
            if count:
                potentials.append(np.linspace(start, end, count + 1)[1:])
                cycles.append(np.full(count, cycle, dtype=np.int64))
    count = _segment_count(settings.initial_potential, settings.final_potential, settings.step_size)
    if count:
        potentials.append(
            np.linspace(settings.initial_potential, settings.final_potential, count + 1)[1:]
        )
        cycles.append(np.full(count, settings.cycles - 1, dtype=np.int64))
    potential = np.concatenate(potentials)
    return {
        "potential": potential,
        "current": current_response(potential, settings.initial_potential, settings.scan_rate),
        "t": np.concatenate(([0.0], np.cumsum(np.abs(np.diff(potential)) / settings.scan_rate))),
        "cycle": np.concatenate(cycles),
    }


class SimulatedBiologic(Biologic_potentiostat):
    """In-process, CV-only device using the supplied device's mock signal backends."""

    def __init__(self, name: str = "biologic", logdir: str | None = None):
        super().__init__("simulation:0", name=name, logdir=logdir)
        self._configured = False
        self._pending: list[_QueueItem] = []
        self._data: dict[str, NDArray] = {}

    async def connect(
        self, mock: bool = False, timeout: float = 10, force_reconnect: bool = False
    ) -> None:
        await super().connect(mock=True, timeout=timeout, force_reconnect=force_reconnect)
        if self._configured and not force_reconnect:
            return
        self._pending = []
        self._data = {
            role: np.array([], dtype=np.int64 if role in ("cycle", "sequence") else np.float64)
            for role in self.queue.channels
        }
        set_mock_value(self.description, "Deterministic CV-only BioLogic simulation")
        set_mock_value(self.equipment_id, "simulated_biologic_cv")
        set_mock_value(self.queue.connected, True)
        set_mock_value(self.queue.connection_error, "")
        set_mock_value(self.queue.history, "[]")
        set_mock_value(self.queue.status_0, QueueStatus.IDLE)
        set_mock_value(self.queue.status_1, "simulation idle")
        self._publish_queue()
        callback_on_mock_execute(self.queue.submit, self._submit)
        callback_on_mock_execute(self.queue.go, self._go)
        callback_on_mock_execute(self.queue.clear, self._clear)
        callback_on_mock_execute(
            self.queue.get_schema, lambda arg=None: json.dumps(_QueueItem.model_json_schema())
        )
        for command in (
            self.queue.prepare_,
            self.queue.hold,
            self.queue.remove,
            self.queue.move,
            self.queue.edit,
        ):
            callback_on_mock_execute(command, self._unsupported)
        for role, channel in self.queue.channels.items():
            callback_on_mock_execute(channel.get_data, partial(self._get_data, role))
        self._configured = True

    def _publish_queue(self) -> None:
        set_mock_value(
            self.queue.queue,
            json.dumps([{**item.model_dump(), "state": "queued"} for item in self._pending]),
        )
        set_mock_value(self.queue.queue_length, len(self._pending))
        set_mock_value(self.queue.device_synced, not self._pending)

    def _submit(self, *, items: str, position: int = -1) -> list[str]:
        raw = json.loads(items)
        entries = raw if isinstance(raw, list) else [raw]
        if not entries:
            raise ValueError("At least one CV technique is required.")
        for entry in entries:
            if isinstance(entry, dict) and entry.get("technique") != "CV":
                raise ValueError("The simulation supports CV only.")
        new = [_QueueItem.model_validate(entry) for entry in entries]
        ids = [item.id for item in self._pending + new]
        if len(set(ids)) != len(ids):
            raise ValueError("Technique IDs must be unique.")
        if sum(point_count(item.parameters) for item in self._pending + new) > MAX_POINTS:
            raise ValueError(f"A simulated acquisition is limited to {MAX_POINTS} points.")
        if position < -1:
            raise ValueError("position must be -1 or a non-negative index.")
        if position == -1 or position > len(self._pending):
            position = len(self._pending)
        self._pending[position:position] = new
        self._publish_queue()
        return [item.id for item in new]

    def _go(self, arg: Any = None) -> None:
        if not self._pending:
            raise ValueError("The simulated technique queue is empty.")
        parts: dict[str, list[NDArray]] = {role: [] for role in self._data}
        history: list[dict[str, Any]] = []
        offset = 0.0
        for sequence, item in enumerate(self._pending, start=1):
            started = time.time()
            data = simulate_cv(item.parameters)
            data["t"] += offset
            offset = float(data["t"][-1])
            data["sequence"] = np.full(len(data["t"]), sequence, dtype=np.int64)
            data["frequency"] = np.zeros(len(data["t"]))
            for role, values in data.items():
                parts[role].append(values)
            history.append(
                {
                    **item.model_dump(),
                    "sequence": sequence,
                    "state": "done",
                    "started": started,
                    "ended": time.time(),
                }
            )
        self._data = {role: np.concatenate(values) for role, values in parts.items()}
        for role, channel in self.queue.channels.items():
            set_mock_value(channel.value, self._data[role][-1].item())
            set_mock_value(channel.n_points, len(self._data[role]))
        set_mock_value(self.potentiostat.value, float(self._data["potential"][-1]))
        set_mock_value(self.galvanostat.value, float(self._data["current"][-1]))
        set_mock_value(self.queue.history, json.dumps(history))
        set_mock_value(self.queue.current_sequence, len(history))
        self._pending = []
        self._publish_queue()

    def _get_data(self, role: str, arg: Any = None) -> NDArray:
        return self._data[role].copy()

    def _clear(self, arg: Any = None) -> None:
        self._pending = []
        self._publish_queue()

    @staticmethod
    def _unsupported(*args: Any, **kwargs: Any) -> None:
        raise NotImplementedError("The CV simulator supports submit, go, clear, and get_schema.")

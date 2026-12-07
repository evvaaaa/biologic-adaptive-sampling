import json
from functools import partial
from pathlib import Path
from unittest.mock import AsyncMock

import numpy as np
import pytest
import yaml
from bluesky import RunEngine
from bluesky import plan_stubs as bps
from bluesky.run_engine import WaitForTimeoutError
from bluesky_queueserver.manager.profile_ops import (
    existing_plans_and_devices_from_nspace,
    load_allowed_plans_and_devices,
)
from ophyd_async.core import (
    callback_on_mock_execute,
    get_mock_execute,
    set_mock_attr,
    set_mock_value,
)

from biologic_queueserver.biologic import Biologic_potentiostat
from biologic_queueserver.biologic import BiologicQueueQueue_Status_0_Enum as QueueStatus
from biologic_queueserver.plans import biologic_cv, biologic_ocv, biologic_techniques


@pytest.fixture
def rig(tmp_path):
    re = RunEngine({})
    node = Biologic_potentiostat("localhost:10809", name="biologic", logdir=str(tmp_path / "logs"))
    re(bps.wait_for([partial(node.connect, mock=True)]))
    detector = node.queue
    set_mock_value(detector.connected, True)
    set_mock_value(detector.queue, "[]")
    set_mock_value(detector.history, "[]")
    submitted = []

    def submit(*, items, position):
        assert position == -1
        submitted[:] = [
            {**item, "id": item.get("id", f"item-{i}"), "state": "queued"}
            for i, item in enumerate(json.loads(items))
        ]
        set_mock_value(detector.queue, json.dumps(submitted))
        set_mock_value(detector.queue_length, len(submitted))
        return [item["id"] for item in submitted]

    def go(arg=None):
        set_mock_value(
            detector.history,
            json.dumps(
                [{**item, "sequence": i, "state": "done"} for i, item in enumerate(submitted)]
            ),
        )
        set_mock_value(detector.queue, "[]")
        set_mock_value(detector.queue_length, 0)

    callback_on_mock_execute(detector.submit, submit)
    callback_on_mock_execute(detector.go, go)
    for channel in detector.channels.values():
        callback_on_mock_execute(channel.get_data, lambda arg=None: np.array([0.0, 1.0, 2.0]))
    documents = []
    re.subscribe(lambda name, doc: documents.append((name, doc)))
    return re, detector, documents, submitted


def test_ocv_emits_buffered_channels_and_history(rig):
    re, detector, documents, submitted = rig
    re(biologic_ocv(detector, duration=2, sample_period=0.1, md={"sample": "test"}))
    assert submitted[0]["parameters"] == {"duration": 2, "sample_period": 0.1}
    start = next(doc for name, doc in documents if name == "start")
    assert start["sample"] == "test"
    assert start["technique_ids"] == ["item-0"]
    assert start["techniques"] == submitted
    descriptors = {doc["uid"]: doc for name, doc in documents if name == "descriptor"}
    primary = next(
        doc
        for name, doc in documents
        if name == "event" and descriptors[doc["descriptor"]]["name"] == "primary"
    )
    arrays = {key: value for key, value in primary["data"].items() if key.endswith("-get_data")}
    assert set(arrays) == {f"{channel.name}-get_data" for channel in detector.channels.values()}
    for array in arrays.values():
        assert array.tolist() == [0.0, 1.0, 2.0]
    get_mock_execute(detector.prepare_).assert_not_called()
    assert any(doc["name"] == "technique_history" for doc in descriptors.values())
    assert next(doc for name, doc in documents if name == "stop")["exit_status"] == "success"


def test_cv_and_linked_queue_parameters(rig):
    re, detector, _, submitted = rig
    re(biologic_cv(detector, 0, 0.3, -0.2, 0.1, 0.05, cycles=2))
    assert submitted[0]["technique"] == "CV"
    assert submitted[0]["parameters"] == {
        "initial_potential": 0,
        "upper_vertex_potential": 0.3,
        "lower_vertex_potential": -0.2,
        "final_potential": 0.1,
        "scan_rate": 0.05,
        "step_size": 0.001,
        "cycles": 2,
    }
    re(
        biologic_techniques(
            detector,
            [
                {"technique": "OCV", "parameters": {"duration": 1}},
                {"technique": "CA", "parameters": {"step1_potential": 0.1}},
            ],
        )
    )
    assert [item["technique"] for item in submitted] == ["OCV", "CA"]


@pytest.mark.parametrize("condition", ["busy", "pending", "disconnected"])
def test_refuses_existing_work_or_disconnection(rig, condition):
    re, detector, _, _ = rig
    if condition == "busy":
        set_mock_value(detector.status_0, QueueStatus.BUSY)
    elif condition == "pending":
        set_mock_value(detector.queue_length, 1)
    else:
        set_mock_value(detector.connected, False)
        set_mock_value(detector.connection_error, "device offline")
    with pytest.raises(RuntimeError):
        re(biologic_ocv(detector))
    get_mock_execute(detector.submit).assert_not_called()
    get_mock_execute(detector.go).assert_not_called()


@pytest.mark.parametrize(
    "items, timeout",
    [
        ([], 1),
        ([{"technique": "OCV"}], 0),
        ([{"technique": "OCV"}], float("inf")),
        ([{"technique": "OCV", "parameters": {"duration": float("nan")}}], 1),
    ],
)
def test_invalid_input_does_not_submit(rig, items, timeout):
    re, detector, _, _ = rig
    with pytest.raises(ValueError):
        re(biologic_techniques(detector, items, timeout=timeout))
    get_mock_execute(detector.submit).assert_not_called()


def test_timeout_stops_acquisition(rig):
    re, detector, documents, _ = rig
    callback_on_mock_execute(
        detector.go, lambda arg=None: set_mock_value(detector.status_0, QueueStatus.BUSY)
    )

    async def stop(*, success=False):
        set_mock_value(detector.status_0, QueueStatus.IDLE)

    stopped = AsyncMock(side_effect=stop)
    set_mock_attr(detector, "stop", stopped)
    with pytest.raises(WaitForTimeoutError):
        re(biologic_ocv(detector, timeout=0.05))
    stopped.assert_awaited()
    assert next(doc for name, doc in documents if name == "stop")["exit_status"] == "fail"


def test_stopped_technique_is_not_reported_as_success(rig):
    re, detector, documents, submitted = rig

    def stopped(arg=None):
        set_mock_value(detector.queue_length, 0)
        set_mock_value(detector.history, json.dumps([{**submitted[0], "state": "stopped"}]))

    callback_on_mock_execute(detector.go, stopped)
    with pytest.raises(RuntimeError, match="did not finish"):
        re(biologic_ocv(detector))
    assert next(doc for name, doc in documents if name == "stop")["exit_status"] == "fail"


def test_primary_permissions_include_queue_parameter(rig):
    _, detector, _, _ = rig
    plans, devices, _, _ = existing_plans_and_devices_from_nspace(
        nspace={
            "biologic": detector.parent,
            "biologic_ocv": biologic_ocv,
            "biologic_cv": biologic_cv,
            "biologic_techniques": biologic_techniques,
        },
        max_depth=2,
    )
    permissions_path = Path(__file__).parents[1] / "startup/user_group_permissions.yaml"
    allowed_plans, _ = load_allowed_plans_and_devices(
        existing_plans=plans,
        existing_devices=devices,
        user_group_permissions=yaml.safe_load(permissions_path.read_text()),
    )
    for description in allowed_plans["primary"].values():
        assert description["parameters"][0]["annotation"]["devices"]["BiologicQueue"] == [
            "biologic.queue"
        ]

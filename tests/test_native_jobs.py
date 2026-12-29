from copy import deepcopy

import pytest

from mx3_public_shim.native_jobs import (
    NativeJob,
    NativeJobClient,
    TensorSpec,
    tensor_digest,
    verify_native_receipt,
)


@pytest.fixture
def job():
    return NativeJob(
        "job-1",
        "compiled-model",
        "a" * 64,
        TensorSpec(0, (1, 2)),
        [1.0, 2.0],
        (TensorSpec(0, (1, 1)), TensorSpec(2, (1, 2))),
        "worker-1",
    )


@pytest.fixture
def receipt(job):
    # Protocol fixture only. These numbers are not hardware results.
    outputs = []
    for spec, values in zip(job.outputs, ([3.0], [4.0, 5.0]), strict=True):
        outputs.append(
            {**spec.as_payload(), "values": values, "sha256": tensor_digest(spec, values)}
        )
    return {
        "schema": "mx3-native-receipt/v1",
        "job_id": job.job_id,
        "model_id": job.model_id,
        "dfp_sha256": job.dfp_sha256,
        "input_sha256": job.payload()["input"]["sha256"],
        "worker_id": "worker-1",
        "state": "completed",
        "execution_device": "mx3",
        "fallback_used": False,
        "outputs": outputs,
    }


def test_valid_receipt_accepts_out_of_order_ports(job, receipt):
    receipt["outputs"].reverse()
    assert verify_native_receipt(job, receipt) is receipt


@pytest.mark.parametrize(
    "key,value",
    [
        ("job_id", "wrong"),
        ("dfp_sha256", "b" * 64),
        ("input_sha256", "b" * 64),
        ("worker_id", ""),
        ("worker_id", "wrong-worker"),
        ("state", "ready"),
        ("execution_device", "cpu"),
        ("fallback_used", 0),
        ("fallback_used", True),
        ("fallback_used", None),
    ],
)
def test_receipt_fails_closed(job, receipt, key, value):
    receipt[key] = value
    with pytest.raises(ValueError):
        verify_native_receipt(job, receipt)


@pytest.mark.parametrize("mutation", ["bad_hash", "wrong_shape", "nan", "duplicate", "missing"])
def test_port_integrity(job, receipt, mutation):
    rows = receipt["outputs"]
    if mutation == "bad_hash":
        rows[0]["sha256"] = "b" * 64
    elif mutation == "wrong_shape":
        rows[0]["shape"] = [1, 2]
    elif mutation == "nan":
        rows[0]["values"] = [float("nan")]
    elif mutation == "duplicate":
        rows[1] = deepcopy(rows[0])
    else:
        rows.pop()
    with pytest.raises(ValueError):
        verify_native_receipt(job, receipt)


def test_tensor_contract_rejects_invalid_input():
    spec = TensorSpec(0, (1, 1))
    for values in ([True], [float("inf")], [1e50], [], [1, 2], ["1"]):
        with pytest.raises(ValueError):
            tensor_digest(spec, values)
    for dimensions in ((0,), (True,), (1_000_001,), ()):
        with pytest.raises(ValueError):
            TensorSpec(0, dimensions)


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://example.org/infer",
        "file:///tmp/a",
        "https://user:password@example.org/infer",
        "http://127.0.0.1/",
        "https://example.org/infer?secret=key",
    ],
)
def test_endpoint_is_explicit_and_safe(endpoint):
    with pytest.raises(ValueError):
        NativeJobClient(endpoint)


def test_client_does_not_retry_or_fall_back(job):
    client = NativeJobClient("http://127.0.0.1:1/infer", timeout=0.1)
    with pytest.raises(OSError):
        client.run(job)

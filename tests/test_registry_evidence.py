from copy import deepcopy

import pytest

from mx3_public_shim.native_jobs import TensorSpec
from mx3_public_shim.registry_evidence import RegistryExpectation, verify_registry_evidence


@pytest.fixture
def evidence():
    # Metadata contract fixture, explicitly not a physical inference receipt.
    expected = RegistryExpectation(
        "vision", "model", "a" * 64, (TensorSpec(0, (2,)),), "mx3-hardware"
    )
    status = {
        "stale": False,
        "snapshot_age_s": 0.5,
        "worker_pid": 10,
        "native": {
            "worker_pid": 10,
            "device_id": 0,
            "provider": "mx3",
            "fallback_used": False,
            "chip_count": 4,
            "completed_requests": 3,
        },
        "models": [
            {
                "model_id": "model",
                "sha256": "a" * 64,
                "worker_pid": 10,
                "registered_ready": True,
                "registration_eligible": True,
                "synthetic_compile_only": False,
                "consumer_ready": True,
            }
        ],
    }
    row = {
        "job_id": "job",
        "receipt_id": "receipt",
        "capability_id": "vision",
        "dfp_sha256": "a" * 64,
        "state": "completed",
        "provider": "mx3",
        "execution": "mx3-hardware",
        "worker_pid": 10,
        "device_id": 0,
        "fallback_used": False,
        "output_count": 2,
        "output_sha256": "c" * 64,
        "outputs": [{"port": 0, "elements": 2, "finite": True, "sha256": "c" * 64}],
    }
    after = deepcopy(status)
    after["native"]["completed_requests"] += 1
    return expected, {
        "before": status,
        "after": after,
        "submitted": {"job": row},
        "fetched": {"receipt": deepcopy(row)},
    }


def test_metadata_only_not_full_tensor_or_hardware_proof(evidence):
    expected, observation = evidence
    result = verify_registry_evidence(expected, **observation)
    assert result["metadata_consistent"] is True
    assert result["full_tensor_digest_recomputed"] is False
    assert result["independent_hardware_verified"] is False


@pytest.mark.parametrize(
    "mutation",
    [
        "stale",
        "no_registration",
        "synthetic",
        "worker_change",
        "no_progress",
        "missing_receipt",
        "fallback",
        "wrong_port",
        "hash_disagreement",
        "nonfinite",
    ],
)
def test_metadata_fails_closed(evidence, mutation):
    expected, observation = evidence
    if mutation == "stale":
        observation["before"]["stale"] = True
    elif mutation == "no_registration":
        observation["before"]["models"] = []
    elif mutation == "synthetic":
        observation["before"]["models"][0]["synthetic_compile_only"] = True
    elif mutation == "worker_change":
        status = observation["after"]
        status["worker_pid"] = status["native"]["worker_pid"] = status["models"][0][
            "worker_pid"
        ] = 11
    elif mutation == "no_progress":
        observation["after"]["native"]["completed_requests"] = 3
    elif mutation == "missing_receipt":
        observation["fetched"] = {}
    elif mutation == "fallback":
        observation["submitted"]["job"]["fallback_used"] = True
    elif mutation == "wrong_port":
        observation["submitted"]["job"]["outputs"][0]["port"] = 1
    elif mutation == "hash_disagreement":
        observation["fetched"]["receipt"]["outputs"][0]["sha256"] = "d" * 64
    else:
        observation["submitted"]["job"]["outputs"][0]["finite"] = False
    with pytest.raises(ValueError):
        verify_registry_evidence(expected, **observation)


def test_single_port_aggregate_is_port_hash(evidence):
    expected, observation = evidence
    for row in (observation["submitted"]["job"], observation["fetched"]["receipt"]):
        row["output_sha256"] = "b" * 64
    with pytest.raises(ValueError, match="aggregate hash"):
        verify_registry_evidence(expected, **observation)


def test_single_port_null_aggregate_rejected(evidence):
    expected, observation = evidence
    for row in (observation["submitted"]["job"], observation["fetched"]["receipt"]):
        row["output_sha256"] = None
    with pytest.raises(ValueError, match="aggregate hash"):
        verify_registry_evidence(expected, **observation)


def multiport_evidence(evidence):
    expected, observation = evidence
    expected = RegistryExpectation(
        expected.capability_id,
        expected.model_id,
        expected.dfp_sha256,
        (TensorSpec(0, (2,)), TensorSpec(1, (3,))),
        expected.execution,
    )
    for row in (observation["submitted"]["job"], observation["fetched"]["receipt"]):
        row["output_count"] = 5
        row["output_sha256"] = None
        row["outputs"].append({"port": 1, "elements": 3, "sha256": "d" * 64, "finite": True})
    return expected, observation


def test_multiport_explicit_null_aggregate(evidence):
    expected, observation = multiport_evidence(evidence)
    result = verify_registry_evidence(expected, **observation)
    assert result["reported_output_sha256"] is None
    assert result["reported_port_sha256"] == {0: "c" * 64, 1: "d" * 64}
    assert result["full_tensor_digest_recomputed"] is False


@pytest.mark.parametrize("mutation", ["aggregate", "count", "port_hash", "missing_aggregate"])
def test_multiport_rejects_inconsistent_metadata(evidence, mutation):
    expected, observation = multiport_evidence(evidence)
    row = observation["fetched"]["receipt"]
    if mutation == "aggregate":
        row["output_sha256"] = "f" * 64
    elif mutation == "count":
        row["output_count"] = 4
    elif mutation == "missing_aggregate":
        row.pop("output_sha256")
    else:
        row["outputs"][1]["sha256"] = "e" * 64
    with pytest.raises(ValueError):
        verify_registry_evidence(expected, **observation)

from copy import deepcopy

import pytest

from mx3_public_shim.native_jobs import TensorSpec
from mx3_public_shim.registry_evidence import RegistryExpectation, verify_registry_evidence


@pytest.fixture
def evidence():
    # Metadata contract fixture, explicitly not a physical inference receipt.
    expected = RegistryExpectation("vision", "model", "a" * 64, (TensorSpec(0, (2,)),), "native")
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
        "execution": "native",
        "worker_pid": 10,
        "device_id": 0,
        "fallback_used": False,
        "output_sha256": "b" * 64,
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

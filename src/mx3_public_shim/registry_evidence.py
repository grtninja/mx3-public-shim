"""Validate metadata-only receipts from a separately installed native registry.

This module performs no network requests. It validates supplied observations
without treating sampled outputs or service assertions as physical proof.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from .native_jobs import TensorSpec, _digest


@dataclass(frozen=True, slots=True)
class RegistryExpectation:
    capability_id: str
    model_id: str
    dfp_sha256: str
    outputs: tuple[TensorSpec, ...]
    execution: str


def _owner(
    status: dict[str, Any], expected: RegistryExpectation, max_age_seconds: float
) -> tuple[int, int, int]:
    age = status.get("snapshot_age_s")
    if (
        status.get("stale") is not False
        or type(age) not in (float, int)
        or not math.isfinite(age)
        or not 0 <= age <= max_age_seconds
    ):
        raise ValueError("native registry status is stale or lacks freshness evidence")
    native = status.get("native")
    if not isinstance(native, dict):
        raise ValueError("native owner evidence missing")
    pid = status.get("worker_pid")
    device = native.get("device_id")
    completed = native.get("completed_requests")
    if (
        type(pid) is not int
        or pid <= 0
        or native.get("worker_pid") != pid
        or type(device) is not int
        or device < 0
        or native.get("provider") != "mx3"
        or native.get("fallback_used") is not False
        or type(completed) is not int
        or completed < 0
        or type(native.get("chip_count")) is not int
        or native["chip_count"] <= 0
    ):
        raise ValueError("native owner is not established")
    models = status.get("models")
    if not isinstance(models, list):
        raise ValueError("native registration evidence missing")
    matches = [
        row for row in models if isinstance(row, dict) and row.get("model_id") == expected.model_id
    ]
    if len(matches) != 1:
        raise ValueError("registered model not uniquely selected")
    row = matches[0]
    if (
        row.get("sha256") != expected.dfp_sha256
        or row.get("worker_pid") != pid
        or row.get("registered_ready") is not True
        or row.get("registration_eligible") is not True
        or row.get("synthetic_compile_only") is not False
        or row.get("consumer_ready") is not True
    ):
        raise ValueError("registered model is not ready for the expected native owner")
    return pid, device, completed


def verify_registry_evidence(
    expected: RegistryExpectation,
    *,
    before: dict[str, Any],
    submitted: dict[str, Any],
    fetched: dict[str, Any],
    after: dict[str, Any],
    max_age_seconds: float = 30.0,
) -> dict[str, Any]:
    """Cross-check fresh registration, same-owner completion and fetched receipt.

    Sample-only outputs cannot be rehashed. Return that limitation explicitly;
    no fabricated full-tensor integrity or accelerator performance claim.
    """
    _digest(expected.dfp_sha256)
    if not 0 < max_age_seconds <= 300:
        raise ValueError("invalid freshness limit")
    pid, device, previous = _owner(before, expected, max_age_seconds)
    after_pid, after_device, completed = _owner(after, expected, max_age_seconds)
    if (pid, device) != (after_pid, after_device) or completed <= previous:
        raise ValueError("worker changed or completed counter did not advance")
    job, receipt = submitted.get("job"), fetched.get("receipt")
    if not isinstance(job, dict) or not isinstance(receipt, dict):
        raise ValueError("job and independently fetched receipt must be present")
    for key in ("job_id", "receipt_id"):
        if not isinstance(job.get(key), str) or not job[key] or receipt.get(key) != job[key]:
            raise ValueError(f"receipt mismatch: {key}")
    for key, value in {
        "capability_id": expected.capability_id,
        "dfp_sha256": expected.dfp_sha256,
        "state": "completed",
        "provider": "mx3",
        "execution": expected.execution,
        "worker_pid": pid,
        "device_id": device,
        "fallback_used": False,
    }.items():
        if any(
            type(row.get(key)) is not type(value) or row[key] != value for row in (job, receipt)
        ):
            raise ValueError(f"registry evidence mismatch: {key}")
    wanted = {spec.port: math.prod(spec.shape) for spec in expected.outputs}
    if not wanted or len(wanted) != len(expected.outputs):
        raise ValueError("expected port contract is invalid")
    port_hashes = {}
    for row in (job, receipt):
        if type(row.get("output_count")) is not int or row["output_count"] != sum(wanted.values()):
            raise ValueError("registry aggregate element count mismatch")
        outputs = row.get("outputs")
        if not isinstance(outputs, list) or len(outputs) != len(wanted):
            raise ValueError("registry output count mismatch")
        observed = {}
        for output in outputs:
            if not isinstance(output, dict):
                raise ValueError("registry output is not an object")
            port = output.get("port")
            elements = output.get("elements")
            if (
                type(port) is not int
                or port not in wanted
                or port in observed
                or type(elements) is not int
                or elements != wanted[port]
                or output.get("finite") is not True
            ):
                raise ValueError("registry output port/element evidence mismatch")
            observed[port] = _digest(output.get("sha256"))
        if port_hashes and observed != port_hashes:
            raise ValueError("registry output hashes disagree with fetched receipt")
        port_hashes = observed
    # Single-port aggregate is that port's hash. A multiport aggregate has
    # no declared byte-concatenation codec; require explicit null from both.
    expected_aggregate = next(iter(port_hashes.values())) if len(port_hashes) == 1 else None
    for row in (job, receipt):
        if "output_sha256" not in row or row["output_sha256"] != expected_aggregate:
            raise ValueError("registry aggregate hash does not match the port contract")
    return {
        "receipt_id": job["receipt_id"],
        "worker_pid": pid,
        "device_id": device,
        "reported_port_sha256": port_hashes,
        "reported_output_sha256": job["output_sha256"],
        "metadata_consistent": True,
        "full_tensor_digest_recomputed": False,
        "independent_hardware_verified": False,
    }

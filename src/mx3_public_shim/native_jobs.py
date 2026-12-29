"""Portable, fail-closed verification for specialised MX3 tensor jobs.

This is a client contract, not a MemryX driver or a language-model provider.
The operator supplies an endpoint implementing the documented contract.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import struct
from dataclasses import dataclass
from typing import Any
from urllib import request
from urllib.parse import urlsplit

MAX_ELEMENTS = 1_000_000
MAX_BODY_BYTES = 32 * 1024 * 1024
_SHA256 = re.compile(r"^[a-f0-9]{64}$")


def _digest(value: str) -> str:
    if not isinstance(value, str) or not _SHA256.fullmatch(value):
        raise ValueError("expected a lowercase SHA-256 digest")
    return value


@dataclass(frozen=True, slots=True)
class TensorSpec:
    port: int
    shape: tuple[int, ...]

    def __post_init__(self) -> None:
        if type(self.port) is not int or not 0 <= self.port <= 255:
            raise ValueError("invalid port")
        if (
            not self.shape
            or len(self.shape) > 8
            or any(type(dim) is not int or dim <= 0 for dim in self.shape)
        ):
            raise ValueError("invalid tensor shape")
        if math.prod(self.shape) > MAX_ELEMENTS:
            raise ValueError("tensor exceeds element limit")

    def as_payload(self) -> dict[str, Any]:
        return {"port": self.port, "shape": list(self.shape), "dtype": "float32"}


def tensor_digest(spec: TensorSpec, values: list[float]) -> str:
    """Hash canonical IEEE-754 little-endian f32 values, rejecting nonfinite data."""
    if not isinstance(values, list) or len(values) != math.prod(spec.shape):
        raise ValueError("tensor length does not match shape")
    digest = hashlib.sha256()
    for value in values:
        if type(value) not in (int, float):
            raise ValueError("tensor values must be numeric")
        try:
            packed = struct.pack("<f", value)
            if not math.isfinite(struct.unpack("<f", packed)[0]):
                raise ValueError("tensor contains non-finite float32 data")
        except (OverflowError, struct.error) as exc:
            raise ValueError("tensor value cannot be represented as float32") from exc
        digest.update(packed)
    return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class NativeJob:
    job_id: str
    model_id: str
    dfp_sha256: str
    input_spec: TensorSpec
    input_values: list[float]
    outputs: tuple[TensorSpec, ...]
    worker_id: str

    def payload(self) -> dict[str, Any]:
        _digest(self.dfp_sha256)
        if not all(
            isinstance(v, str) and 0 < len(v) <= 128
            for v in (self.job_id, self.model_id, self.worker_id)
        ):
            raise ValueError("invalid job or model identifier")
        if (
            not self.outputs
            or len(self.outputs) > 32
            or len({spec.port for spec in self.outputs}) != len(self.outputs)
        ):
            raise ValueError("invalid output port contract")
        if sum(math.prod(spec.shape) for spec in self.outputs) > MAX_ELEMENTS:
            raise ValueError("combined output exceeds element limit")
        return {
            "schema": "mx3-native-job/v1",
            "job_id": self.job_id,
            "worker_id": self.worker_id,
            "model_id": self.model_id,
            "dfp_sha256": self.dfp_sha256,
            "input": {
                **self.input_spec.as_payload(),
                "values": self.input_values,
                "sha256": tensor_digest(self.input_spec, self.input_values),
            },
            "outputs": [spec.as_payload() for spec in self.outputs],
        }


def verify_native_receipt(job: NativeJob, response: dict[str, Any]) -> dict[str, Any]:
    """Validate returned tensors and an explicitly asserted device origin.

    A matching digest verifies tensor integrity, not the worker's physical
    hardware assertion. Device-origin proof requires independent host telemetry.
    """
    payload = job.payload()
    if not isinstance(response, dict):
        raise ValueError("native receipt must be an object")
    required = {
        "schema": "mx3-native-receipt/v1",
        "job_id": job.job_id,
        "model_id": job.model_id,
        "worker_id": job.worker_id,
        "dfp_sha256": job.dfp_sha256,
        "input_sha256": payload["input"]["sha256"],
        "state": "completed",
        "execution_device": "mx3",
        "fallback_used": False,
    }
    for key, value in required.items():
        if type(response.get(key)) is not type(value) or response[key] != value:
            raise ValueError(f"receipt mismatch: {key}")
    worker = response.get("worker_id")
    if not isinstance(worker, str) or not 0 < len(worker) <= 128:
        raise ValueError("missing worker identity")
    rows = response.get("outputs")
    if not isinstance(rows, list) or len(rows) != len(job.outputs):
        raise ValueError("receipt output count mismatch")
    indexed = {}
    for row in rows:
        if not isinstance(row, dict) or type(row.get("port")) is not int:
            raise ValueError("invalid output port")
        if row["port"] in indexed:
            raise ValueError("duplicate output port")
        indexed[row["port"]] = row
    for spec in job.outputs:
        row = indexed.get(spec.port)
        if (
            row is None
            or row.get("dtype") != "float32"
            or row.get("shape") != list(spec.shape)
            or any(type(dim) is not int for dim in row.get("shape", []))
        ):
            raise ValueError("output tensor contract mismatch")
        if _digest(row.get("sha256")) != tensor_digest(spec, row.get("values")):
            raise ValueError("output tensor digest mismatch")
    return response


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class NativeJobClient:
    """Explicit endpoint only; never routes a failure to CPU or chat."""

    def __init__(
        self, endpoint: str, *, timeout: float = 20.0, bearer_token: str | None = None
    ) -> None:
        parsed = urlsplit(endpoint)
        # Credentials are optional only on trusted loopback. Remote traffic
        # must use HTTPS to avoid revealing input tensors.
        loopback = parsed.hostname in {"127.0.0.1", "::1", "localhost"}
        if (
            (parsed.scheme != "https" and not (parsed.scheme == "http" and loopback))
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or not parsed.path.strip("/")
        ):
            raise ValueError("expected an explicit HTTPS or loopback HTTP job endpoint")
        if not math.isfinite(timeout) or not 0 < timeout <= 300:
            raise ValueError("invalid timeout")
        self.endpoint = endpoint
        self.timeout = timeout
        self._token = bearer_token
        self._opener = request.build_opener(request.ProxyHandler({}), _NoRedirect())

    def run(self, job: NativeJob) -> dict[str, Any]:
        data = json.dumps(job.payload(), allow_nan=False, separators=(",", ":")).encode()
        if len(data) > MAX_BODY_BYTES:
            raise ValueError("job body exceeds size limit")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        req = request.Request(self.endpoint, data=data, headers=headers, method="POST")
        with self._opener.open(req, timeout=self.timeout) as response:
            raw = response.read(MAX_BODY_BYTES + 1)
        if len(raw) > MAX_BODY_BYTES:
            raise ValueError("receipt body exceeds size limit")
        return verify_native_receipt(job, json.loads(raw))

# Native MX3 tensor jobs (portable contract, v1)

This library provides an **explicit** client for a native accelerator service
that implements this contract. It is independent of the OpenAI-compatible
chat/embedding provider chain and does not contact a vendor manager,
launch a private daemon, load a model, or use a CPU reference on failure.

Use an independently installed native worker to expose a compatible compiled
DFP through an operator-configured job URL. MemryX provides a native Windows
C++ runtime; the direct Python accelerator runtime remains a separate Linux
path. A Python client on Windows can call a compatible native worker, but
installing this package alone does not create native hardware inference.
See [MemryX developer documentation](https://developer.memryx.com/) for
supported runtime, compiler and model workflows.

## Request and receipt

Requests use `schema: mx3-native-job/v1`, a unique `job_id`, an expected `worker_id`, a worker-defined
`model_id`, its compiled `dfp_sha256`, one input `{port, shape, dtype,
values, sha256}`, and explicit expected output ports `{port, shape, dtype}`.
The current client supports fixed-shape float32 only, and at most 1,000,000
input or combined output elements per job. The shape/layout and preprocessing
must match the compiled model. The client does not convert ONNX or guess
preprocessing. Float32 matching hashes encode IEEE-754 little-endian values.

A successful receipt has `schema: mx3-native-receipt/v1`, the matching job,
model, DFP and input digest, `state: completed`, `execution_device: mx3`,
an explicit Boolean `fallback_used: false`, `worker_id`, and a list of
output objects with the expected ports, shapes, dtype, full values and SHA-256.
The client checks tensor lengths, finite values, and recomputes each digest.
Missing evidence, an endpoint failure, a stale/mismatched receipt, unexpected
output, or a fallback is an error. Reported hardware identity is a worker
assertion; these checks establish output integrity, not independent proof
that an accelerator performed the work. Compare device and workload telemetry
from the host before reporting hardware acceptance or performance.

```python
from mx3_public_shim.native_jobs import NativeJob, NativeJobClient, TensorSpec

# Example contract only: use the actual deployed model and expected ports.
client = NativeJobClient(operator_configured_job_url)
job = NativeJob(
    job_id=unique_job_id,
    worker_id=expected_worker_id,
    model_id=registered_model_id,
    dfp_sha256=compiled_model_sha256,
    input_spec=TensorSpec(0, (1, 2)),
    input_values=[0.0, 1.0],
    outputs=(TensorSpec(0, (1, 1)),),
)
receipt = client.run(job)
```

HTTP is allowed only for explicit loopback URLs; use HTTPS for remote workers.
No endpoint is supplied by default. The client disables redirects and proxy
discovery. A caller can supply a bearer token directly where the worker supports
one. This client never automatically retries a failed inference.

## Evidence and readiness

Hardware visibility, runtime availability, model registration, job completion,
and user/application acceptance are separate milestones. The public UI's
existing provider-chain selection describes a route, not the provenance of a
completed native inference. The direct Linux adapter currently lacks a
model-specific tensor implementation, so visibility no longer advertises an
executable embedding provider. The CPU reference is synthetic interface test
data, not an accelerator result.

Real accelerator tests need a matching DFP, licensed inputs, exact model I/O,
actual completed output tensors, and independent device/worker telemetry. The
included tests exercise protocol and rejection behavior only; they are not
physical-device benchmarks and never claim hardware readiness.

## Metadata-only registry integrations

Some native services expose a registered DFP catalog, owner and completed-job
counter, and a separately fetched inference receipt containing only per-port
digest announcements and output summaries. The standalone
`registry_evidence.verify_registry_evidence` helper accepts those supplied
observations. It checks fresh pre/post status, consistent worker identity and
device, model hash, registration eligibility, advancing completed count,
explicit native non-fallback completion, exact expected output ports and
lengths, finite flags, and matching digest strings in the submission and
independently fetched receipt. Aggregate element counts must equal the sum of
all port lengths. A single-port aggregate digest must equal its port digest;
multiport aggregate digests must be explicitly null, with all individual port
digests matched.

The metadata helper does not send any network requests or guess the endpoint
or execution label. A separate adapter must map the deployed service's actual
contract. It cannot independently verify full output values when only samples
are present, bind a job to the exact original input if its digest is missing,
or prove physical hardware provenance. The result explicitly reports those
limitations; prefer the full-tensor contract where available.

# 32-QP prefilled concurrent control

TileXR candidate `1e708c5cd83c8545e67ecda9e69e3f868d8ab210` expands the
13% BS512 concurrent test to four QPs per cross-8P peer (32 per rank).
Eight RDMA cores each own four QPs; the original 40-core gate remains.
Token groups partition the original tasks without increasing traffic. Preflight
retains eight writes per rank. Independent allocation, slot offset 288, two SGEs,
scalar prefilled WQEs, last-WQE CQ signaling and queue limit 256 remain.
This checks QP-count coverage; it does not validate full-operator MEM registration
or dynamic vector WQE encoding. Full operator source files are unchanged.

`prefilled_dual32_run.py` builds only the control worker/kernel after fetching the
fixed source and dependencies on green and uploading to server184. It checks NPU
0..15 and RDMA owners before launching one new trial. No reboot/reset or automatic
retry occurs. Pass requires 16 ranks with all 61 rounds, all CQ contracts and byte
verification, plus transport overlap in measured rounds. Results and per-QP CQ
state remain in the server trial directory. The original experiment has no stage
trace; per-queue doorbell/CQ timestamps remain in the JSONL records.

Bridge arguments:

```json
{
  "host": "root@90.90.93.184",
  "revision": "1e708c5cd83c8545e67ecda9e69e3f868d8ab210",
  "qualification": "",
  "trial": "trial1"
}
```

On failure, invoke the same script with `saved_only=true`; this reads bounded
saved logs, failure samples and 4P direction counts without rebuilding/running.
Failure-only direction counts cover ranks with saved failure snapshots, not
necessarily all 512 active QPs. Initialization failure may have no queue records.
`build_failure.py` reads retained build errors if compilation fails. Exit 10
means the experiment failed even if evidence collection succeeded.

## Queue-capacity control

Candidate `7c2fa2248fdfbed46e40168da9f4421fa83f598d` changes only the
worker's queue limit from 256 to 4096 and the summary configuration label.
The prefilled kernel, QP task partition and 61-round test are unchanged.
Use the same entry with that revision and a fresh commit-specific `trial1`.
The collector also reports a histogram of actual SQ/CQ depths from all 512 QP
initialization lines; a successful test requires that capacity evidence.
No hardware result is asserted before execution.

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

## MEM subarena and slot-start control

Candidate `3a5eb2cbd621cb0fd01ac86938f2861e36540f10` uses the full operator's
MEM domain73 and owner-offset alignment for the RDMA allocation. Register the
full 276824064B subarena; retain the prefilled layout within its first 138412032B.
RDMA payload destination offset is 0, with a 4096B-aligned start, and the Host
oracle follows that layout including the unwritten 288B tail. The scalar prefill,
SQ publication, SendFour doorbells/CQ code, 32 QPs and queue limit4096 remain.
URMA keeps its separate allocation. No dual URMA registration of the MEM arena
or real MEM forwarding occurs in this control.

Use the same entry with the new revision and trial1. The collector reports all
16 MEM allocation/alignment records and checks them on success. Error logs and
failure snapshots remain available under the commit-specific server directory.
This changes memory origin and payload alignment together; keep conclusions
limited to the tested combination. Actual compilation and hardware results
remain pending until that EXEC finishes.

## Same-arena dual registration control

Candidate `3263fa48587188c72085ddb7b31c7d632f18822c` matches the full worker's
registration order: comm0, MEM domain73 owner-aligned subarena, URMA registration
of the full 264MiB, NDA provider and 32 QP creation/connection, then RDMA registration
of exactly the same base/extent. It checks all peers against the URMA registry.
Both transports actively use this registered arena, not an idle extra registration.

RDMA retains [0,132MiB). URMA occupies [132,184MiB), using a dual-only 3MiB group
stride (192 slots/core; fixed workload max134) to avoid overlap inside264MiB.
Traffic and prefilled RDMA encoding/publication/CQ remain; standalone URMA keeps
its10MiB default stride. Record the URMA placement change when interpreting timing.
This does not run real MEM forwarding or production dynamic WQE encoding.

Use the same entry/revision/trial1. The collector requires16 DUAL records on
success and checks URMA/RDMA base/length equality against the MEM owner records.
No reboot, reset, fallback or automatic retry. Hardware validation is pending.

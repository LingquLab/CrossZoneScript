# Pod-C 64P whole-branch comparison

Candidate: `codex/urma-dispatch-data-as-flag-ep16`, fixed at
`685c8ac49ad4eb8aad2fd7a995e5b18180578d95`.
Baseline: MegaMoE fast-start, `6ed077d7fc75c46ca328fd1b08f9997caa4ca719`.
The candidate uses M256/N256; baseline uses M128/N512. Scheduling also differs,
so these measurements compare complete branches, not the isolated data-as-flag change.

`prepare.py` runs on the green PC: fetch pinned source, reuse existing baseline
artifacts in place, build candidate Host and eight device variants on CPU, validate native
cache identities, then sequentially deploy into existing `deepep_test` containers.
No NPU initialization, resource wait or environment installation occurs here.
Candidate files and logs live under the original `/home/hzy/test-runs` hierarchy;
baseline artifacts stay in their existing directory. Before deployment, the original
filesystem must fit the candidate archive and unpacked files plus a 256MiB reserve.
Content hashes detect
shared visibility before copying. Per-node abort markers prevent shared-path collisions.

After an offline PASS, `run.py` executes one bounded foreground chunk. Pod-C
`.57`–`.64` run both Dispatch URMA and Combine URMA v0, BS256/512/1024,
EP384, K6, H5120/I2304, one shared expert, balanced routing, RMS off and clamp10.
Each case uses an independent MTE reference buffer, three correctness rounds,
50 warmups and 50 measured rounds. Clock alignment waits occur outside Events.
The reported latency is the mean of each round's maximum Event duration over 64 ranks.
Runtime compiler wrappers prohibit actual JIT; cache misses stop the test.

Order: candidate256, baseline256, baseline512, candidate512, candidate1024,
baseline1024. One 50-round run per branch and size does not establish long-term
variance. Resource gates poll every10 seconds for up to1800 seconds per attempt; a resource wait timeout ends the round.
Proven occupancy conflicts retry after30 seconds and confirmed task cleanup.
Kernel execution/correctness faults, unknown post-launch failures and unclassified
initialization failures stop the controller and retain records, tracebacks,
worker/device logs and a fault manifest. External PIDs are never signalled.
Completed cases are not replayed. A `retry_pending` result needs the next chunk;
inspect saved state after interrupted or unknown effects before any continuation.

CPU verification:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 podc_dataflag_compare/check_harness_cpu.py
PYTHONDONTWRITEBYTECODE=1 python3 podc_dataflag_compare/check_retry_cpu.py
```

`diagnostics.py` reads saved state without relaunching tests. Hardware correctness,
cache availability and performance remain unverified until green results arrive.

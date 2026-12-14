# m128 BS32/64/128, Pod C 64P

Pinned business commit: `409f609c672d16b368ea97001daa91b7e8c94012`.
Reuse existing `deepep_test` containers on hosts .57–.64; source stays unchanged.
Dispatch MTE, Combine URMA v0, timer off; EP384, topK6, H5120, I2304,
one shared expert, balanced routing, RMSNorm off, clamp 10.

Run `prepare_run.py` first. It reuses the original m128 Host extension, builds
six small-BS performance/reference variants and two clock kernels offline,
checks native cache keys and compilation guards, then deploys to all eight hosts.
No NPU initialization or resource polling occurs in that phase.

After offline PASS, `run_all.py` deploys and verifies runtime scripts before
CPU worker prestart. Each BS waits at most 300 seconds, polling every 10 seconds.
All eight nodes must acquire the existing locks and pass the occupancy check.
Unknown or foreign occupancy stops own workers; no automatic failure retry.
Each case checks correctness three times, warms up 50 times and measures 50
aligned launches, taking max latency over 64 ranks each round.
Actual runtime JIT is forbidden; cache misses fail and release task resources.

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

## User-authorized two-hour campaign

`run_bounded_campaign.py` resumes the saved `20261214T155617391815Z` resource
timeout after checking cleanup, redeploying/verifying the prepared runtime, and
creating a new one-use receipt. It does not rebuild kernels or change business
source. The deadline is set once before runtime verification and remains fixed.

The green bastion polls occupancy every 10 seconds. Each new round waits at most
1800 seconds, capped by the remaining 7200-second total budget. A confirmed
resource conflict may retry even after a fused launch, provided there are no
rank errors or device/correctness/cache failure classification and all eight
nodes confirm own-process cleanup. Resource-wait timeouts may also start a new
round inside the same total budget. Retries pause for 10 seconds.

Successful batch sizes are retained and skipped. Other failures stop the
campaign. At the fixed deadline, grant/response/worker waits are bounded and own
workers are stopped; final cleanup may require a short grace period. Full
attempt states remain in `state-history`, while the final response bounds its
attempt list. Blue does not perform the polling and need not remain executing.

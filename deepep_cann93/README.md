# CANN 9.3 isolated DeepEP series

TileXR is excluded. Candidate revisions and launcher argv come from the green
series' immutable plan; the guard does not substitute code or relax validation.

`coordinator.py` holds one session-wide OS lock. It starts two foreground SSH
guard channels, requires both recent arm receipts before releasing either
launcher, and sends heartbeats every second. Initial unavailability retries at
30-second intervals without device processes. Both hosts must then remain idle
for thirty seconds, with five-second checks, before the final arm checks. This
avoids repeatedly launching into gaps between another user's benchmark cases.
A failure after launch stops the
series; interrupted samples cannot be accepted.

`guard.py` enumerates the actual 16 NPU selectors, checks process occupancy,
health and current faults, and treats missing/unparsed/failed probes as
unavailable. The run interval is two seconds after a probe; the probe has an
eight-second budget. These are software scheduling budgets, not hard realtime
or an atomic reservation against other users. All probe and signal timestamps
are retained to report actual latency. Cross-host arm receipts must be at most
one second old; each remote launch requires an arm at most two seconds old.

Foreign device PIDs, unknown ownership, probe failures, heartbeat loss or stdin
EOF request cancellation. The local watchdog checks every 100 ms; TERM targets
only pidfds captured for the created launcher or descendants carrying its unique
environment nonce and compatible start time. Their actual PID/PPID/PGID/session
and start ticks are recorded. An unrelated PID is never signaled. After three
seconds, still-live verified owned processes receive KILL; unresolved cleanup
blocks acceptance and subsequent experiments. Unknown session members are
recorded and not signaled. The heartbeat timeout is eight seconds.

No SDK changes, reset or broad process cleanup are implemented. New wheels,
native libraries and JIT caches must identify the actual CANN 9.3 toolchain;
pre-existing SHMEM runtime hashes remain explicit external dependency identity.

`foundation.py` runs before wheel/JIT work. Under the same joint guard, it checks
the installed Torch/Torch-NPU imports and all sixteen runtime devices per host
with H2D/D2H, FP32 add/matmul, BF16 conversion and synchronization. Versions and
actually loaded libraries are recorded. A missing result, interruption, numerical
failure or non-9.3 library closure keeps `prepare.py` blocked. Passing these basic
checks does not establish RDMA, collective correctness or performance, and does
not silently upgrade the user's Python packages.

CPU-only regressions exercise peer admission, serialization, foreign occupation,
probe failure, control disconnect, peer cancellation and unrelated-process
preservation. Passing them is guard evidence, not NPU compatibility evidence.

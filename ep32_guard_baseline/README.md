Pinned private-guard EP32 BS32 baseline

Entry: launch.py (Windows Bridge foreground controller). Only the bound
2c4dfb09-265e-4656-a1a9-74161d9e03bc session may dispatch this entry.

Product: existing fresh CANN9.3 all-source build, native 433ecd2 and SHMEM b41a8fa.
No product rebuild or code patch. No preload, no performance sample.
Two hosts x16, B32/M32/H3584/K8/E384, fp8/int32, seed20261128,
normal route, TCPStore, dispatch-only, skip-perf-test, FD65536.

New UUID root, nonce, empty EP_JIT_CACHE_DIR and exclusive launch ledger.
A fixed one-shot controller claim prevents replay. The earlier claim is untouched.
Private candidate guard SHA8173cfeaa5edc2e141c97f9b8eb48a439b9e71bd143c401eaef5487e00bb0481.
Original installed guard remains untouched. Both classes OwnedSession and Guard
must be AST-identical to the installed SHA31d90 guard. Each host runs all
26 reviewed CPU regressions plus 4 admission wrapper regressions before polling.

The original coordinator supplies 30s stable idle, two-phase arm and global lock.
Admission wait <=1800s. Config launcher timeout900s; the unchanged coordinator
also imposes its original, earlier 700s per-attempt cap. Only NOT_LAUNCHED_WAIT
can repeat admission; a released device launch never automatically repeats.
All32 verified idle, query uncertainty, real foreign processes and unknown process
identity remain fail-closed. Owner existence (not tuple truthiness) determines
whether admission-only ports can be checked; exiting own sockets are not rechecked.

Only unchanged OwnedSession pidfd cleanup sends signals. The reporter is read-only.
A numeric report must explicitly pass, match the exact shape/seed and prior route
SHA, and both guards must exit0 with accepted samples and cleanup confirmed.
Completed reports under rejected guards do not count as baseline PASS.
Actual IPv6 socket endpoints are compared to unique GID1 inventory mappings;
this is not claimed to verify QP sgid_index. Unknown FD observation is reported
UNKNOWN; a measured mismatch fails. All worker setup explicitly sets FD65536.

Blue checks: syntax for every resource, 30 CPU regressions; mock remote prepare
including private copy, SHA/AST tests and generated shell bash-n; real coordinator
string-agent-path dry call using fake subprocess pipes (no SSH/NPU).

Admission recovery entry: recovery.py (new task/claim only).
It reads the previous private-guard-all93-1ce0fc3a1ce2 claim without changing it,
records coordinator intent separately from started events, and audits exact remote
ledgers, ownership/start events, zero worker samples, unused cache and no live
matching processes. A real started event, any contradictory evidence or unknown
state blocks recovery. Historical NO_ACTIVE_OWNER observations are returned with
card/PID/recorded process identity and timestamps, not inferred from later exits.

The private coordinator_recovery.py changes scheduling only. A negative snapshot
revokes readiness and arm state. Actual started_hosts still requires guard started
events. A launch intent rejected by both guards can be classified for waiting,
but a fresh attempt requires an independent positive remote no-launch proof.
No positive proof means no retry. The deadline caps further admission attempts.
The candidate guard8173, OwnedSession, product, launcher parameters and cleanup
implementation remain unchanged. New root/nonce/cache/ledger and recovery claims
are independent of all previous runs. No actual baseline launch repeats.

CPU validation now totals41: prior30 +5 coordinator scheduling +6 no-launch-proof
fixture tests. Green Windows repeats11 scheduling/proof tests, and each green
server repeats30 guard/admission tests before any device admission.

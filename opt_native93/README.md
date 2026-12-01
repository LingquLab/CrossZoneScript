Native UBX optimization: exact CANN9.3 CPU builds

Entry build.py is CPU-only and cannot start a device test. It builds independent
native wheels/runtime environments for2609,807,2dac using the verified fresh
CANN9.3 SHMEM SDK from cann93-all-source-5ce4548d (four hashes must match both hosts).
It does not reuse old native binaries, JIT caches or T101 SDK. SHMEM is not rebuilt
again: it is explicitly reused from the completed all-source9.3 build.

Native source revisions/parents are pinned in pins.json. Both advertised upstream
fork refs807/2dac were checked on blue before delivery.2609 is their direct parent.
All four dependency source commits must match the source Git links and the local
verified source seeds. CATLASS and other dependencies are cloned from those local
Git object stores; no CATLASS download or generated binaries are copied.

Build commands, compiler/CANN identity, SDK manifest/four libraries, source Git
parents, package/native hashes, runtime mapped libraries and NPU-not-initialized
proof are saved per host/candidate. Build commands use the original fixed guard's
OwnedSession pidfds solely for their own CPU subprocess cleanup. Failed/unknown
builds require reading receipts, not replay. CPU success is not correctness.

Follow-up device order (separate entry after these receipts are available):
1. Correctness2609,807,2dac serially; independent new process/root/cache/nonce each.
2. Only after all numeric checks and normal guarded cleanup pass, profile
   2609,807,2dac serially with10 warmups/100 iters/tail50 per rank.
3. Compare807 vs2609 and2dac vs2609.433 and historicaldcd results are context,
   not controls from the same experiment. Use identical route SHA from pins.json.

All use EP2x16/B32/M32/H3584/K8/E384/FP8/int32/normal/seed20261128,
TCPStore, Dispatch-only, FD65536, no preload, actual unique IPv6 GID1 mapping.
The new native Session requires DEEPEP_UBX_RDMA_GID_INDEX=1 after verifying inventory;
this is a real candidate requirement, unlike product433's unused variable.
Correctness uses --skip-perf-test. Performance uses no --trace-ops and no
--skip-perf-test. Collect1600 kernel_duration_us rank-tail samples; do not claim
cross-rank makespan or clock alignment. Each device invocation requires verified
32-card stable idle and unchanged identity-safe cleanup. Failed checks stop later
performance work. No device invocation is performed by build.py.

First device entry: test2609.py, correctness only (no performance).
It reads the actual results path from the CPU_BUILD_COMPLETE marker, checks path
containment under its archive, validates the exact b60180fa95c0 root, both2609 wheel
hashes and fresh native/SDK identities, then uses the existing fixed guard and
coordinator for a single new run. No previous guard-recovery task is a prerequisite.
Thirty guard CPU regressions, string-agent schema dry call and generated launch
shell checks precede the new32-card stable-idle admission. Both candidates807/2dac
and performance remain subsequent work; this entry cannot claim they ran.

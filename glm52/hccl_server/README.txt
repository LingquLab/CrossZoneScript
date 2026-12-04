HCCL AICPU AllToAll

Run on 141.62.19.18:
  bash /root/run_hccl_alltoall.sh

The same command on 141.62.19.63 forwards to 141.62.19.18 using existing SSH keys.
No Windows controller or stored password is needed after installation.

Defaults:
  2 hosts x 8 devices = 16 ranks
  input per rank = 536870912 bytes = 512 MiB
  input per peer = 33554432 bytes = 32 MiB
  int32, 50 collective calls, 20 warmup, aicpu_ts, -t 0
  UB Clos topology selected in a PRIVATE mount namespace per rank
  HCCL_BUFFSIZE=1024 MiB
  Host-global /etc/hccl_rootinfo.json is never changed
  timeout = 600 seconds; occupied devices are checked again after 600 seconds

Checks that do not launch HCCL:
  bash /root/run_hccl_alltoall.sh --dry-run
  bash /root/run_hccl_alltoall.sh --check

Optional settings:
  bash /root/run_hccl_alltoall.sh --iterations 50 --warmup 20 --timeout 600

Results on 141.62.19.18:
  /root/hccl_alltoall/results/<run-id>/performance.csv
  /root/hccl_alltoall/results/<run-id>/result.json
  /root/hccl_alltoall/results/<run-id>/rank-0.stdout

Each host retains its local rank stdout/stderr and plog files under the same run-id.
The console and CSV use HCCL's own aveg_time(us) and alg_bandwidth(GB/s).
aveg_time is already averaged by hccl_test; the wrapper only converts us to ms.
Each invocation performs one test; it does not retry a failed native execution.
Only this invocation's marked processes are cleaned up on interruption or timeout.

Timing: -t 0 does not guarantee exclusion of Host submission gaps.
Warmup calls are excluded by hccl_test from the measured call count.
The validated stock tool rejects aicpu_ts combined with -t 1.

Controlled tuning options (same AICPU API, different expansion mode):
  bash /root/run_hccl_alltoall.sh --accelerator aicpu
  bash /root/run_hccl_alltoall.sh --accelerator aicpu --buffer-mib 1024
  --buffer-mib 0 preserves the HCCL library default.

UB Clos topology test (private per-rank mount namespace; host /etc is unchanged):
  bash /root/run_hccl_alltoall.sh --topology ub-clos --accelerator aicpu_ts --buffer-mib 1024

Validated correction (2026-12-04):
  Default system topology exposed RoCE for cross-host communication, selecting
  DpuAllToAllSoleMesh: 32.31505 GB/s (200 MiB buffer), 36.13579 GB/s (1024 MiB).
  The existing /etc/hccl_rootinfo-01.json exposes UB Clos. Selected only inside
  each rank's private mount namespace, it selects AicpuAllToAllSoleMesh:
  243.47690 GB/s at 2205.02 us/call, 243.11958 GB/s at 2208.26 us/call.
  Both runs: 512 MiB/rank, 16 ranks, warmup 20, measured calls 50, check=success.
  These are HCCL's native alg_bandwidth and aveg_time values.
  Current libraries do NOT support accelerator 'aicpu' (mode 7); use 'aicpu_ts'.

Explicit corrected command:
  bash /root/run_hccl_alltoall.sh --topology ub-clos --buffer-mib 1024 --accelerator aicpu_ts

Reproduce the old network path for comparison:
  bash /root/run_hccl_alltoall.sh --topology system --buffer-mib 0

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

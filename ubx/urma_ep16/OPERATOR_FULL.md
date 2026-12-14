# BS512 full operator experiment

Source candidate: TileXR `8e2afd705c51566c0c31fa62d2b4a6f54c943da3`.
Operator implementation baseline: `8d800f8f9bae706a4e76b54e034d8dd55671e2c1`.
The worker selects a 2 MiB aligned subarena inside the MEM allocation, exchanges
owner-selected byte offsets, and registers that same subarena with URMA and RDMA.
The full Host API applies those offsets to each IPC mapping. Relative to the
baseline, the only allowed changes within kernel/include/host are
`host/operator_full.cpp` and `include/ubx/operator_full_launch.h`. The script
requires the exact declared set of changed files before worker launch; Kernel and
device headers must match. The original baseline directory must remain.

The Host-only LaunchConfig now carries a version/size prefix and arenaOffsets.
Rebuild the worker and Host library together. Device Args remain ABI 2 / 416 B.
The previous harness-only candidate was `13d76c1`; it failed during registration
before any Kernel launch. This alignment fix still requires hardware validation.

`operator_full_build_measure.py` accepts Bridge `--args-file` JSON:

```json
{
  "host": "root@90.90.93.184",
  "revision": "8e2afd705c51566c0c31fa62d2b4a6f54c943da3",
  "operator_revision": "8d800f8f9bae706a4e76b54e034d8dd55671e2c1",
  "expected_operator_changes": [
    "host/operator_full.cpp",
    "include/ubx/operator_full_launch.h"
  ],
  "qualification": "",
  "trial": "trial2",
  "cann_env": "/usr/local/Ascend/cann-9.3.0/set_env.sh",
  "rootinfo": "/root/ubx-ep16-urma-11ef6f3eb3a9/sgl-probe-topology/same_zone_across_4p-rootinfo.json",
  "fixture": "/root/ubx-ep16-urma-810350bb2a90/fixtures/ep16/bs512/expert_ids.bin",
  "directory": "D:\\ChenBohao\\09-Tackle\\01-BUX-disp-comb\\result-trace\\server184\\operator-full-bs512-8e2afd7-trial2"
}
```

The source/dependencies are fetched on green and uploaded over SSH/SCP. The server
does not fetch GitHub. The helper builds only `ubx_operator_full_test` and its
kernel/Host dependencies using `operator_test=true`, checks NPU process occupancy
with the retained `ascendc-npu-status` v1 checker snapshot and a generated
`env_list.json`, then rejects occupied NIC QPs/contexts before launch. No reboot,
device recovery, HCCL baseline rerun, fallback to head or automatic test retry occurs.

The executable receives `rank device kernel results fixture 512 61`. The Python
entry is `source/dispatch/dispatch-release/tests/hardware/run_operator_full.py`:

```bash
python3 "$root/source/dispatch/dispatch-release/tests/hardware/run_operator_full.py" \
  --worker "$root/dispatch-build/ubx_operator_full_test" \
  --kernel "$root/dispatch-build/ubx_operator_head.o" \
  --fixture "$fixture" --output "$root/operator-full-trial2" --timeout 1800
```

The experiment is fixed at16 ranks, four sender groups, 13% RDMA, two SGEs,
32 Jettys +32 QPs, 32 senders +24 receivers, 10 warmups +50 measured +1 detailed
trace round. The worker calls the production full Host API, maintains arena
markers across rounds, and validates final output plus all core/CQ states.

Output is under `/root/ubx-ep16-urma-8e2afd705c51/operator-full-trial2/groups4-bs512`.
Raw `rankN.jsonl.trace.jsonl` files are downloaded into the exclusive configured
local directory without checksum verification. `operator_full_trace_convert.py`
and `operator_full_trace_stages.json` generate `operator-full-bs512.trace.json`
and `rankN.trace.json` with named full internal phases; clocks are normalized
independently per rank. Tests and transfer never overwrite an existing trial or
local trace directory.

For another already-authorized target, use its own confirmed host, RootInfo,
fixture and local trace directory. The same source commit, worker/runner and
decoder apply. Each HAPI session must publish the needed scripts on its own
session branch; a script commit from another session is not directly executable
through that session's Git EXEC binding.

If execution fails, use `operator_full_run.py` with the same arguments plus
`saved_only=true` to read retained evidence, without repeating side effects.
`build_failure.py` reads saved compilation errors. Download/convert can be called
separately when trace files exist. A failed test exits nonzero even after evidence
collection succeeds. Do not treat collection as successful validation.

## Validate the identity load/store dependency

Candidate TileXR `1bd90e31a8725aa0386e2e13ae163ebb58b3b62c` adds a
`VEC_LOAD -> VEC_STORE` LocalMemBar before the receiver overwrites the RDMA token
with identity fields. The worker now prints actual/expected identity on failure.
The runner and the original 61-round schedule remain unchanged.

For this candidate set `operator_revision` to
`8e2afd705c51566c0c31fa62d2b4a6f54c943da3` and
`expected_operator_changes` to `["include/ubx/operator_full_receiver.h"]`.
The comparison requires exactly that device-header difference; it reports
`kernel_and_device_headers_match=false` while unchanged kernel source files
still report `kernel_sources_match=true`. The compiled kernel must be rebuilt.
Use a new trial and local trace directory. A passing run supports the fix within
that run's coverage; it does not prove a common cause for prior CQ or EID failures.

## Restore the RDMA slot origin

Candidate TileXR `48783d03849b7abce18aab8bc4683e7eeeb69ae0` restores RDMA
writes and payload reads to slot offset 0, and epoch sampling to offset 3776.
URMA retains offset 288 and its marker at 4064. The identity LocalMemBar and
actual/expected failure logging remain. The standalone head reference follows
the new RDMA destination; the full runner and 61-round schedule are unchanged.

Use `operator_revision=1bd90e31a8725aa0386e2e13ae163ebb58b3b62c` and declare
exactly these `expected_operator_changes`:

```json
["include/ubx/operator_head_wqe.h", "include/ubx/operator_full_receiver.h"]
```

The comparison must report unchanged kernel sources and changed device headers.
Rebuild the kernel, use `trial1` under the new commit root and an exclusive local
trace directory. This candidate still requires target compilation and final
output validation; the previous identity barrier candidate failed at round 8.

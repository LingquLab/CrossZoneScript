# BS512 full operator experiment

Source harness: TileXR `13d76c14490546e0e910709a0d4308047e61a4d1`.
Operator implementation baseline: `8d800f8f9bae706a4e76b54e034d8dd55671e2c1`.
Only the hardware verifier, runner, CMake target and documentation differ; kernel,
include and host trees match. The run script compares those trees on the target
before any worker launch. The original compiled baseline directory must remain.

`operator_full_build_measure.py` accepts Bridge `--args-file` JSON:

```json
{
  "host": "root@90.90.93.184",
  "revision": "13d76c14490546e0e910709a0d4308047e61a4d1",
  "operator_revision": "8d800f8f9bae706a4e76b54e034d8dd55671e2c1",
  "qualification": "",
  "trial": "trial1",
  "cann_env": "/usr/local/Ascend/cann-9.3.0/set_env.sh",
  "rootinfo": "/root/ubx-ep16-urma-11ef6f3eb3a9/sgl-probe-topology/same_zone_across_4p-rootinfo.json",
  "fixture": "/root/ubx-ep16-urma-810350bb2a90/fixtures/ep16/bs512/expert_ids.bin",
  "directory": "D:\\ChenBohao\\09-Tackle\\01-BUX-disp-comb\\result-trace\\server184\\operator-full-bs512-13d76c1-trial1"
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
  --fixture "$fixture" --output "$root/operator-full-trial1" --timeout 1800
```

The experiment is fixed at16 ranks, four sender groups, 13% RDMA, two SGEs,
32 Jettys +32 QPs, 32 senders +24 receivers, 10 warmups +50 measured +1 detailed
trace round. The worker calls the production full Host API, maintains arena
markers across rounds, and validates final output plus all core/CQ states.

Output is under `/root/ubx-ep16-urma-13d76c144905/operator-full-trial1/groups4-bs512`.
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

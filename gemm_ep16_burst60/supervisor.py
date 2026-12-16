"""在已通过空闲准入的两台主机上运行固定的 EP16 完整通信基准。"""
import json
import os
from pathlib import Path
import shlex
import subprocess
import time

config = json.loads(os.environ["EP_SELECTED_CONFIG"])
index = int(os.environ["EP_NODE_RANK"])
node = config["nodes"][index]
mode = config["mode"]
assert mode == "ep16" and len(config["nodes"]) == 2
assert len({n["pod"] for n in config["nodes"]}) == 1
root = Path(node["root"]) / mode
assert json.loads((root / "runtime_preflight.json").read_text())["exit"] == 0
assert json.loads((root.parent / "prepare.json").read_text())["revision"] == config["revision"]
run_id = config["run_id"]
output = root / config["output_name"]
state_path = root / (config["output_name"] + "-state.json")
assert not state_path.exists() and not output.exists(), "Never replay or overwrite a run"
environment = dict(os.environ, PYTHONPATH=str(root / "src") + ":" + str(root / "site"),
                   TMPDIR=str(root / "tmp"), DG_JIT_CACHE_DIR=str(root / ("jit-" + config["output_name"])),
                   PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1", OMP_NUM_THREADS="1",
                   HCCL_NPU_SOCKET_PORT_RANGE="auto", TILEXR_TEST_RUN_ID=run_id,
                   MEGAMOE_TEST_RUN_ID=run_id, MEGAMOE_TEST_ROOT=str(root))
environment.update(node.get("compiler_environment", {}))
argv = [node["python"], "-m", "torch.distributed.run", "--nnodes=" + str(len(config["nodes"])),
        "--nproc-per-node=8", "--node-rank=" + str(index),
        "--master-addr=" + config["master"], "--master-port=" + str(config["master_port"])]
if mode == "ep16":
    argv += ["tests/ep16_send/run.py", "--output", str(output), "--clock-backend", "tilexr",
             "--clock-endpoint", config["master"] + ":" + str(config["clock_port"]), "--clock-domain", str(config["clock_domain"]),
             "--clock-transport", "memory", "--warmups", "10", "--samples", "30", "--profile-samples", "1"]
else:
    argv += ["runner.py", "--output", str(output), "--artifacts", str(root)]
command = "source " + shlex.quote(node["sdk_env"]) + "\n"
for name, value in node.get("compiler_environment", {}).items():
    assert name == "CPLUS_INCLUDE_PATH"
    command += "export " + name + "=" + shlex.quote(value) + "\n"
command += '''
set -e
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
stdlib=$("$toolchain-g++" -print-file-name=libstdc++.so.6)
export LD_LIBRARY_PATH="$(dirname "$stdlib"):$LD_LIBRARY_PATH"
exec ''' + shlex.join(argv)
state = dict(run_id=run_id, revision=config["revision"], mode=mode, world=len(config["nodes"]) * 8, node=index,
             host=node["host"], started=time.time(), status="STARTING", output=str(output))
state_path.write_text(json.dumps(state))
try:
    with (root / "logs" / (config["output_name"] + ".log")).open("x") as log:
        process = subprocess.Popen(["bash", "-c", command], cwd=root / "src", env=environment,
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                   start_new_session=True)
        state.update(status="RUNNING", pid=process.pid)
        state_path.write_text(json.dumps(state))
        try:
            code = process.wait(timeout=530)
        except subprocess.TimeoutExpired:
            process.terminate()
            code = 124
        state.update(status="EXITED", exit=code)
except Exception as exc:
    state.update(status="LAUNCH_FAILED", exit=125, error=type(exc).__name__)
state["ended"] = time.time()
state_path.write_text(json.dumps(state))

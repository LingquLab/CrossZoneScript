import json
import os
from pathlib import Path
import shlex
import subprocess
import time

index = int(os.environ["EP16_NODE"])
root = Path("/dev/shm/ep16-send-4abdd6b8-v1-node" + str(index))
run_id = "ep16-4abdd6b8-measure-v1"
revision = "45eeffdc144a182250ca12b277b474cebe62fed2"
assert (root / "revision.txt").read_text().strip() == revision
assert json.loads((root / "runtime_preflight.json").read_text())["exit"] == 0
output = root / "measure-v1"
state_path = root / "measure-v1-state.json"
assert not state_path.exists() and not output.exists(), "no replay of previous smoke"
env = dict(os.environ, PYTHONPATH=str(root / "src") + ":" + str(root / "site"),
           TMPDIR=str(root / "tmp"), PYTHONDONTWRITEBYTECODE="1",
           PYTHONUNBUFFERED="1", OMP_NUM_THREADS="1",
           HCCL_NPU_SOCKET_PORT_RANGE="auto",
           DG_JIT_CACHE_DIR=str(root / "jit-measure-v1"),
           TILEXR_TEST_RUN_ID=run_id, MEGAMOE_TEST_RUN_ID=run_id,
           MEGAMOE_TEST_ROOT=str(root))
argv = ["/usr/local/python3.12.13/bin/python3", "-m", "torch.distributed.run",
        "--nnodes=2", "--nproc-per-node=8", "--node-rank=" + str(index),
        "--master-addr=7.248.102.57", "--master-port=49548",
        "tests/ep16_send/run.py", "--output", str(output),
        "--clock-backend", "tilexr", "--clock-endpoint", "7.248.102.57:49716",
        "--clock-domain", "100", "--clock-transport", "memory",
        "--warmups", "10", "--samples", "30", "--profile-samples", "1"]
command = """set -e
source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
stdlib=$("$toolchain-g++" -print-file-name=libstdc++.so.6)
export LD_LIBRARY_PATH="$(dirname "$stdlib"):$LD_LIBRARY_PATH"
exec """ + shlex.join(argv)
state = dict(run_id=run_id, revision=revision, node=index, started=time.time(),
             status="STARTING", output=str(output))
state_path.write_text(json.dumps(state))
try:
    with (root / "logs/measure-v1.log").open("x") as log:
        process = subprocess.Popen(["bash", "-c", command], cwd=root / "src", env=env,
                                   stdin=subprocess.DEVNULL, stdout=log,
                                   stderr=subprocess.STDOUT, start_new_session=True)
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

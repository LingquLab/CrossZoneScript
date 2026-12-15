import base64
import concurrent.futures
import json
from pathlib import Path
import shlex
import subprocess
import time

helper64 = "__HELPER64__"
root = Path("/dev/shm/ep16-controller-4abdd6b8-measure-v1")
root.mkdir(exist_ok=False)


def call(index, action):
    wrapper = "import base64;exec(base64.b64decode(" + repr(helper64) + "))"
    command = "python3 -c " + shlex.quote(wrapper) + " " + str(index) + " " + action
    r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
                        "root@7.248.102." + str(57 + index), command],
                       capture_output=True, text=True, timeout=35)
    if r.returncode:
        raise RuntimeError("node " + str(index) + " " + action + " failed: " +
                           r.stderr[-250:])
    return json.loads(r.stdout)


def pair(action):
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(lambda i: call(i, action), [0, 1]))


result = dict(run_id="ep16-4abdd6b8-measure-v1", revision="45eeffdc144a182250ca12b277b474cebe62fed2",
              idle_required_seconds=5, phase="WAITING_IDLE", npu_started=False)
started = False
try:
    # Release the previous attempt before seeking another idle window.
    time.sleep(60)
    ports = pair("ports")
    assert all(value == "free" for row in ports for value in row.values()), "selected port is busy"
    deadline = time.monotonic() + 900
    idle_since = None
    while time.monotonic() < deadline:
        state = pair("snapshot")
        result["latest_devices"] = state
        if all(row["idle"] for row in state):
            if idle_since is None:
                idle_since = time.monotonic()
            if time.monotonic() - idle_since >= 5:
                if all(row["idle"] for row in pair("snapshot")):
                    break
                idle_since = None
        else:
            idle_since = None
        (root / "status.json").write_text(json.dumps(result))
        time.sleep(1 if idle_since is not None else 5)
    else:
        result["phase"] = "WAITING_IDLE_WINDOW_ENDED"
        (root / "result.json").write_text(json.dumps(result))
        print(json.dumps(result))
        raise SystemExit(0)

    result["phase"] = "RUNNING"
    started = True
    result["launch"] = pair("start")
    result["npu_started"] = True
    launch_time = time.monotonic()
    (root / "status.json").write_text(json.dumps(result))
    while time.monotonic() - launch_time < 570:
        states = pair("status")
        result["states"] = states
        if all(s.get("status") in ("EXITED", "LAUNCH_FAILED") for s in states):
            result["phase"] = "FINISHED"
            break
        if any(s.get("status") in ("EXITED", "LAUNCH_FAILED") and s.get("exit") != 0
               for s in states):
            result["phase"] = "WORKER_FAILED"
            break
        if any(s.get("status") == "STATE_READ_FAILED" or
               (s.get("status") == "NOT_STARTED" and not s.get("supervisor_alive", False))
               for s in states):
            result["phase"] = "SUPERVISOR_FAILED"
            break
        devices = pair("snapshot")
        if not all(row["known"] for row in devices) or any(row["foreign"] for row in devices):
            result["interference_observed"] = True
            result["latest_interference"] = devices
        (root / "status.json").write_text(json.dumps(result))
        time.sleep(2)
    else:
        result["phase"] = "NPU_WINDOW_TIMEOUT"
except Exception as exc:
    result.update(phase="CONTROL_FAILED", error_type=type(exc).__name__, error=str(exc)[:500])
finally:
    if started:
        result["cleanup"] = pair("cleanup")
        result["states"] = pair("status")
        valid = (result.get("phase") == "FINISHED" and
                 all(s.get("exit") == 0 and len(s.get("summaries", [])) == 8
                     for s in result["states"]) and
                 all(r["owned_remaining"] == 0 for r in result["cleanup"]))
        result["status"] = "PASS" if valid else "NOT_PASS"
        result["performance_contended"] = bool(result.get("interference_observed"))
        if valid:
            result["rank0_summary"] = result["states"][0]["summaries"][0]
        # Keep per-rank records and full states on the controller host.
        (root / "result.json").write_text(json.dumps(result, indent=2))

if "states" in result:
    result["states"] = [{k: v for k, v in row.items() if k != "summaries"}
                        for row in result["states"]]
(root / "export.json").write_text(json.dumps(result))
print(json.dumps(result))

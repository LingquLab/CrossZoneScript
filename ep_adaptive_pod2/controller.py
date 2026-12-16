"""Select one prepared 16P/32P batch after five seconds of observed idle."""
import base64
import concurrent.futures
import json
from pathlib import Path
import shlex
import subprocess
import time

stage = Path("/dev/shm/ep-adaptive-pod2-4abdd6b8-v1")
prepared = json.loads((stage / "prepared.json").read_text())
keys = ["host", "port", "container", "root", "python", "sdk_env", "ready16", "ready32", "compiler_environment"]
available = [{k: row[k] for k in keys if k in row} for row in prepared["nodes"]]
assert len(available) == 4
assert sum(bool(n["ready16"]) for n in available) >= 2 or all(n["ready32"] for n in available), "No successfully prepared group"
helper_template = base64.b64decode("__HELPER64__").decode()
supervisor64 = "__SUPERVISOR64__"
attempt = __ATTEMPT__
allow16 = __ALLOW16__
result_root = Path("/dev/shm/ep-adaptive-pod2-4abdd6b8-run-v" + str(attempt))
result_root.mkdir(exist_ok=False)
result = dict(phase="WAITING_RESOURCE", npu_started=False, idle_required_seconds=5,
              policy="32P when four complete hosts idle; otherwise original EP16 when two idle")


def helper(config):
    encoded = base64.b64encode(json.dumps(config).encode()).decode()
    return base64.b64encode(helper_template.replace("__CONFIG64__", encoded).replace(
        "__SUPERVISOR64__", supervisor64).encode()).decode()


def call(config, index, action):
    code = "import base64;exec(base64.b64decode(" + repr(helper(config)) + "))"
    node = config["nodes"][index]
    command = "python3 -c " + shlex.quote(code) + " " + str(index) + " " + action
    returned = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-p", str(node["port"]),
                               "root@" + node["host"], command], capture_output=True, text=True, timeout=35)
    if returned.returncode:
        raise RuntimeError(node["host"] + " " + action + " failed (exit " + str(returned.returncode) + ")")
    return json.loads(returned.stdout)


def group(config, action):
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(config["nodes"])) as pool:
        return list(pool.map(lambda i: call(config, i, action), range(len(config["nodes"]))))


def choose_mode(nodes, snapshots, idle_since, now, allow16):
    for i, state in enumerate(snapshots):
        complete_idle = (state["idle"] and state["known"] and len(state["devices"]) == 8 and
                         {d["device"] for d in state["devices"]} == set(range(8)) and
                         all(d["state"] == "idle" for d in state["devices"]))
        idle_since[i] = (idle_since[i] if idle_since[i] is not None else now) if complete_idle else None
    eligible = [i for i, since in enumerate(idle_since) if since is not None and now - since >= 5]
    ready32 = [i for i in eligible if nodes[i]["ready32"]]
    ready16 = [i for i in eligible if nodes[i]["ready16"]]
    if len(ready32) >= 4:
        return "ep32", ready32[:4]
    if allow16 and len(ready16) >= 2:
        return "ep16", ready16[:2]
    return None, []


monitor = dict(mode="ep16", nodes=available, run_id="ep-adaptive-4abdd6b8-pod2-monitor-v1",
               output_name="monitor-v1", master_port=49576)
idle_since = [None] * 4
deadline = time.monotonic() + 900
selected = None
started = False
try:
    while time.monotonic() < deadline:
        snapshots = group(monitor, "snapshot")
        now = time.monotonic()
        mode, indices = choose_mode(available, snapshots, idle_since, now, allow16)
        result["occupancy"] = [dict(host=node["host"], idle=s["idle"], known=s["known"],
                                    busy_devices=[d["device"] for d in s["devices"] if d["state"] == "busy"])
                               for node, s in zip(available, snapshots)]
        if mode:
            selected = dict(mode=mode, nodes=[available[i] for i in indices],
                            run_id="ep-adaptive-4abdd6b8-pod2-" + mode + "-v" + str(attempt), output_name="run-v" + str(attempt),
                            master=available[indices[0]]["host"], master_port=49576)
            if all(s["idle"] for s in group(selected, "snapshot")):
                break
            selected = None
            idle_since = [None] * 4
        (result_root / "status.json").write_text(json.dumps(result))
        time.sleep(1 if any(t is not None for t in idle_since) else 5)
    if selected is None:
        result["phase"] = "WAITING_IDLE_WINDOW_ENDED"
    else:
        result.update(mode=selected["mode"], world=len(selected["nodes"]) * 8,
                      hosts=[n["host"] for n in selected["nodes"]], phase="STARTING")
        (result_root / "selected.json").write_text(json.dumps(selected, indent=2))
        ports = group(selected, "ports")
        assert all(value == "free" for row in ports for value in row.values()), "Selected control port is busy"
        # Fresh snapshot immediately before launching the selected batch.
        assert all(s["idle"] for s in group(selected, "snapshot")), "Idle gate changed before launch"
        started = True
        result["launch"] = group(selected, "start")
        result.update(npu_started=True, phase="RUNNING")
        launched = time.monotonic()
        while time.monotonic() - launched < 570:
            states = group(selected, "status")
            result["states"] = states
            if all(s.get("status") in ["EXITED", "LAUNCH_FAILED"] for s in states):
                result["phase"] = "FINISHED"
                break
            if any(s.get("status") in ["EXITED", "LAUNCH_FAILED"] and s.get("exit") != 0 for s in states):
                result["phase"] = "WORKER_FAILED"
                break
            if any(s.get("status") == "STATE_READ_FAILED" or
                   (s.get("status") == "NOT_STARTED" and not s.get("supervisor_alive", False)) for s in states):
                result["phase"] = "SUPERVISOR_FAILED"
                break
            snapshots = group(selected, "snapshot")
            if any(not s["known"] or s["foreign"] for s in snapshots):
                result["interference_observed"] = True
            (result_root / "status.json").write_text(json.dumps(result))
            time.sleep(2)
        else:
            result["phase"] = "NPU_WINDOW_TIMEOUT"
except Exception as exc:
    result.update(phase="CONTROL_FAILED", error_type=type(exc).__name__, error=str(exc)[:300])
finally:
    if started:
        result["cleanup"] = group(selected, "cleanup")
        states = group(selected, "status")
        result["states"] = states
        expected_cases = 3 if selected["mode"] == "ep16" else 6
        valid = (result.get("phase") == "FINISHED" and
                 all(s.get("exit") == 0 and len(s.get("summaries", [])) == 8 and
                     all(len(r) == expected_cases and all(c["status"] == "PASS" for c in r)
                         for r in s.get("summaries", [])) for s in states) and
                 all(c["owned_remaining"] == 0 for c in result["cleanup"]))
        result["status"] = "PASS" if valid else "NOT_PASS"
        if valid:
            result["rank0_summary"] = states[0]["summaries"][0]
        result["performance_contended"] = bool(result.get("interference_observed"))
    (result_root / "result.json").write_text(json.dumps(result, indent=2))
    (result_root / "status.json").write_text(json.dumps(result))

compact = {k: v for k, v in result.items() if k not in ["launch", "states"]}
compact["states"] = [{k: row[k] for k in ["host", "status", "exit", "output", "errors"] if k in row}
                     for row in result.get("states", [])]
print(json.dumps(compact))

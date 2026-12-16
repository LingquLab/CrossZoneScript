"""在同一个 pod 内选择两台持续空闲的机器，运行一次完整 EP16 基准。"""
import base64
import concurrent.futures
import json
from pathlib import Path
import shlex
import subprocess
import time

stage = Path("/dev/shm/gemm-ep16-jettycache-prepare-4abdd6b8-v1")
prepared = json.loads((stage / "prepared.json").read_text())
keys = ["host", "port", "container", "root", "python", "sdk_env", "ready16", "ready32", "compiler_environment", "pod", "revision"]
available = [{k: row[k] for k in keys if k in row} for row in prepared["nodes"]]
available = [n for n in available if n["ready16"]]
available = [n for n in available if n['pod'] in __ALLOWED_PODS__]
available.sort(key=lambda n: n['host'] not in ['7.248.102.55','7.248.102.56'])
assert len(available) >= 2
assert any(sum(n["pod"] == pod for n in available) >= 2 for pod in ["pod1", "pod2"])
helper_template = base64.b64decode("__HELPER64__").decode()
supervisor64 = "__SUPERVISOR64__"
attempt = __ATTEMPT__
allow16 = __ALLOW16__
result_root = Path("/dev/shm/gemm-ep16-jettycache-4abdd6b8-run-v" + str(attempt))
result_root.mkdir(exist_ok=False)
result = dict(phase="WAITING_RESOURCE", npu_started=False, idle_required_seconds=5,
              policy="Exactly two hosts in one pod, 16 ranks, MEM/URMA/Hybrid", revision=prepared["revision"])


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
        raise RuntimeError(node["host"] + " " + action + " failed (exit " + str(returned.returncode) + "): " + returned.stderr[-250:])
    return json.loads(returned.stdout)


def group(config, action):
    def one(index):
        try:
            return call(config,index,action)
        except (RuntimeError,subprocess.TimeoutExpired) as exc:
            if action != 'snapshot':raise
            return dict(idle=False,known=False,foreign=[],
                        devices=[dict(device=d,state='unknown') for d in range(8)],
                        snapshot_error=str(exc)[:300])
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(config["nodes"])) as pool:
        return list(pool.map(one, range(len(config["nodes"]))))


def choose_mode(nodes, snapshots, idle_since, now, allow16):
    for i, state in enumerate(snapshots):
        complete_idle = (state["idle"] and state["known"] and len(state["devices"]) == 8 and
                         {d["device"] for d in state["devices"]} == set(range(8)) and
                         all(d["state"] == "idle" for d in state["devices"]))
        idle_since[i] = (idle_since[i] if idle_since[i] is not None else now) if complete_idle else None
    eligible = [i for i, since in enumerate(idle_since) if since is not None and now - since >= 5]
    for pod in ['pod1','pod2']:
        ready = [i for i in eligible if nodes[i]['pod'] == pod and nodes[i]['ready16']]
        if len(ready) >= 2:return 'ep16', ready[:2]
    return None, []


monitor = dict(mode="ep16", nodes=available, run_id="gemm-ep16-jettycache-4abdd6b8-monitor-v1",
               output_name="monitor-v1", master_port=56800, clock_port=56900, clock_domain=100, revision=prepared["revision"])
idle_since = [None] * len(available)
deadline = time.monotonic() + 900
selected = None
started = False
try:
    while time.monotonic() < deadline:
        snapshots = group(monitor, "snapshot")
        now = time.monotonic()
        mode, indices = choose_mode(available, snapshots, idle_since, now, allow16)
        result["occupancy"] = [dict(host=node["host"], idle=s["idle"], known=s["known"],
                                    busy_devices=[d["device"] for d in s["devices"] if d["state"] == "busy"],
                                    snapshot_error=s.get('snapshot_error'))
                               for node, s in zip(available, snapshots)]
        if mode:
            selected = dict(mode=mode, nodes=[available[i] for i in indices],
                            run_id="gemm-ep16-jettycache-4abdd6b8-" + mode + "-v" + str(attempt), output_name="run-v" + str(attempt),
                            master=available[indices[0]]["host"], master_port=56800, clock_port=56900, clock_domain=100, revision=prepared["revision"])
            if all(s["idle"] for s in group(selected, "snapshot")):
                break
            selected = None
            idle_since = [None] * len(available)
        (result_root / "status.json").write_text(json.dumps(result))
        time.sleep(1 if any(t is not None for t in idle_since) else 5)
    if selected is None:
        result["phase"] = "WAITING_IDLE_WINDOW_ENDED"
    else:
        result.update(mode=selected["mode"], world=len(selected["nodes"]) * 8,
                      hosts=[n["host"] for n in selected["nodes"]], phase="STARTING")
        (result_root / "selected.json").write_text(json.dumps(selected, indent=2))
        assert len({n["pod"] for n in selected["nodes"]}) == 1
        assert all(r.get("ready") for r in group(selected,"ready"))
        ports = group(selected, "ports")
        assert all(value == "free" for row in ports for value in row.values()), "Selected control port is busy"
        # Fresh snapshot immediately before launching the selected batch.
        assert all(s["idle"] for s in group(selected, "snapshot")), "Idle gate changed before launch"
        started = True
        result.update(npu_started=True, phase="STARTING", pod=selected["nodes"][0]["pod"])
        (result_root / "status.json").write_text(json.dumps(result))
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
        result["verification"] = group(selected,"harvest")
        expected_cases = 3 if selected["mode"] == "ep16" else 6
        valid = (result.get("phase") == "FINISHED" and
                 all(s.get("exit") == 0 and len(s.get("summaries", [])) == 8 and
                     all(len(r) == expected_cases and all(c["status"] == "PASS" for c in r)
                         for r in s.get("summaries", [])) for s in states) and
                 all(c["owned_remaining"] == 0 for c in result["cleanup"]))
        verification = result['verification']
        valid = valid and len(verification)==2 and all(v.get('verified') for v in verification)
        ranks=[r for v in verification for r in v.get('verified_ranks',[])]
        valid = valid and len(ranks)==16 and set(ranks)==set(range(16))
        digests={k:d for v in verification for k,d in v.get('metric_digests',{}).items()}
        valid = valid and all(len({digests.get(str(rank)+':'+mode) for rank in range(16)})==1 for mode in ['mem','urma','hybrid'])
        result['ranks_verified']=len(ranks)
        result["status"] = "PASS" if valid else "NOT_PASS"
        if valid:
            result["rank0_summary"] = states[0]["summaries"][0]
        result["performance_contended"] = bool(result.get("interference_observed"))
    (result_root / "result.json").write_text(json.dumps(result, indent=2))
    (result_root / "status.json").write_text(json.dumps(result))

compact = {k: v for k, v in result.items() if k not in ["launch", "states", "verification"]}
compact["states"] = [{k: row[k] for k in ["host", "status", "exit", "output", "errors"] if k in row}
                     for row in result.get("states", [])]
print(json.dumps(compact))

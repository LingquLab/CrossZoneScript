import base64
import concurrent.futures
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import time

index, action = int(sys.argv[1]), sys.argv[2]
run_id = "ep16-4abdd6b8-measure-v1"
root = "/dev/shm/ep16-send-4abdd6b8-v1-node" + str(index)
control = Path("/dev/shm/ep16-control-4abdd6b8-measure-v1-node" + str(index))
supervisor64 = "__SUPERVISOR64__"


def owner(pid):
    try:
        raw = Path("/proc", str(pid), "environ").read_bytes()
        values = dict(part.split(b"=", 1) for part in raw.split(b"\0") if b"=" in part)
        return (values.get(b"TILEXR_TEST_RUN_ID") == run_id.encode() and
                values.get(b"MEGAMOE_TEST_ROOT") == root.encode())
    except (OSError, ValueError):
        return False


def start_tick(pid):
    try:
        return Path("/proc", str(pid), "stat").read_text().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def owned():
    return {int(p.name): start_tick(int(p.name)) for p in Path("/proc").iterdir()
            if p.name.isdigit() and owner(int(p.name))}


def snapshot():
    def one(device):
        r = subprocess.run(["/usr/local/sbin/npu-smi", "info", "-t", "proc-mem",
                            "-i", str(device)], capture_output=True, text=True, timeout=8)
        pids = sorted(set(map(int, re.findall(r"Process id\s*:\s*(\d+)", r.stdout))))
        valid = r.returncode == 0 and re.search(r"NPU ID\s*:\s*" + str(device) +
                                                r"(?:\s|$)", r.stdout)
        return dict(device=device, state=("busy" if pids else "idle") if valid else "unknown",
                    pids=pids, foreign=[pid for pid in pids if not owner(pid)])
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        devices = list(pool.map(one, range(8)))
    return dict(devices=devices, idle=all(d["state"] == "idle" for d in devices),
                known=all(d["state"] != "unknown" for d in devices),
                foreign=sorted({pid for d in devices for pid in d["foreign"]}))


def container_read():
    code = ("from pathlib import Path;import json;root=Path(" + repr(root) + ");"
            "p=root/'measure-v1-state.json';"
            "state=json.loads(p.read_text()) if p.exists() else {'status':'NOT_STARTED'};"
            "state['summaries']=[json.loads(q.read_text()) for q in "
            "(root/'measure-v1').glob('rank*/summary.json')];"
            "log=root/'logs/measure-v1.log';"
            "state['errors']=[l[:400] for l in log.read_text(errors='replace').splitlines() "
            "if any(w in l for w in ['Error','error:','failed','Traceback'])][-10:] "
            "if log.exists() else [];print(json.dumps(state))")
    r = subprocess.run(["docker", "exec", "deepep_test",
                        "/usr/local/python3.12.13/bin/python3", "-c", code],
                       capture_output=True, text=True, timeout=15)
    if r.returncode:
        return dict(status="STATE_READ_FAILED", exit=r.returncode)
    return json.loads(r.stdout)


if action == "snapshot":
    result = snapshot()
elif action == "ports":
    result = {}
    for port in ([49548, 49816] if index == 0 else []):
        sock = socket.socket()
        try:
            sock.bind(("0.0.0.0", port))
            result[str(port)] = "free"
        except OSError:
            result[str(port)] = "busy"
        finally:
            sock.close()
elif action == "start":
    control.mkdir(exist_ok=True)
    receipt = control / "launch.json"
    with receipt.open("x") as f:
        f.write(json.dumps(dict(run_id=run_id, status="RESERVED")))
    wrapper = "import base64;exec(base64.b64decode(" + repr(supervisor64) + "))"
    command = ["docker", "exec", "-e", "EP16_NODE=" + str(index),
               "-e", "TILEXR_TEST_RUN_ID=" + run_id,
               "-e", "MEGAMOE_TEST_ROOT=" + root, "deepep_test",
               "/usr/local/python3.12.13/bin/python3", "-c", wrapper]
    with (control / "supervisor.log").open("x") as log:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log,
                                   stderr=subprocess.STDOUT, start_new_session=True)
    result = dict(run_id=run_id, pid=process.pid, start_tick=start_tick(process.pid),
                  status="STARTED")
    receipt.write_text(json.dumps(result))
elif action == "status":
    result = container_read()
    receipt = control / "launch.json"
    if receipt.exists():
        launch = json.loads(receipt.read_text())
        result["supervisor_alive"] = (start_tick(launch["pid"]) == launch["start_tick"])
elif action == "cleanup":
    captured = owned()
    for pid, tick in captured.items():
        if owner(pid) and start_tick(pid) == tick:
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    if captured:
        time.sleep(3)
    for pid, tick in captured.items():
        if owner(pid) and start_tick(pid) == tick:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    remaining = owned()
    result = dict(captured=len(captured), owned_remaining=len(remaining),
                  remaining_pids=sorted(remaining))
else:
    raise ValueError("unknown action")
print(json.dumps(result))

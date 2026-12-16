"""检查指定主机的空闲和产物状态，只启动或清理带本次归属标签的进程。"""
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

config = json.loads(base64.b64decode("__CONFIG64__"))
index, action = int(sys.argv[1]), sys.argv[2]
node = config["nodes"][index]
mode = config["mode"]
root = str(Path(node["root"]) / mode)
run_id = config["run_id"]
control = Path("/dev/shm") / (run_id + "-control")


def tick(pid):
    try:
        return Path("/proc", str(pid), "stat").read_text().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def owner(pid):
    try:
        env = dict(part.split(b"=", 1) for part in Path("/proc", str(pid), "environ").read_bytes().split(b"\0") if b"=" in part)
        return env.get(b"TILEXR_TEST_RUN_ID") == run_id.encode() and env.get(b"MEGAMOE_TEST_ROOT") == root.encode()
    except (OSError, ValueError):
        return False


def owned():
    return {int(p.name): tick(int(p.name)) for p in Path("/proc").iterdir() if p.name.isdigit() and owner(int(p.name))}


if action == "snapshot":
    def one(device):
        try:
            result = subprocess.run(["/usr/local/sbin/npu-smi", "info", "-t", "proc-mem", "-i", str(device)],
                                    capture_output=True, text=True, timeout=8)
        except (OSError,subprocess.TimeoutExpired):
            return dict(device=device,state='unknown',foreign=[])
        pids = sorted(set(map(int, re.findall(r"Process id\s*:\s*(\d+)", result.stdout))))
        known = result.returncode == 0 and bool(re.search(r"NPU ID\s*:\s*" + str(device) + r"(?:\s|$)", result.stdout))
        return dict(device=device, state=("busy" if pids else "idle") if known else "unknown",
                    foreign=[pid for pid in pids if not owner(pid)])
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        devices = list(pool.map(one, range(8)))
    result = dict(devices=devices, idle=all(d["state"] == "idle" for d in devices),
                  known=all(d["state"] != "unknown" for d in devices), foreign=sorted({pid for d in devices for pid in d["foreign"]}))
elif action == "ports":
    result = {}
    for port in ([config["master_port"], config["clock_port"], config["clock_port"] + config["clock_domain"]] if index == 0 else []):
        sock = socket.socket()
        try:
            sock.bind(("0.0.0.0", port))
            result[str(port)] = "free"
        except OSError:
            result[str(port)] = "busy"
        finally:
            sock.close()
elif action == "ready":
    read = """import hashlib,json
from pathlib import Path
root=Path(ROOT)
record=json.loads((root/'prepare.json').read_text())
assert record['revision']==REVISION and record['ready16']
for name,digest in record['binary_sha256'].items():assert hashlib.sha256((root/name).read_bytes()).hexdigest()==digest
for name,digest in record['source_sha256'].items():assert hashlib.sha256((root/'ep16/src'/name).read_bytes()).hexdigest()==digest
payload=json.loads((root/'source_payload.json').read_text())
for name,digest in payload['native_source_sha256'].items():assert hashlib.sha256((root/'ep16/src'/name).read_bytes()).hexdigest()==digest
assert not (root/'ep16'/OUTPUT).exists()
print(json.dumps(dict(ready=True)))
""".replace("ROOT",repr(node['root'])).replace("REVISION",repr(config['revision'])).replace("OUTPUT",repr(config['output_name']))
    returned=subprocess.run(['docker','exec',node['container'],node['python'],'-c',read],capture_output=True,text=True,timeout=25)
    assert returned.returncode==0,'Prepared artifact verification failed'
    result=json.loads(returned.stdout)
elif action == "harvest":
    code="import base64;exec(base64.b64decode("+repr("__VALIDATE64__")+"))"
    returned=subprocess.run(['docker','exec',node['container'],node['python'],'-c',code,root,config['output_name'],str(index)],capture_output=True,text=True,timeout=30)
    result=json.loads(returned.stdout) if returned.returncode==0 else dict(verified=False,validation_error='Result validation failed')
elif action == "start":
    control.mkdir(exist_ok=False)
    code = "import base64;exec(base64.b64decode(" + repr("__SUPERVISOR64__") + "))"
    command = ["docker", "exec", "-e", "EP_SELECTED_CONFIG=" + json.dumps(config),
               "-e", "EP_NODE_RANK=" + str(index), "-e", "TILEXR_TEST_RUN_ID=" + run_id,
               "-e", "MEGAMOE_TEST_ROOT=" + root, node["container"], node["python"], "-c", code]
    with (control / "supervisor.log").open("x") as log:
        process = subprocess.Popen(command, env=dict(os.environ, TILEXR_TEST_RUN_ID=run_id, MEGAMOE_TEST_ROOT=root), stdin=subprocess.DEVNULL, stdout=log,
                                   stderr=subprocess.STDOUT, start_new_session=True)
    result = dict(pid=process.pid, start_tick=tick(process.pid), run_id=run_id, status="STARTED")
    (control / "launch.json").write_text(json.dumps(result))
elif action == "status":
    read = """from pathlib import Path
import json
root=Path(ROOT)
name=OUTPUT
p=root/(name+'-state.json')
row=json.loads(p.read_text()) if p.exists() else dict(status='NOT_STARTED')
row['summaries']=[json.loads(q.read_text()) for q in sorted((root/name).glob('rank*/summary.json'))]
log=root/'logs'/(name+'.log')
row['errors']=[line[:300] for line in log.read_text(errors='replace').splitlines() if any(x in line for x in ['Error','error:','failed','SIGTERM'])][-5:] if log.exists() else []
print(json.dumps(row))
""".replace("ROOT", repr(root)).replace("OUTPUT", repr(config["output_name"]))
    returned = subprocess.run(["docker", "exec", node["container"], node["python"], "-c", read],
                              capture_output=True, text=True, timeout=15)
    result = json.loads(returned.stdout) if returned.returncode == 0 else dict(status="STATE_READ_FAILED")
    if (control / "launch.json").exists():
        launch = json.loads((control / "launch.json").read_text())
        current_tick = tick(launch["pid"])
        result["supervisor_alive"] = current_tick is not None and current_tick == launch["start_tick"]
elif action == "cleanup":
    captured = owned()
    for pid, start in captured.items():
        if owner(pid) and tick(pid) == start:
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    if captured:
        time.sleep(3)
    for pid, start in captured.items():
        if owner(pid) and tick(pid) == start:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    remaining = owned()
    result = dict(captured=len(captured), owned_remaining=len(remaining))
else:
    raise ValueError("Unknown helper action")
print(json.dumps(result))

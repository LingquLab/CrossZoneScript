"""Stage IPC controls, then run once under the authorized five-second idle gate."""
import base64
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ep16_smoke"))
from auth import run_jump

folder = Path(__file__).resolve().parent
files = {name: (folder / source).read_text() for name, source in
         [("probe_runner.py", "runner.py"), ("mapping.py", "mapping.py"),
          ("ipc_bridge.cpp", "ipc_bridge.cpp")]}
node64 = base64.b64encode((folder / "prepare_node.py").read_bytes()).decode()
prepare = '''import base64,concurrent.futures,json,shlex,subprocess
node64=NODE64
files=FILES
def prepare(index):
    code="import base64;exec(base64.b64decode("+repr(node64)+"))"
    command='docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -c '+shlex.quote(code)+' '+str(index)
    result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(57+index),command],input=json.dumps(files),capture_output=True,text=True,timeout=90)
    assert result.stdout.strip(),'IPC prepare returned no evidence on node '+str(index)
    row=json.loads(result.stdout)
    row['remote_exit']=result.returncode
    return row
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    print(json.dumps(list(pool.map(prepare,[0,1]))))
'''.replace("NODE64", repr(node64)).replace("FILES", repr(files))
prepared = json.loads(run_jump("python3 -", input_data=prepare.encode(), timeout=110))
if not all(row["compile_exit"] == 0 and row["remote_exit"] == 0 for row in prepared):
    print(json.dumps(dict(phase="PREPARE_FAILED", nodes=prepared, npu_started=False)))
    sys.exit(1)

templates = folder.parent / "ep16_smoke"
def adapt(text):
    return text.replace("ep16-send-4abdd6b8-v1-node", "ep16-ipcpath-4abdd6b8-v2-node").replace(
        "measure-v1", "ipcpath-run-v2")
supervisor = adapt((templates / "node_supervisor.py").read_text())
start = supervisor.index("argv = [")
end = supervisor.index("command = ", start)
supervisor = supervisor[:start] + '''argv = ["/usr/local/python3.12.13/bin/python3", "-m", "torch.distributed.run",
        "--nnodes=2", "--nproc-per-node=8", "--node-rank=" + str(index),
        "--master-addr=7.248.102.57", "--master-port=49548",
        "probe_runner.py", "--output", str(output),
        "--modes", "ipc_multi_port", "--clock-timeout-ms", "15000"]
''' + supervisor[end:]
helper = adapt((templates / "host_helper.py").read_text()).replace(
    "__SUPERVISOR64__", base64.b64encode(supervisor.encode()).decode())
controller = adapt((templates / "controller.py").read_text()).replace(
    "__HELPER64__", base64.b64encode(helper.encode()).decode()).replace("time.sleep(60)", "time.sleep(1)")
for name, source in [("supervisor", supervisor), ("helper", helper), ("controller", controller)]:
    compile(source, name, "exec")
result = json.loads(run_jump("python3 -", input_data=controller.encode(), timeout=1530))
destination = Path("D:/project/moegaMoePod/benchMark测试/ep16-20261215-measure-v1/ipcpath-run-v2.json")
destination.write_text(json.dumps(dict(prepared=prepared, result=result), indent=2), encoding="utf-8")
compact = {key: result[key] for key in ["run_id", "revision", "phase", "status", "npu_started",
           "interference_observed", "performance_contended", "rank0_summary"] if key in result}
compact["nodes"] = [dict(node=row["node"], compile_exit=row["compile_exit"],
                         manifest=row["manifest"]) for row in prepared]
compact["states"] = [{key: row[key] for key in ["node", "status", "exit", "errors"] if key in row}
                     for row in result.get("states", [])]
compact["cleanup"] = result.get("cleanup", [])
compact["evidence_saved"] = str(destination)
if result.get("status") != "PASS":
    compact["control_error"] = result.get("error")
    inspect = '''import concurrent.futures,json,shlex,subprocess
code="from pathlib import Path;import json,os;root=Path('/dev/shm/ep16-ipcpath-4abdd6b8-v2-node'+os.environ['EP16_NODE']);files=sorted((root/'ipcpath-run-v2').glob('rank*/failure.json'));print(json.dumps(json.loads(files[0].read_text()) if files else {}))"
def read(index):
    command='docker exec -e EP16_NODE='+str(index)+' deepep_test /usr/local/python3.12.13/bin/python3 -c '+shlex.quote(code)
    result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(57+index),command],capture_output=True,text=True,timeout=20)
    return json.loads(result.stdout) if result.returncode==0 else dict(read_failed=True)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:print(json.dumps(list(pool.map(read,[0,1]))))
'''
    compact["failures"] = json.loads(run_jump("python3 -", input_data=inspect.encode(), timeout=45))
print(json.dumps(compact))
sys.exit(0 if result.get("status") == "PASS" else 1)

"""Compare two L2 store policies under the existing five-second gate."""
import base64
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ep16_smoke"))
from auth import run_jump

folder = Path(__file__).resolve().parent
node64 = base64.b64encode((folder / "prepare_node.py").read_bytes()).decode()
runner = json.dumps({"probe_runner.py": (folder / "runner.py").read_text(),
                     "signal_observer.c": (folder / "signal_observer.c").read_text()})
remote = '''import concurrent.futures,json,shlex,subprocess
node64=NODE64
runner=RUNNER
def prepare(i):
 code="import base64;exec(base64.b64decode("+repr(node64)+"))"
 command='docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -c '+shlex.quote(code)+' '+str(i)
 result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(57+i),command],input=runner,capture_output=True,text=True,timeout=60)
 assert result.returncode==0,'Cache probe staging failed on node '+str(i)
 return json.loads(result.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:print(json.dumps(list(pool.map(prepare,[0,1]))))
'''.replace("NODE64", repr(node64)).replace("RUNNER", repr(runner))
prepared = json.loads(run_jump("python3 -", input_data=remote.encode(), timeout=80))
templates = folder.parent / "ep16_smoke"
def adapt(text):
    return text.replace("ep16-send-4abdd6b8-v1-node", "ep16-cachepath-4abdd6b8-v2-node").replace(
        "measure-v1", "cachepath-run-v2")
supervisor = adapt((templates / "node_supervisor.py").read_text())
start, end = supervisor.index("argv = ["), supervisor.index("command = ")
supervisor = supervisor[:start] + '''argv = ["/usr/local/python3.12.13/bin/python3", "-m", "torch.distributed.run",
        "--nnodes=2", "--nproc-per-node=8", "--node-rank=" + str(index),
        "--master-addr=7.248.102.57", "--master-port=49548",
        "probe_runner.py", "--output", str(output)]
''' + supervisor[end:]
helper = adapt((templates / "host_helper.py").read_text()).replace(
    "__SUPERVISOR64__", base64.b64encode(supervisor.encode()).decode())
helper = helper.replace("    captured = owned()", "    captured = owned()\n"
    "    (control / 'cleanup-start.json').write_text(json.dumps(dict(time=time.time(), "
    "helper_pid=os.getpid(), captured=list(captured))))")
controller = adapt((templates / "controller.py").read_text()).replace(
    "__HELPER64__", base64.b64encode(helper.encode()).decode()).replace("time.sleep(60)", "time.sleep(1)")
for name, source in [("supervisor", supervisor), ("helper", helper), ("controller", controller)]:
    compile(source, name, "exec")
result = json.loads(run_jump("python3 -", input_data=controller.encode(), timeout=1530))
destination = Path("D:/project/moegaMoePod/benchMark测试/ep16-20261215-measure-v1/cachepath-run-v2.json")
destination.write_text(json.dumps(dict(prepared=prepared, result=result), indent=2), encoding="utf-8")
compact = {key: result[key] for key in ["run_id", "revision", "phase", "status", "npu_started",
           "interference_observed", "performance_contended", "rank0_summary", "error"] if key in result}
compact["prepared"] = prepared
compact["states"] = [{key: row[key] for key in ["node", "status", "exit", "errors"] if key in row}
                     for row in result.get("states", [])]
compact["cleanup"] = result.get("cleanup", [])
print(json.dumps(compact))
sys.exit(0 if result.get("status") == "PASS" else 1)

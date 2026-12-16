"""Run the CPU-prepared four-host EP32 URMA controls under a five-second idle gate."""
import base64
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ep16_smoke"))
from auth import run_jump

templates = Path(__file__).resolve().parents[1] / "ep16_smoke"


def adapt(text):
    changes = {
        "ep16-send-4abdd6b8-v1-node": "ep32-urmaprobe-4abdd6b8-v2-node",
        "ep16-4abdd6b8-measure-v1": "ep32-4abdd6b8-urma-v2",
        "ep16-control-4abdd6b8-measure-v1": "ep32-control-4abdd6b8-urma-v2",
        "ep16-controller-4abdd6b8-measure-v1": "ep32-controller-4abdd6b8-urma-v2",
        "measure-v1": "urmaprobe32-run-v2",
        "49548": "49594", "49816": "49854",
    }
    for before, after in changes.items():
        text = text.replace(before, after)
    return text.replace("45eeffdc144a182250ca12b277b474cebe62fed2", "f39d2ea4898dbaca691c15a14c8ae6c33405592b")


supervisor = adapt((templates / "node_supervisor.py").read_text())
start = supervisor.index("argv = [")
end = supervisor.index("command = ", start)
supervisor = supervisor[:start] + '''argv = ["/usr/local/python3.12.13/bin/python3", "-m", "torch.distributed.run",
        "--nnodes=4", "--nproc-per-node=8", "--node-rank=" + str(index),
        "--master-addr=7.248.102.57", "--master-port=49594",
        "tests/ep32_urma_probe/runner.py", "--output", str(output), "--artifacts", str(root)]
''' + supervisor[end:]
helper = adapt((templates / "host_helper.py").read_text()).replace(
    "__SUPERVISOR64__", base64.b64encode(supervisor.encode()).decode())
helper = helper.replace('[49594, 49854]', '[49594, 49595, 49854]')
controller = adapt((templates / "controller.py").read_text()).replace(
    "__HELPER64__", base64.b64encode(helper.encode()).decode())
controller = controller.replace("max_workers=2", "max_workers=4").replace("[0, 1]", "[0, 1, 2, 3]")
controller = controller.replace("def pair(action):", "def nodes(action):").replace('pair("', 'nodes("')
controller = controller.replace("time.sleep(60)", "time.sleep(1)")
controller = controller.replace('(root / "export.json").write_text(json.dumps(result))',
                                '(root / "status.json").write_text(json.dumps(result))\n'
                                '(root / "export.json").write_text(json.dumps(result))')
for name, source in [("supervisor", supervisor), ("helper", helper), ("controller", controller)]:
    compile(source, name, "exec")
assert "--nnodes=4" in supervisor and "[0, 1, 2, 3]" in controller
assert "32" in supervisor and "49854" in helper
result = json.loads(run_jump("python3 -", input_data=controller.encode(), timeout=1700))
destination = Path("D:/project/moegaMoePod/benchMark测试/ep32-urmaprobe-20261216")
destination.mkdir(parents=True, exist_ok=True)
(destination / "run-v2.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
compact = {key: result[key] for key in ["run_id", "revision", "phase", "status", "npu_started",
    "idle_required_seconds", "performance_contended", "rank0_summary", "error"] if key in result}
compact["nodes"] = [{key: row[key] for key in ["node", "status", "exit", "output", "errors"] if key in row}
                    for row in result.get("states", [])]
compact["cleanup"] = result.get("cleanup", [])
if not result.get("npu_started"):
    compact["occupancy"] = [dict(node=i, idle=row["idle"], known=row["known"],
                                busy_devices=[d["device"] for d in row["devices"] if d["state"] == "busy"])
                            for i, row in enumerate(result.get("latest_devices", []))]
compact["evidence_saved"] = str(destination / "run-v2.json")
print(json.dumps(compact))
sys.exit(0 if result.get("status") == "PASS" or result.get("phase") == "WAITING_IDLE_WINDOW_ENDED" else 1)

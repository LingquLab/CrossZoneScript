"""Run the CPU-prepared two-host MEM layout controls under a five-second idle gate."""
import base64
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ep16_smoke"))
from auth import run_jump

templates = Path(__file__).resolve().parents[1] / "ep16_smoke"


def adapt(text):
    changes = {
        "ep16-send-4abdd6b8-v1-node": "ep-mapping-4abdd6b8-v1-node",
        "ep16-4abdd6b8-measure-v1": "ep16-4abdd6b8-mapping-v1",
        "ep16-control-4abdd6b8-measure-v1": "ep-mapping-control-4abdd6b8-v1",
        "ep16-controller-4abdd6b8-measure-v1": "ep-mapping-controller-4abdd6b8-v1",
        "measure-v1": "mapping-run-v1",
        "49548": "49614", "49816": "49874",
    }
    for before, after in changes.items():
        text = text.replace(before, after)
    return text.replace("45eeffdc144a182250ca12b277b474cebe62fed2", "6c9b9f958487f308b5b5c06731c35eef2c19d862")


supervisor = adapt((templates / "node_supervisor.py").read_text())
start = supervisor.index("argv = [")
end = supervisor.index("command = ", start)
supervisor = supervisor[:start] + '''argv = ["/usr/local/python3.12.13/bin/python3", "-m", "torch.distributed.run",
        "--nnodes=2", "--nproc-per-node=8", "--node-rank=" + str(index),
        "--master-addr=7.248.102.57", "--master-port=49614",
        "tests/ep_mem_mapping_probe/runner.py", "--world", "16", "--output", str(output), "--artifacts", str(root)]
''' + supervisor[end:]
helper = adapt((templates / "host_helper.py").read_text()).replace(
    "__SUPERVISOR64__", base64.b64encode(supervisor.encode()).decode())
helper = helper.replace('result["supervisor_alive"] = (start_tick(launch["pid"]) == launch["start_tick"])',
    'current_tick = start_tick(launch["pid"])\n'
    '        result["supervisor_alive"] = current_tick is not None and '
    '(launch["start_tick"] is None or current_tick == launch["start_tick"])')
controller = adapt((templates / "controller.py").read_text()).replace(
    "__HELPER64__", base64.b64encode(helper.encode()).decode())
controller = controller.replace("def pair(action):", "def nodes(action):").replace('pair("', 'nodes("')
controller = controller.replace("time.sleep(60)", "time.sleep(1)")
controller = controller.replace('(root / "export.json").write_text(json.dumps(result))',
                                '(root / "status.json").write_text(json.dumps(result))\n'
                                '(root / "export.json").write_text(json.dumps(result))')
for name, source in [("supervisor", supervisor), ("helper", helper), ("controller", controller)]:
    compile(source, name, "exec")
assert "--nnodes=2" in supervisor and "[0, 1]" in controller
assert "16" in supervisor and "49874" in helper
result = json.loads(run_jump("python3 -", input_data=controller.encode(), timeout=1700))
destination = Path("D:/project/moegaMoePod/benchMark测试/ep-mapping-20261216")
destination.mkdir(parents=True, exist_ok=True)
(destination / "run-v1.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
compact = {key: result[key] for key in ["run_id", "revision", "phase", "status", "npu_started",
    "idle_required_seconds", "performance_contended", "rank0_summary", "error"] if key in result}
compact["nodes"] = [{key: row[key] for key in ["node", "status", "exit", "output", "errors"] if key in row}
                    for row in result.get("states", [])]
compact["cleanup"] = result.get("cleanup", [])
prior_path = destination / "prior-ownership.json"
if prior_path.exists():
    prior = json.loads(prior_path.read_text(encoding="utf-8"))
    compact["prior_urma"] = prior["controllers"]
    compact["prior_urma_v2_supervisor_tail"] = [
        row["tail"][-6:] for row in prior["nodes"][0]["supervisors"] if row["version"] == 2]
if not result.get("npu_started"):
    compact["occupancy"] = [dict(node=i, idle=row["idle"], known=row["known"],
                                busy_devices=[d["device"] for d in row["devices"] if d["state"] == "busy"])
                            for i, row in enumerate(result.get("latest_devices", []))]
compact["evidence_saved"] = str(destination / "run-v1.json")
print(json.dumps(compact))
sys.exit(0 if result.get("status") == "PASS" or result.get("phase") == "WAITING_IDLE_WINDOW_ENDED" else 1)

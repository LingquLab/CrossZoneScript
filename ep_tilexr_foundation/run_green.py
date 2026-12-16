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
        "ep16-send-4abdd6b8-v1-node": "ep-tilexr-foundation-4abdd6b8-v1-node",
        "ep16-4abdd6b8-measure-v1": "ep16-4abdd6b8-tilexr-foundation-v1",
        "ep16-control-4abdd6b8-measure-v1": "ep-tilexr-foundation-control-4abdd6b8-v1",
        "ep16-controller-4abdd6b8-measure-v1": "ep-tilexr-foundation-controller-4abdd6b8-v1",
        "measure-v1": "foundation-run-v1",
        "49548": "49618", "49816": "49878",
    }
    for before, after in changes.items():
        text = text.replace(before, after)
    return text.replace("45eeffdc144a182250ca12b277b474cebe62fed2", "2affd6e8aa9e442d96bbd6bc5e13960eadfea4be")


supervisor = adapt((templates / "node_supervisor.py").read_text())
start = supervisor.index("argv = [")
end = supervisor.index("command = ", start)
supervisor = supervisor[:start] + '''argv = ["/usr/local/python3.12.13/bin/python3", "-m", "torch.distributed.run",
        "--nnodes=2", "--nproc-per-node=8", "--node-rank=" + str(index),
        "--master-addr=7.248.102.57", "--master-port=49618",
        "tests/ep_mem_mapping_probe/runner.py", "--world", "16", "--output", str(output), "--artifacts", str(root), "--modes", "hccl_exact", "tilexr_domain"]
''' + supervisor[end:]
helper = adapt((templates / "host_helper.py").read_text()).replace(
    "__SUPERVISOR64__", base64.b64encode(supervisor.encode()).decode())
helper = helper.replace("[49618, 49878]", "[49618, 49878, 49877]")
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
controller = controller.replace('all(s.get("exit") == 0 and len(s.get("summaries", [])) == 8',
    'all(s.get("exit") == 0 and len(s.get("summaries", [])) == 8 and '
    'all(len(rows) == 4 and {(r["mode"],r["peer"]) for r in rows} == '
    '{("hccl_exact",8),("hccl_exact",12),("tilexr_domain",8),("tilexr_domain",12)} '
    'and all(r["status"] == "PASS" and r["samples"] == 5 for r in rows) '
    'for rows in s.get("summaries", []))')
for name, source in [("supervisor", supervisor), ("helper", helper), ("controller", controller)]:
    compile(source, name, "exec")
assert "--nnodes=2" in supervisor and "[0, 1]" in controller
assert "16" in supervisor and "49878" in helper
result = json.loads(run_jump("python3 -", input_data=controller.encode(), timeout=1700))
destination = Path("D:/project/moegaMoePod/benchMark测试/ep-tilexr-foundation-20261216")
destination.mkdir(parents=True, exist_ok=True)
(destination / "run-v1.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
compact = {key: result[key] for key in ["run_id", "revision", "phase", "status", "npu_started",
    "idle_required_seconds", "performance_contended", "rank0_summary", "error"] if key in result}
compact["nodes"] = [{key: row[key] for key in ["node", "status", "exit", "output", "errors"] if key in row}
                    for row in result.get("states", [])]
compact["cleanup"] = result.get("cleanup", [])
if not result.get("npu_started"):
    compact["occupancy"] = [dict(node=i, idle=row["idle"], known=row["known"],
                                busy_devices=[d["device"] for d in row["devices"] if d["state"] == "busy"])
                            for i, row in enumerate(result.get("latest_devices", []))]
compact["evidence_saved"] = str(destination / "run-v1.json")
print(json.dumps(compact))
sys.exit(0 if result.get("status") == "PASS" or result.get("phase") == "WAITING_IDLE_WINDOW_ENDED" else 1)

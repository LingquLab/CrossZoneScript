"""Read the current T7 stage without touching running workers."""
import json
import shlex
from connection import inputs, connect
from profile_run import ROOT

PROBE = """
import json, pathlib, sys, time
root=pathlib.Path(sys.argv[1])
state={"directory":str(root),"exists":root.is_dir()}
for name in ("runtime.tar.gz","inputs.tar.gz","runtimes.json","launch.json","bench-summary.json"):
    state[name]=(root/name).exists()
if (root/"occupancy.jsonl").is_file():
    rows=(root/"occupancy.jsonl").read_text().splitlines()
    if rows:
        state["last_occupancy_transition"]=json.loads(rows[-1])
if (root/"runtimes.json").is_file():
    state["verified_node_runtimes"]=json.loads((root/"runtimes.json").read_text())
state["stage_dirs"]=[str(p.relative_to(root)) for p in sorted((root/"results").glob("*/*/meta.json"))]
state["completed_timing"]=[p.parent.name for p in (root/"results").glob("*/summary.json")]
state["selected_rounds"]={p.parent.name:json.loads(p.read_text()) for p in (root/"results").glob("*/selected_round.json")}
print(json.dumps(state))
"""
if __name__=="__main__":
    args,_=inputs()
    with connect(args) as jump:
        stdin,stdout,_=jump.exec_command(shlex.join(["python3","-",ROOT]),timeout=20)
        stdin.write(PROBE)
        stdin.channel.shutdown_write()
        data=stdout.read().decode()
        if stdout.channel.recv_exit_status():
            raise SystemExit(1)
        print(data.strip())

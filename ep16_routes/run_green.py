"""Run the staged MEM controls under the same five-second idle gate."""
import base64
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"ep16_smoke"))
from auth import run_jump

folder=Path(__file__).resolve().parents[1]/"ep16_smoke"
supervisor=(folder/"node_supervisor.py").read_text()
helper=(folder/"host_helper.py").read_text()
controller=(folder/"controller.py").read_text()
def adapt(text):
    return text.replace("ep16-send-4abdd6b8-v1-node","ep16-routeprobe-4abdd6b8-v1-node").replace("measure-v1","route-query-v1")
supervisor=adapt(supervisor)
start=supervisor.index("argv = [")
end=supervisor.index("command = ",start)
argv='''argv = ["/usr/local/python3.12.13/bin/python3", "-m", "torch.distributed.run",
        "--nnodes=2", "--nproc-per-node=8", "--node-rank=" + str(index),
        "--master-addr=7.248.102.57", "--master-port=49548",
        "probe_runner.py", "--output", str(output)]
'''
supervisor=supervisor[:start]+argv+supervisor[end:]
helper=adapt(helper).replace("__SUPERVISOR64__",base64.b64encode(supervisor.encode()).decode())
controller=adapt(controller).replace("__HELPER64__",base64.b64encode(helper.encode()).decode())
controller=controller.replace('result["rank0_summary"] = result["states"][0]["summaries"][0]',
    'result["rank0_summary"] = [r for r in result["states"][0]["summaries"][0] if r["peer"] in (8,12)]')

for name,source in [('supervisor',supervisor),('helper',helper),('controller',controller)]:
    compile(source,name,"exec")
print(run_jump("python3 -",input_data=controller.encode(),timeout=1530))

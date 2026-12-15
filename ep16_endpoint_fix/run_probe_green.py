import base64
import collections
import json
from pathlib import Path
import statistics
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"ep16_smoke"))
from auth import run_jump

folder=Path(__file__).resolve().parents[1]/"ep16_smoke"
supervisor=(folder/"node_supervisor.py").read_text()
helper=(folder/"host_helper.py").read_text()
controller=(folder/"controller.py").read_text()
def adapt(text):
    return (text.replace("ep16-send-4abdd6b8-v1-node","ep16-endpoint-fix-probe-4abdd6b8-v1-node")
            .replace("measure-v1","endpoint-probe-v1")
            .replace("45eeffdc144a182250ca12b277b474cebe62fed2","06119310c538238df262411674b6ff2b75998699"))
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
for name,source in [('supervisor',supervisor),('helper',helper),('controller',controller)]:
    compile(source,name,"exec")

# Read the earlier original traces while the new run seeks an idle window.
trace_root=Path("D:/project/moegaMoePod/benchMark测试/ep16-20261215-measure-v1")
groups={}
for case in ['urma','hybrid']:
    by_peer=collections.defaultdict(list)
    for rank in range(16):
        raw=json.loads((trace_root/"raw"/("rank%02d"%rank)/(case+"-trace0.json")).read_text())["traceEvents"]
        for worker in range(16):
            lane=[e for e in raw if e["tid"]==worker]
            if lane[0]["cat"]!="URMA":continue
            peer=(8^(rank&8))+((rank+worker)&7)
            by_peer[peer].append(dict(total=sum(e["dur"] for e in lane),
                cq=sum(e["dur"] for e in lane if e["name"]=="CQ_WAIT"),
                init=sum(e["dur"] for e in lane if e["name"]=="INIT")))
    groups[case]=[dict(peer=peer,total_mean_us=round(statistics.mean(r['total'] for r in rows),3),
        cq_mean_us=round(statistics.mean(r['cq'] for r in rows),3),
        init_mean_us=round(statistics.mean(r['init'] for r in rows),3)) for peer,rows in sorted(by_peer.items())]
(trace_root/"urma-peer-analysis.json").write_text(json.dumps(groups,indent=2),encoding="utf-8")
result=json.loads(run_jump("python3 -",input_data=controller.encode(),timeout=1530))
result["original_urma_peer_means"]=groups
print(json.dumps(result))

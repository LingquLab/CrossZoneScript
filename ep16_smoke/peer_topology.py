"""Read-only peer grouping and topology evidence with compact output."""
import base64
import collections
import json
from pathlib import Path
import shlex
from auth import run_jump

root = Path("D:/project/moegaMoePod/benchMark测试/ep16-20261215-measure-v1")
grouping = {}
for mode in ["mem", "hybrid"]:
    by_peer = collections.defaultdict(list)
    for rank in range(16):
        events = json.loads((root / "raw" / ("rank%02d" % rank) /
                             (mode + "-trace0.json")).read_text())["traceEvents"]
        for worker in range(16):
            lane = [e for e in events if e["tid"] == worker]
            if lane[0]["cat"] != "MEM":
                continue
            peer = (8 ^ (rank & 8)) + ((rank + worker) & 7)
            by_peer[peer].append(max(e["ts"] + e["dur"] for e in lane) -
                                 min(e["ts"] for e in lane))
    grouping[mode] = [[peer, round(sum(v) / len(v), 3), len(v)]
                      for peer, v in sorted(by_peer.items())]

node = r"""
from pathlib import Path
import json,subprocess,collections
paths=[Path('/etc/hccl_rootinfo.json')]
result={'files':[]}
for p in paths:
    if not p.is_file():continue
    data=json.loads(p.read_text())
    item={'path':str(p),'keys':list(data)[:25]}
    found=[]
    def find(value):
        if isinstance(value,dict):
            for k,v in value.items():
                if isinstance(v,str) and ('topo' in k.lower()) and Path(v).is_file():
                    found.append(v)
                elif isinstance(v,(dict,list)):find(v)
        elif isinstance(value,list):
            for v in value:find(v)
    find(data)
    item['topology_paths']=sorted(set(found))
    result['files'].append(item)
    for name in sorted(set(found))[:2]:
        raw=json.loads(Path(name).read_text())
        keys=collections.Counter();values=collections.defaultdict(collections.Counter)
        allowed={'type','link_type','linktype','protocol','plane_id','level','topo_type','device_id','rank_id','super_device_id','chip_id'}
        samples=[]
        def walk(value):
            if isinstance(value,dict):
                row={}
                for k,v in value.items():
                    keys[k]+=1
                    if k.lower() in allowed and isinstance(v,(str,int,float,bool)):
                        values[k][str(v)]+=1;row[k]=v
                    if isinstance(v,(dict,list)):walk(v)
                if row and len(samples)<12:samples.append(row)
            elif isinstance(value,list):
                for v in value:walk(v)
        walk(raw)
        result['files'].append({'path':name,'keys':keys.most_common(18),
            'attribute_counts':{k:dict(v.most_common(12)) for k,v in values.items()},
            'samples':samples})
print(json.dumps(result))
"""
remote = r"""
import subprocess,shlex,json,concurrent.futures
NODE64=NODE_PLACEHOLDER
def probe(i):
    host='7.248.102.'+str(57+i)
    wrapped="import base64;exec(base64.b64decode("+repr(NODE64)+"))"
    command='docker exec deepep_test /usr/local/python3.12.13/bin/python3 -c '+shlex.quote(wrapped)
    r=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@'+host,command],capture_output=True,text=True,timeout=30)
    result={'node':i,'topology':json.loads(r.stdout) if r.returncode==0 else {'exit':r.returncode}}
    cmd="LC_ALL=C timeout 8 /usr/local/sbin/npu-smi info -t topo"
    r=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@'+host,cmd],capture_output=True,text=True,timeout=20)
    result['smi_topology']={'exit':r.returncode,'lines':r.stdout.splitlines()[:28]}
    return result
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:print(json.dumps(list(pool.map(probe,[0,1]))))
"""
remote = remote.replace("NODE_PLACEHOLDER", repr(base64.b64encode(node.encode()).decode()))
topology = json.loads(run_jump("python3 -", input_data=remote.encode(), timeout=70))
result = dict(peer_duration_us=grouping, topology=topology)
(root / "peer-topology-evidence.json").write_text(json.dumps(result, indent=2),
                                               encoding="utf-8")
for row in topology:
    row["smi_topology"]["lines"] = [line[:180] for line in row["smi_topology"]["lines"][:14]]
    for file in row["topology"].get("files", []):
        file.pop("samples", None)
        if "keys" in file:
            file["keys"] = file["keys"][:12]
output = json.dumps(result)
assert len(output.encode()) < 6500
print(output)

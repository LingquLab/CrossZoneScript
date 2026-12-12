"""Inspect the build and local NIC mapping used by TileXR's AIV RDMA clock."""
from concurrent.futures import ThreadPoolExecutor
import json
from connection import connect, execute, inputs

CHECK=r"""
import ctypes.util, json, os, pathlib, re, shutil, subprocess
from pathlib import Path
def command(argv, seconds=5):
    try:
        p=subprocess.run(argv,text=True,errors="replace",capture_output=True,timeout=seconds)
        return p.stdout+"\n"+p.stderr
    except (OSError,subprocess.TimeoutExpired): return ""
def read(p):
    try: return p.read_text().strip()
    except OSError: return ""
base=Path("/var/tmp/tilexr-t7-cann92-build-9e2917e9-074f32cdf9/build")
cache=[s for s in read(base/"CMakeCache.txt").splitlines() if s.startswith(("TILEXR_BUILD_RDMA:","TILEXR_HAVE_IBVERBS_HEADER:","TILEXR_HAVE_IBV_EXTEND_HEADER:","TILEXR_IBV_EXTEND_INCLUDE:"))]
nics=[]
for nic in sorted(Path("/sys/class/infiniband").glob("*")):
    ports=[]
    for port in sorted((nic/"ports").glob("*")):
        active=read(port/"state")
        gids=[(p.name,read(port/"gid_attrs/types"/p.name),read(port/"gid_attrs/ndevs"/p.name),read(p)) for p in (port/"gids").glob("*")
              if read(p).replace("0","").replace(":","")]
        ports.append({"port":port.name,"state":active,"layer":read(port/"link_layer"),"gids":gids[:8]})
    nics.append({"name":nic.name,"device":(nic/"device").resolve().name,"ports":ports})
headers=[str(p) for top in (Path("/usr/include"),Path("/usr/local/Ascend/driver/include"),Path("/usr/local/Ascend/cann-9.2.0/aarch64-linux/include"))
         for pat in ("ibv_extend.h","*/ibv_extend.h","infiniband/verbs.h") for p in top.glob(pat)]
loc=command(["npu-smi","info","-m"]).splitlines()
addresses={}
dbloc={}
for i in range(8):
    ip=command(["hccn_tool","-i",str(i),"-ip","-g"])
    addresses[str(i)]=re.findall(r"(?im)^\s*ip(?:\s+address|addr)?\s*[:=]\s*([\da-f.:]+)",ip)
    board=command(["npu-smi","info","-t","board","-i",str(i)])
    bus=re.findall(r"(?i)\b(?:[0-9a-f]{4}:)?[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]\b",board)
    if bus: dbloc[str(i)]=bus[:4]
helptext=command(["hccn_tool","-h"])
dbhelp=[s.strip()[:160] for s in helptext.splitlines() if re.search(r"doorbell|db.mode",s,re.I)]
env={k:os.environ[k] for k in ("TILEXR_ENABLE_RDMA","TILEXR_RDMA_MODE","TILEXR_RDMA_DB_MODE") if k in os.environ}
print("T7 "+json.dumps({"build":cache,"libraries":{k:ctypes.util.find_library(k) for k in ("ibverbs","ibv_extend")},
      "nics":nics,"npu_ip":addresses,"npu_bus":dbloc,"mapping":[l[:130] for l in loc if re.search(r"\d|Chip|NPU",l)][:16],
      "db_query_help":dbhelp,"env":env,"headers":headers}))
"""
if __name__=="__main__":
    args,nodes=inputs()
    with connect(args) as jump:
        def scan(node):
            rows=execute(jump,node,["bash","-c",'source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null 2>&1 || true; exec python3 -'],
                         data=CHECK.encode(),timeout=85)
            return node,json.loads(rows[-1])
        with ThreadPoolExecutor(max_workers=2) as pool:
            info=dict(pool.map(scan,nodes))
    # Keep complete maps green-local and report topology and binding evidence compactly.
    from pathlib import Path
    Path("t7-host92-clock-nics.json").write_text(json.dumps(info,indent=2))
    summary={}
    for node,value in info.items():
        summary[node]={"nic_count":len(value["nics"]),"names":[n["name"] for n in value["nics"]][:20],
                       "ports_active":sum("ACTIVE" in p["state"] for n in value["nics"] for p in n["ports"]),
                       "npu_ips_found":sum(bool(v) for v in value["npu_ip"].values()),"libraries":value["libraries"]}
    leader=info[nodes[0]].copy()
    leader["nics"]=leader["nics"][:10]
    print(json.dumps({"nodes":summary,"leader":leader},separators=(",",":")))

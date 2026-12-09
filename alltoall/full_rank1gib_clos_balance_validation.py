"""每 rank 1 GiB Full AllToAll 设备侧耗时复测。"""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument("--args-file", type=Path, required=True)
args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
rank_count=int(args["ranks"])
assert rank_count in (8,16)
hosts = ("141.62.19.18", "141.62.19.63")
key = Path(args["key"])
assert key.is_file()
ssh = [shutil.which("ssh"), "-T", "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
       "-o", "StrictHostKeyChecking=accept-new", "-o", "UpdateHostKeys=no",
       "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=15", "-i", str(key)]
workspace = Path(tempfile.mkdtemp(prefix="full16p-hccl-", dir=Path.cwd()))
remote = r'''
import concurrent.futures, fcntl, hashlib, json, os, re, shlex, signal, subprocess, sys, time, uuid
from pathlib import Path

rank_count=int(sys.argv[1])
assert rank_count in (8,16)
hosts=("141.62.19.18","141.62.19.63")[:rank_count//8]
rank_bytes=1024**3
peer_bytes=rank_bytes//rank_count
root=Path("/root/tilexr-full16p-hccl-4181abaa-06682c7a")
roots=(Path("/root/tilexr-full-8p.kIsi9lAk"),Path("/root/tilexr-full-8p.qc9ILkhj"))
revision="7760851e2d707432fc5606fbd77ae2300b19a003"
kernel_sha="bb0c19bb0c3f572b9550d39e53969a5e8b36e39eb696f5c29aadb7cafb8a3001"
lock=(root/"run.lock").open("a")
lock_deadline=time.monotonic()+600
while True:
    try:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        break
    except BlockingIOError:
        if time.monotonic()>=lock_deadline:
            print(json.dumps({"stage":"waiting_for_previous_test","rank_count":rank_count}))
            raise SystemExit(0)
        time.sleep(5)
assert json.loads((root/"qualification.json").read_text())["stage"]=="passed"
out=root/("full-validation-clos-balance-rank1gib-"+str(rank_count)+"p")
out.mkdir(exist_ok=True)
state_file=out/"state.json"
state=json.loads(state_file.read_text()) if state_file.is_file() else {}
def node_call(node, command, data=None, timeout=30):
    if node==hosts[0]:
        argv=["bash","-lc",command]
    else:
        argv=["ssh","-T","-o","BatchMode=yes","-o","ConnectTimeout=8","-o","StrictHostKeyChecking=accept-new",
              "root@"+node,command]
    return subprocess.run(argv,input=data,capture_output=True,timeout=timeout)

# 通过已知测试二进制路径识别本次 HCCL 进程。
probe_code="""import json,subprocess,re,sys
from pathlib import Path
p=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=15)
present={int(x) for x in re.findall(r'^\\|\\s*(\\d+)\\s*\\|\\s*Ascend950',p.stdout,re.M)}
idle={int(x) for x in re.findall(r'No running processes found in NPU (\\d+)\\b',p.stdout)}
owners={int(pid) for _,pid in re.findall(r'^\\|\\s*(\\d+)\\s*\\|\\s*(\\d+)\\s*\\|',p.stdout,re.M)}
foreign=0
for pid in owners:
    try:
        argv=(Path('/proc')/str(pid)/'cmdline').read_bytes().decode(errors='replace').split('\\0')
        if sys.argv[1] not in argv: foreign+=1
    except FileNotFoundError: pass
    except OSError: foreign+=1
print(json.dumps({'valid':p.returncode==0 and present==set(range(8)),'idle':len(idle),'owners':len(owners),'foreign':foreign}))
"""

def occupancy():
    def probe(node):
        command="python3 - "+shlex.quote(str(roots[hosts.index(node)]/"install-off/libexec/tilexr-unitest/tilexr_unitest_worker"))
        p=node_call(node,command,probe_code.encode(),25)
        if p.returncode: return {"valid":False,"idle":0,"owners":0,"foreign":0}
        return json.loads(p.stdout.decode().splitlines()[-1])
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(probe,hosts))

def wait_idle():
    end=time.monotonic()+600
    count=0
    while time.monotonic()<end:
        states=occupancy()
        if not all(s["valid"] for s in states): return False,states
        count=count+1 if all(s["idle"]==8 for s in states) else 0
        if count==2:return True,states
        time.sleep(5)
    return False,states

import csv, socket, statistics, sys

def save():
    temporary=state_file.with_suffix(".tmp")
    temporary.write_text(json.dumps(state,indent=2)+"\n")
    temporary.replace(state_file)

# 两节点各使用自身的已验证安装和本地 RootInfo。
rootinfos=(
    Path("/home/l00929943/tilexr-full16p-rootinfo-94xuijyj/hccl_rootinfo.json"),
    Path("/home/l00929943/tilexr-full16p-rootinfo-s5_g06rs/hccl_rootinfo.json"),
)
rootinfo_hashes=(
    "5acb467068857123066468216978f049c5e875e0852ee1813005142fe1893d15",
    "40789ac0243db574726e1d5b83dba17697f02cfc5c29f97faace69130eb1b468",
)
placement=[]
for i,node in enumerate(hosts):
    prefix=roots[i]/"install-off"
    verify_code="""import json,hashlib,sys,os
from pathlib import Path
root=Path(sys.argv[1])
m=json.loads((root/'manifest.json').read_text())
assert m['revision']==sys.argv[2] and m['profiling'] is False
for name,sha in m['files'].items():
    paths=list((root/'install-off').rglob(name))
    assert len(paths)==1 and hashlib.sha256(paths[0].read_bytes()).hexdigest()==sha
assert m['files']['tilexr_alltoall_urma_jetty_peers_full_kernel.o']==sys.argv[3]
print(json.dumps({'library_dirs':[d for d in os.environ.get('LD_LIBRARY_PATH','').split(':') if d.startswith('/') and 'devlib' not in Path(d).parts and Path(d).is_dir()]}))"""
    verify_command="source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 && "+shlex.join(["python3","-",str(roots[i]),revision,kernel_sha])
    checked=node_call(node,verify_command,verify_code.encode(),45)
    assert checked.returncode==0
    library_dirs=json.loads(checked.stdout.decode().splitlines()[-1])["library_dirs"]
    validated=node_call(node,"sha256sum "+shlex.quote(str(rootinfos[i])))
    assert validated.returncode==0 and validated.stdout.decode().split()[0]==rootinfo_hashes[i]
    env_script=roots[i]/"full-rank1gib-generated-rootinfo-env.sh"
    remote_output=roots[i]/"full16p-results"
    shell="""#!/bin/bash
set -eo pipefail
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export TILEXR_ENABLE_UDMA=1 TILEXR_ENABLE_CREDIT_IPC=1 TILEXR_ENABLE_SDMA=1
export TILEXR_UDMA_SHARED_QP_COUNT=39 TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT=16
export TILEXR_UDMA_ROOTINFO_PATH="""+shlex.quote(str(rootinfos[i]))+"""
export ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7 ASCEND_GLOBAL_LOG_LEVEL=2
"""
    cmd="mkdir -p "+shlex.quote(str(remote_output))+" && cat > "+shlex.quote(str(env_script))
    p=node_call(node,cmd,shell.encode())
    assert p.returncode==0
    dirs=list(dict.fromkeys([str(prefix/"lib"),"/usr/local/Ascend/driver/lib64/driver","/usr/local/Ascend/driver/lib64/common","/usr/local/Ascend/driver/lib64",*library_dirs]))
    placement.append({"name":"node"+str(i),"devices":list(range(8)),"framework_prefix":str(prefix),"environment_script":str(env_script),"output_root":str(remote_output),"runtime_library_dirs":dirs})
inventory=out/"inventory.json"
inventory.write_text(json.dumps({"version":1,"clusters":{"full16p":{"user":"root","hosts":[{"name":"node"+str(i),"address":node} for i,node in enumerate(hosts)]}}},indent=2)+"\n")
placement_path=out/"placement.json"
placement_path.write_text(json.dumps({"schema":"tilexr.unitest.placement.v1","hosts":placement},indent=2)+"\n")
case_name="alltoall_full_8p_512b_peer_npu.json" if rank_count==8 else "alltoall_full_16p_1gib_total_npu.json"
case_template=json.loads((roots[0]/"install-off/share/tilexr-unitest/cases"/case_name).read_text())
assert case_template["world_size"]==rank_count

def parse_perf(report,folder):
    assert report["tool_result"]["status"]=="export_executed"
    parser_code="""import csv,json,statistics,sys
from pathlib import Path
requests=json.loads(sys.stdin.read())
result={}
for rank,path in requests:
    values=[]
    for p in Path(path).rglob('op_summary_*.csv'):
        with p.open(newline='',errors='replace') as f:
            for row in csv.DictReader(f):
                if 'tilexr_alltoall_urma_jetty_peers_full_kernel' in row.get('Op Name',''):
                    values.append(float(row['Task Duration(us)']))
    result[str(rank)]={'count':len(values),'mean_us':statistics.mean(values) if values else None,'min_us':min(values) if values else None,'max_us':max(values) if values else None}
print(json.dumps(result))"""
    # Pass the small parser via -c and its path list via stdin.
    ranks={}
    for i,node in enumerate(hosts):
        invocations=(report["tool_result"]["hosts"]["node"+str(i)]["invocations"] if rank_count==16 else report["tool_result"]["invocations"])
        requests=[(item["rank"],item["raw_output_dir"]) for item in invocations]
        assert sorted(r for r,_ in requests)==list(range(i*8,(i+1)*8))
        result=node_call(node,"python3 -c "+shlex.quote(parser_code),json.dumps(requests).encode(),45)
        assert result.returncode==0
        ranks.update(json.loads(result.stdout.decode().splitlines()[-1]))
    assert set(ranks)==set(map(str,range(rank_count)))
    (folder/"device-times.json").write_text(json.dumps(ranks,indent=2)+"\n")
    if any(row["count"]!=100 for row in ranks.values()):
        return {"status":"profile_incomplete","rank_sample_counts":{k:v["count"] for k,v in ranks.items()}}
    means=[r["mean_us"] for r in ranks.values()]
    return {"status":"passed","rank0_us":ranks["0"]["mean_us"],"max_rank_us":max(means),"min_rank_us":min(means),"rank_means_us":means,"samples_per_rank":100,"alg_bandwidth_GBs":rank_bytes/(max(means)*1000)}

def run_point(label,peer_bytes,mode):
    if state.get(label,{}).get("status")=="passed":
        return True
    ready,occupancy_before=wait_idle()
    if not ready:
        return False
    folder=out/(label+"-"+uuid.uuid4().hex[:8])
    folder.mkdir(mode=0o700)
    case=dict(case_template,id="alltoall_full_"+str(rank_count)+"p_"+str(peer_bytes)+"b_peer",elements_per_peer=peer_bytes//4)
    case_path=folder/"case.json"
    case_path.write_text(json.dumps(case,indent=2)+"\n")
    with socket.socket() as probe:
        probe.bind((hosts[0],0))
        port=probe.getsockname()[1]
    command=[str(roots[0]/"install-off/bin/tilexr-unitest"),"--case",str(case_path)]
    env=dict(os.environ)
    if rank_count==16:
        command+=["--inventory",str(inventory),"--cluster","full16p","--placement",str(placement_path),"--comm-id",hosts[0]+":"+str(port)]
    else:
        command+=["--devices","0,1,2,3,4,5,6,7"]
        env.update(TILEXR_ENABLE_UDMA="1",TILEXR_ENABLE_CREDIT_IPC="1",TILEXR_ENABLE_SDMA="1",
                   TILEXR_UDMA_SHARED_QP_COUNT="39",TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT="16",
                   TILEXR_UDMA_ROOTINFO_PATH=str(rootinfos[0]),ASCEND_RT_VISIBLE_DEVICES="0,1,2,3,4,5,6,7",ASCEND_GLOBAL_LOG_LEVEL="2",
                   LD_LIBRARY_PATH=":".join(placement[0]["runtime_library_dirs"]))
    command+=["--target","npu","--mode",mode,"--init-timeout","300","--timeout","480","--exit-timeout","180","--output-dir",str(folder/"controller")]
    if mode=="perf":
        command+=["--warmup","30","--iterations","100","--batches","1","--profiling","--profiling-tool","msprof"]
    else:
        command+=["--no-profiling"]
        if mode=="correctness":
            command+=["--iterations","100","--check-schedule","every_iteration" if peer_bytes<=516 else "powers_of_two"]
    (folder/"command.json").write_text(json.dumps(command,indent=2)+"\n")
    reason=""
    with (folder/"controller.log").open("wb") as log:
        process=subprocess.Popen(command,cwd=folder,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        deadline=time.monotonic()+1200
        while process.poll() is None:
            time.sleep(3)
            if process.poll() is not None:break
            states=occupancy()
            if not all(s["valid"] for s in states):
                reason="occupancy_unknown"
                break
            if any(s["foreign"] for s in states):
                reason="foreign_process_detected"
                break
            if time.monotonic()>deadline:
                reason="timeout"
                break
        if process.poll() is None:
            process.send_signal(signal.SIGINT)
            try:process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)
    report_path=folder/"controller/result.json"
    report=json.loads(report_path.read_text()) if report_path.is_file() else {}
    row={"status":"interrupted" if reason else "failed","reason":reason,"exit":process.returncode,"result_dir":str(folder),"mode":mode,"peer_bytes":peer_bytes,"reported_status":report.get("status"),"error":str(report.get("error",""))[:300],"last_passed_checkpoint":report.get("last_passed_checkpoint"),"remote_outputs":report.get("remote_outputs",{})}
    if process.returncode==0 and not reason and report.get("status")=="passed" and report.get("operator_result",{}).get("status")=="passed":
        try:
            assert len(report["phases"]["release"])==rank_count and all(v["status"]=="passed" for v in report["phases"]["release"].values())
            assert all(len(c["validate"])==rank_count and all(v["status"]=="passed" for v in c["validate"].values()) for c in report["checkpoints"])
            if mode=="correctness":assert report["last_passed_checkpoint"]==100
            if mode=="perf":
                m=report["measurement"]
                assert (m["warmup"],m["iterations"],m["batches"])==(30,100,1)
                assert len(report["host_batches"][0]["validate"])==rank_count and all(v["status"]=="passed" for v in report["host_batches"][0]["validate"].values())
                row.update(parse_perf(report,folder))
            else:row.update(status="passed",validated_ranks=rank_count,checkpoints=len(report["checkpoints"]))
        except (AssertionError,KeyError,ValueError,OSError) as exc:
            row.update(status="failed",reason="result_validation_failed",error=type(exc).__name__)
    if row["status"]!="passed":
        excerpts=[]
        for i,node in enumerate(hosts):
            path=row["remote_outputs"].get("node"+str(i))
            if not path:continue
            code="""import json,re,sys
from pathlib import Path
lines=[]
for p in sorted(Path(sys.argv[1]).glob('rank-*.log')):
    for l in p.read_text(errors='replace').splitlines():
        if re.search(r'TileXR Full.*(failure|failed)|UDMA.*(failed|unavailable)|TileXRAllToAllEx|tilexr init failed',l,re.I):
            lines.append(l[:300])
            if len(lines)==4:break
    if len(lines)==4:break
print(json.dumps(lines))"""
            r=node_call(node,"python3 -c "+shlex.quote(code)+" "+shlex.quote(path),timeout=30)
            if r.returncode==0:excerpts+=json.loads(r.stdout.decode().splitlines()[-1])
        row["diagnostics"]=excerpts[:8]
    state[label]=row
    save()
    return row["status"]=="passed"

status="complete"
points=[("perf-0",peer_bytes,"perf")]
for label,bytes_,mode in points:
    if not run_point(label,bytes_,mode):
        status="waiting_for_idle" if label not in state else state[label]["status"]
        break
summary={"stage":status,"revision":revision,"kernel_sha256":kernel_sha,"rank_count":rank_count,"peer_bytes":peer_bytes,
         "rank_bytes":rank_bytes,"global_bytes":rank_bytes*rank_count,"result_dir":str(out),"rootinfo_hashes":rootinfo_hashes[:len(hosts)],"results":state,"occupancy_after":occupancy()}
(out/"summary.json").write_text(json.dumps(summary,indent=2)+"\n")
for row in summary["results"].values():
    if row.get("status")=="passed":
        row.pop("remote_outputs",None)
        row.pop("rank_means_us",None)
print(json.dumps(summary,separators=(",",":")))
'''
cmd=ssh+["root@"+hosts[0],"source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 && python3 - "+str(rank_count)]
run=subprocess.run(cmd,input=remote.encode(),capture_output=True,timeout=3000)
(workspace/"output.log").write_bytes(run.stdout+run.stderr)
if run.returncode==0:
    print(run.stdout.decode().strip())
else:
    print(json.dumps({"stage":"remote_failed","exit":run.returncode,"error_types":[v for v in ("Traceback","AssertionError","TimeoutExpired","BlockingIOError") if v.encode() in run.stderr]}))

"""每 rank 1 GiB 的 HCCL AICPU_TS 设备侧通信耗时采集。"""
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
import concurrent.futures, csv, fcntl, hashlib, json, os, re, shlex, signal, sqlite3, statistics, subprocess, sys, time, uuid
from pathlib import Path

rank_count=int(sys.argv[1])
assert rank_count in (8,16)
hosts=("141.62.19.18","141.62.19.63")[:rank_count//8]
rank_bytes=1024**3
peer_bytes=rank_bytes//rank_count
root=Path("/root/tilexr-full16p-hccl-4181abaa-06682c7a")
binary=root/"official-source/bin/alltoall_test"
sha="7c3e04eda14cd43739fc68052a9799fd94976736237df8b35354d21bbfe84552"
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
assert hashlib.sha256(binary.read_bytes()).hexdigest()==sha
previous=root/("communication-profile-rank1gib-"+str(rank_count)+"p.json")
if previous.is_file() and json.loads(previous.read_text()).get("stage")=="passed":
    print(previous.read_text())
    raise SystemExit(0)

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
        env=(Path('/proc')/str(pid)/'environ').read_bytes().split(b'\\0')
        owned=(b'TILEXR_BENCHMARK_RUN_ID='+sys.argv[2].encode()) in env
        if not owned: foreign+=1
    except FileNotFoundError: pass
    except OSError: foreign+=1
print(json.dumps({'valid':p.returncode==0 and present==set(range(8)),'idle':len(idle),'owners':len(owners),'foreign':foreign}))
"""

run_token=uuid.uuid4().hex
def occupancy():
    command=shlex.join(["python3","-",str(binary),run_token])
    def probe(node):
        p=node_call(node,command,probe_code.encode(),25)
        if p.returncode: return {"valid":False,"idle":0,"owners":0,"foreign":0}
        return json.loads(p.stdout.decode().splitlines()[-1])
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(probe,hosts))

def wait_idle():
    end=time.monotonic()+120
    count=0
    while time.monotonic()<end:
        states=occupancy()
        if not all(s["valid"] for s in states): return False,states
        count=count+1 if all(s["idle"]==8 for s in states) else 0
        if count==2:return True,states
        time.sleep(5)
    return False,states

ready,status=wait_idle()
if not ready:
    print(json.dumps({"stage":"waiting_for_idle","occupancy":status}))
    raise SystemExit(0)

folder=root/("communication-profile-rank1gib-"+str(rank_count)+"p-"+uuid.uuid4().hex[:10])
folder.mkdir(mode=0o700)
wrapper=folder/"rank.sh"
wrapper_source="""#!/bin/bash
set -eo pipefail
exec unshare --mount --propagation private bash """+shlex.quote(str(folder/"rank-inner.sh"))+""" "$@"
"""
inner_source="""#!/bin/bash
set -eo pipefail
rank=${PMI_RANK:?MPI rank required}
if ((rank < 8)); then
    rootinfo=/home/l00929943/tilexr-full16p-rootinfo-94xuijyj/hccl_rootinfo.json
    expected=5acb467068857123066468216978f049c5e875e0852ee1813005142fe1893d15
else
    rootinfo=/home/l00929943/tilexr-full16p-rootinfo-s5_g06rs/hccl_rootinfo.json
    expected=40789ac0243db574726e1d5b83dba17697f02cfc5c29f97faace69130eb1b468
fi
mount --bind "$rootinfo" /etc/hccl_rootinfo.json
read -r actual _ < <(sha256sum /etc/hccl_rootinfo.json)
test "$actual" = "$expected"
export TILEXR_BENCHMARK_RUN_ID="""+run_token+"""
printf '%s\\n' "$actual" > """+shlex.quote(str(folder))+"""/rootinfo-rank-$rank.sha256
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export LD_LIBRARY_PATH=/usr/local/mpich-4.1.3/lib:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:/usr/local/Ascend/driver/lib64:$LD_LIBRARY_PATH
export ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7
export HCCL_CONNECT_TIMEOUT=120 HCCL_EXEC_TIMEOUT=120 ASCEND_GLOBAL_LOG_LEVEL=2
export ASCEND_PROCESS_LOG_PATH="""+shlex.quote(str(folder/"plog"))+"""
rank=${PMI_RANK:?MPI rank required}
profile="""+shlex.quote(str(folder))+"""/profile-$rank
mkdir -m 700 "$profile"
exec msprof --application=\""""+shlex.quote(str(binary))+""" $*" --output="$profile" --task-time=on --aicpu=on --hccl=on --export=on
"""
wrapper.write_text(wrapper_source)
wrapper.chmod(0o700)
inner=folder/"rank-inner.sh"
inner.write_text(inner_source)
if rank_count==16:
    p=node_call(hosts[1],"mkdir -m 700 "+shlex.quote(str(folder))+" && cat > "+shlex.quote(str(wrapper))+" && chmod 700 "+shlex.quote(str(wrapper)),wrapper_source.encode())
    assert p.returncode==0
    p=node_call(hosts[1],"cat > "+shlex.quote(str(inner)),inner_source.encode())
    assert p.returncode==0
    check=node_call(hosts[1],"sha256sum "+shlex.quote(str(binary)))
    assert check.returncode==0 and check.stdout.decode().split()[0]==sha
env={k:v for k,v in os.environ.items() if not k.startswith("HCCL_")}
env["PATH"]="/usr/local/mpich-4.1.3/bin:"+env.get("PATH","")
env["LD_LIBRARY_PATH"]="/usr/local/mpich-4.1.3/lib:"+env.get("LD_LIBRARY_PATH","")
command=["/usr/local/mpich-4.1.3/bin/mpirun","-launcher","ssh","-hosts",",".join(hosts),"-ppn","8","-n",str(rank_count),str(wrapper),
         "-p","8","-b",str(rank_bytes),"-e",str(rank_bytes),"-d","int32","-a","aicpu_ts","-t","0","-w","30","-n","100","-c","1"]
(folder/"command.json").write_text(json.dumps(command,indent=2)+"\n")
reason=""
with (folder/"controller.log").open("wb") as log:
    p=subprocess.Popen(command,cwd=folder,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
    deadline=time.monotonic()+700
    while p.poll() is None:
        time.sleep(3)
        if p.poll() is not None:break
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
    if p.poll() is None:
        p.send_signal(signal.SIGINT)
        try:p.wait(timeout=25)
        except subprocess.TimeoutExpired:
            p.terminate()
            try:p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(timeout=10)
text=(folder/"controller.log").read_text(errors="replace")
rows=re.findall(r'^\s*(\d+)\s*\|\s*([0-9.eE+-]+)\s*\|[^\n]*\|\s*(\w+)\s*$',text,re.M)
valid=p.returncode==0 and not reason and not re.search(r'hccl interface return err|hccl_op_base execute failed|check[^\n]*failed|error while loading',text,re.I)
valid=valid and bool(re.search(r'iters is 100, warmup_iters is 30',text)) and len(rows)==1 and rows[0][0]==str(rank_bytes) and rows[0][2]=="success"
states=occupancy()
summary={"stage":"passed" if valid else "interrupted" if reason else "failed","exit":p.returncode,"reason":reason,
         "result_dir":str(folder),"rank_bytes":rank_bytes,"peer_bytes":peer_bytes,"global_bytes":rank_bytes*rank_count,
         "accelerator":"aicpu_ts","rank_count":rank_count,"warmup":30,"iterations":100,
         "acl_event_average_us":float(rows[0][1]) if valid else None,"official_check":rows[0][2] if valid else None,
         "occupancy_after":states}
# Read only device-side HCCL operation spans, excluding warmups and validation.
profile_code="""import csv,json,sqlite3,statistics,sys
from pathlib import Path
folder=Path(sys.argv[1])
rank_count=int(sys.argv[2])
rows=[]
for db in sorted(folder.glob('profile-*/**/hccl_single_device.db')):
    rank=int(next(p for p in db.parts if p.startswith('profile-')).split('-')[-1])
    try:
        with sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True) as conn:
            samples=conn.execute('SELECT start,end,rank_size,count,data_type,op_type FROM HCCLOpSingleDevice ORDER BY start').fetchall()
        filtered=[(a,b) for a,b,rs,c,d,op in samples if str(rs)==str(rank_count) and str(c)==str((1024**3)//rank_count//4) and str(d).upper()=='INT32' and 'alltoall' in str(op).lower()]
        if len(filtered)!=131: continue
        all_us=[(b-a)/1000 for a,b in filtered]
        if min(all_us)<=0: continue
        measured=all_us[30:130]
        rootinfo=folder/("rootinfo-rank-"+str(rank)+".sha256")
        expected=("5acb467068857123066468216978f049c5e875e0852ee1813005142fe1893d15" if rank<8 else "40789ac0243db574726e1d5b83dba17697f02cfc5c29f97faace69130eb1b468")
        assert rootinfo.read_text().strip()==expected
        rows.append({'rank':rank,'calls':len(filtered),'measured':len(measured),'mean_us':statistics.mean(measured),'median_us':statistics.median(measured),'min_us':min(measured),'max_us':max(measured),'all_mean_us':statistics.mean(all_us)})
    except (sqlite3.Error,ValueError,StopIteration): continue
print(json.dumps(rows))
"""
profile_rows=[]
if valid:
    for node in hosts:
        reply=node_call(node,shlex.join(["python3","-",str(folder),str(rank_count)]),profile_code.encode(),60)
        if reply.returncode==0:
            profile_rows.extend(json.loads(reply.stdout.decode().splitlines()[-1]))
    valid=len(profile_rows)==rank_count and {row["rank"] for row in profile_rows}==set(range(rank_count))
summary["profile_rows"]=sorted(profile_rows,key=lambda row:row["rank"])
summary["stage"]="passed" if valid else "interrupted" if reason else "failed"
if valid:
    summary["device_rank0_mean_us"]=next(row["mean_us"] for row in profile_rows if row["rank"]==0)
    summary["device_max_rank_mean_us"]=max(row["mean_us"] for row in profile_rows)
    summary["alg_bandwidth_GBs"]=rank_bytes/(summary["device_max_rank_mean_us"]*1000)
else:
    summary["diagnostic_categories"]=[category for category in ("error","fail","invalid","unsupported","abort","exception") if re.search(category,text,re.I)]
(folder/"summary.json").write_text(json.dumps(summary,indent=2)+"\n")
if valid:previous.write_text(json.dumps(summary,indent=2)+"\n")
summary["profile_rows"]=[[r["rank"],r["measured"],round(r["mean_us"],3),round(r["median_us"],3)] for r in summary["profile_rows"]]
summary["rootinfo_verified_ranks"]=len(summary["profile_rows"])
print(json.dumps(summary,separators=(",",":")))
'''
cmd=ssh+["root@"+hosts[0],"source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 && python3 - "+str(rank_count)]
run=subprocess.run(cmd,input=remote.encode(),capture_output=True,timeout=1600)
(workspace/"output.log").write_bytes(run.stdout+run.stderr)
if run.returncode==0:
    print(run.stdout.decode().strip())
else:
    print(json.dumps({"stage":"remote_failed","exit":run.returncode,"error_types":[v for v in ("Traceback","AssertionError","TimeoutExpired","BlockingIOError") if v.encode() in run.stderr]}))

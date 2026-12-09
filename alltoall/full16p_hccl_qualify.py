"""16P 的 HCCL AICPU_TS 环境验证。"""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument("--args-file", type=Path, required=True)
args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
hosts = ("141.62.19.18", "141.62.19.63")
key = Path(args["key"])
assert key.is_file()
ssh = [shutil.which("ssh"), "-T", "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
       "-o", "StrictHostKeyChecking=accept-new", "-o", "UpdateHostKeys=no",
       "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=15", "-i", str(key)]
workspace = Path(tempfile.mkdtemp(prefix="full16p-hccl-", dir=Path.cwd()))
remote = r'''
import concurrent.futures, fcntl, hashlib, json, os, re, shlex, signal, subprocess, time, uuid
from pathlib import Path

hosts=("141.62.19.18","141.62.19.63")
root=Path("/root/tilexr-full16p-hccl-4181abaa-06682c7a")
binary=root/"official-source/bin/alltoall_test"
sha="7c3e04eda14cd43739fc68052a9799fd94976736237df8b35354d21bbfe84552"
lock=(root/"run.lock").open("a")
fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
assert hashlib.sha256(binary.read_bytes()).hexdigest()==sha
previous=root/"qualification.json"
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
        if sys.argv[1] not in argv: foreign+=1
    except OSError: foreign+=1
print(json.dumps({'valid':p.returncode==0 and present==set(range(8)),'idle':len(idle),'owners':len(owners),'foreign':foreign}))
"""

def occupancy():
    command="python3 - "+shlex.quote(str(binary))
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

folder=root/("qualify-"+uuid.uuid4().hex[:10])
folder.mkdir(mode=0o700)
wrapper=folder/"rank.sh"
wrapper_source="""#!/bin/bash
set -eo pipefail
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export LD_LIBRARY_PATH=/usr/local/mpich-4.1.3/lib:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:/usr/local/Ascend/driver/lib64:$LD_LIBRARY_PATH
export ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7
export HCCL_CONNECT_TIMEOUT=120 HCCL_EXEC_TIMEOUT=120 ASCEND_GLOBAL_LOG_LEVEL=2
export ASCEND_PROCESS_LOG_PATH="""+shlex.quote(str(folder/"plog"))+"""
exec """+shlex.quote(str(binary))+""" "$@"
"""
wrapper.write_text(wrapper_source)
wrapper.chmod(0o700)
p=node_call(hosts[1],"mkdir -m 700 "+shlex.quote(str(folder))+" && cat > "+shlex.quote(str(wrapper))+" && chmod 700 "+shlex.quote(str(wrapper)),wrapper_source.encode())
assert p.returncode==0
check=node_call(hosts[1],"sha256sum "+shlex.quote(str(binary)))
assert check.returncode==0 and check.stdout.decode().split()[0]==sha
env={k:v for k,v in os.environ.items() if not k.startswith("HCCL_")}
env["PATH"]="/usr/local/mpich-4.1.3/bin:"+env.get("PATH","")
env["LD_LIBRARY_PATH"]="/usr/local/mpich-4.1.3/lib:"+env.get("LD_LIBRARY_PATH","")
command=["/usr/local/mpich-4.1.3/bin/mpirun","-launcher","ssh","-hosts",",".join(hosts),"-ppn","8","-n","16",str(wrapper),
         "-p","8","-b","67108864","-e","67108864","-d","int32","-a","aicpu_ts","-t","0","-w","30","-n","100","-c","1"]
(folder/"command.json").write_text(json.dumps(command,indent=2)+"\n")
reason=""
with (folder/"controller.log").open("wb") as log:
    p=subprocess.Popen(command,cwd=folder,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
    deadline=time.monotonic()+240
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
valid=valid and bool(re.search(r'iters is 100, warmup_iters is 30',text)) and len(rows)==1 and rows[0][0]=="67108864" and rows[0][2]=="success"
states=occupancy()
summary={"stage":"passed" if valid else "interrupted" if reason else "failed","exit":p.returncode,"reason":reason,
         "result_dir":str(folder),"rank_bytes":67108864,"peer_bytes":4194304,"global_bytes":1073741824,
         "accelerator":"aicpu_ts","rank_count":16,"warmup":30,"iterations":100,
         "acl_event_average_us":float(rows[0][1]) if valid else None,"official_check":rows[0][2] if valid else None,
         "occupancy_after":states}
if not valid:
    summary["diagnostic"]=[l[:220] for l in text.splitlines() if re.search(r'error|fail|invalid|unsupported|abort|exception',l,re.I)][-12:]
(folder/"summary.json").write_text(json.dumps(summary,indent=2)+"\n")
if valid:previous.write_text(json.dumps(summary,indent=2)+"\n")
print(json.dumps(summary,separators=(",",":")))
'''
cmd=ssh+["root@"+hosts[0],"source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 && python3 -"]
run=subprocess.run(cmd,input=remote.encode(),capture_output=True,timeout=600)
(workspace/"output.log").write_bytes(run.stdout+run.stderr)
if run.returncode==0:
    print(run.stdout.decode().strip())
else:
    print(json.dumps({"stage":"remote_failed","exit":run.returncode,"error_types":[v for v in ("Traceback","AssertionError","TimeoutExpired","BlockingIOError") if v.encode() in run.stderr]}))

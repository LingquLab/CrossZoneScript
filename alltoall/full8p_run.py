"""Validate a pinned native Full installation on eight idle A5 devices."""
import argparse
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile

parser=argparse.ArgumentParser()
parser.add_argument("--args-file",type=Path,required=True)
args=json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
root=args["root"]
revision=args["revision"]
assert re.fullmatch(r"/.*/tilexr-full-8p\.[A-Za-z0-9]+",root)
assert re.fullmatch(r"[a-f0-9]{40}",revision)
key=Path(args["key"])
assert key.is_file()
ssh=[shutil.which("ssh"),"-T","-o","BatchMode=yes","-o","StrictHostKeyChecking=no",
     "-o","ConnectTimeout=12","-o","ServerAliveInterval=15","-i",str(key),
     "-p",str(args["port"]),args["user"]+"@"+args["host"]]
workspace=Path(tempfile.mkdtemp(prefix="full8p-run-",dir=Path.cwd())).resolve()
remote=r'''
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

root=Path(sys.argv[1])
revision=sys.argv[2]
resume=sys.argv[3]=="resume"
manifest=json.loads((root/"manifest.json").read_text())
assert manifest["revision"]==revision and manifest["profiling"] is False
install=root/"install-off"
for name, sha in manifest["files"].items():
    paths=list(install.rglob(name))
    assert len(paths)==1 and hashlib.sha256(paths[0].read_bytes()).hexdigest()==sha
lib=next(install.rglob("libtilexr-collectives.so")).parent
env=dict(os.environ,TILEXR_ENABLE_UDMA="1",TILEXR_ENABLE_CREDIT_IPC="1",
         TILEXR_ENABLE_SDMA="1",TILEXR_UDMA_SHARED_QP_COUNT="39",
         TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT="16",
         TILEXR_UDMA_ROOTINFO_PATH="/etc/hccl_rootinfo.json",
         ASCEND_RT_VISIBLE_DEVICES="0,1,2,3,4,5,6,7",ASCEND_GLOBAL_LOG_LEVEL="2")
env["LD_LIBRARY_PATH"]=":".join([str(lib),"/usr/local/Ascend/driver/lib64/driver",
    "/usr/local/Ascend/driver/lib64/common","/usr/local/Ascend/driver/lib64",
    env.get("LD_LIBRARY_PATH","")])
for name in ("TILEXR_KERNEL_VARIANT","TILEXR_PROFILING_OUTPUT_DIR"):
    env.pop(name,None)
case=install/"share/tilexr-unitest/cases/alltoall_full_8p_512b_peer_npu.json"
assert case.is_file() and Path(env["TILEXR_UDMA_ROOTINFO_PATH"]).is_file()
result_dir=root/"native-full-validation"
result_dir.mkdir(exist_ok=resume)
state={"revision":revision,"root":str(root),"kernel_sha256":manifest["files"]["tilexr_alltoall_urma_jetty_peers_full_kernel.o"],"cases":{}}
if resume:
    previous=json.loads((result_dir/"summary.json").read_text())
    assert previous["revision"]==revision and previous["kernel_sha256"]==state["kernel_sha256"]
    assert previous["stage"]=="occupancy_blocked"
    assert previous["cases"]["single"]["status"]=="passed"
    assert previous["cases"]["single"]["last_validated_ranks"]==8
    assert previous["cases"]["single"]["released_ranks"]==8
    assert not (result_dir/"correctness").exists()
    state["cases"]["single"]=previous["cases"]["single"]
def probe(device):
    p=subprocess.run(["npu-smi","info","-t","proc-mem","-i",str(device)],capture_output=True,text=True,timeout=10)
    if p.returncode!=0:
        return None
    if re.search(r"Process id\s*:",p.stdout):
        return False
    if re.search(r"NPU ID\s*:\s*"+str(device)+r"(?:\s|$)",p.stdout):
        return True
    return None
def idle():
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        values=list(pool.map(probe,range(8)))
    return [i for i,v in enumerate(values) if v is True], [i for i,v in enumerate(values) if v is None]
def wait_idle():
    deadline=time.monotonic()+120
    consecutive=0
    while time.monotonic()<deadline:
        ready,unknown=idle()
        if unknown:
            return False,ready,unknown
        consecutive=consecutive+1 if len(ready)==8 else 0
        if consecutive==2:
            return True,ready,unknown
        time.sleep(5)
    return False,ready,unknown
def summarize(folder,rc):
    report_path=folder/"unitest/result.json"
    summary={"exit":rc,"status":"no_report"}
    if report_path.is_file():
        doc=json.loads(report_path.read_text())
        summary.update(status=doc.get("status"),last_passed_checkpoint=doc.get("last_passed_checkpoint"),
                       checkpoint_count=len(doc.get("checkpoints",[])),failure_domain=doc.get("failure_domain"),
                       operator_status=doc.get("operator_result",{}).get("status"))
        init=doc.get("phases",{}).get("init",{})
        release=doc.get("phases",{}).get("release",{})
        summary["initialized_ranks"]=sum(row.get("status")=="passed" for row in init.values())
        summary["released_ranks"]=sum(row.get("status")=="passed" for row in release.values())
        checks=doc.get("checkpoints",[])
        if checks:
            summary["last_validated_ranks"]=sum(row.get("status")=="passed" for row in checks[-1].get("validate",{}).values())
        summary["case_variant"]=doc.get("case",{}).get("variant")
    patterns=("TileXR Full","NOT_SUPPORT","not supported","ACL","kernel launch","UDMA","SDMA","mismatch","timeout","failed","error")
    excerpts=[]
    for log in [folder/"controller.log",*sorted((folder/"unitest").glob("rank-*.log"))]:
        if log.is_file():
            lines=log.read_text(errors="replace").splitlines()
            for line in reversed(lines):
                if any(p.lower() in line.lower() for p in patterns) and len(line)<500:
                    excerpts.append(line)
                    break
    if summary["status"]!="passed":
        summary["diagnostic"]=excerpts[:5]
    return summary
for mode,iterations in (("single",1),("correctness",100)):
    if resume and mode=="single":
        continue
    ok,ready,unknown=wait_idle()
    if not ok:
        state.update(stage="occupancy_blocked",idle=ready,indeterminate=unknown)
        break
    folder=result_dir/mode
    folder.mkdir()
    command=[str(install/"bin/tilexr-unitest"),"--case",str(case),"--devices","0,1,2,3,4,5,6,7",
             "--target","npu","--mode",mode,"--no-profiling","--init-timeout","90","--timeout","90",
             "--exit-timeout","90","--output-dir",str(folder/"unitest")]
    if mode=="correctness":
        command+=["--iterations",str(iterations),"--check-schedule","every_iteration"]
    with (folder/"controller.log").open("wb") as log:
        p=subprocess.run(["timeout","--signal=INT","--kill-after=30","420",*command],env=dict(env,ASCEND_PROCESS_LOG_PATH=str(folder/"plog")),cwd=folder,stdout=log,stderr=subprocess.STDOUT)
    summary=summarize(folder,p.returncode)
    state["cases"][mode]=summary
    if p.returncode!=0 or summary.get("status")!="passed" or summary.get("last_passed_checkpoint")!=iterations or summary.get("last_validated_ranks")!=8 or summary.get("released_ranks")!=8:
        state["stage"]="run_failed"
        break
else:
    state["stage"]="passed"
ready,unknown=idle()
state.update(idle_after=ready,indeterminate_after=unknown)
(result_dir/"summary.json").write_text(json.dumps(state,indent=2)+"\n")
print(json.dumps(state,separators=(",",":")))
'''
command="source /usr/local/Ascend/ascend-toolkit/set_env.sh && "+shlex.join(["python3","-",root,revision,"resume" if args.get("resume") else "fresh"])
result=subprocess.run([*ssh,command],input=remote.encode(),capture_output=True,timeout=1300)
(workspace/"run-output.log").write_bytes(result.stdout+result.stderr)
if result.returncode==0:
    state=json.loads(result.stdout.decode("utf-8").splitlines()[-1])
else:
    state={"revision":revision,"root":root,"stage":"remote_execution_failed","ssh_exit":result.returncode}
(workspace/"receipt.json").write_text(json.dumps(state,indent=2),encoding="utf-8")
print(json.dumps(state,separators=(",",":")))

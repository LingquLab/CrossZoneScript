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
workspace=Path(tempfile.mkdtemp(prefix="full8p-perf-",dir=Path.cwd())).resolve()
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
import tempfile
import statistics
import collections

root=Path(sys.argv[1])
revision=sys.argv[2]
sizes=[int(value) for value in sys.argv[3].split(",")]
assert sizes and all(size in (512,16384,131072,524288,2097152) for size in sizes)
mode=sys.argv[4]
assert mode in ("perf","profile")

manifest=json.loads((root/("manifest-on.json" if mode=="profile" else "manifest.json")).read_text())
assert manifest["revision"]==revision and manifest["profiling"] == (mode=="profile")
install=root/("install-on" if mode=="profile" else "install-off")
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
result_dir=Path(tempfile.mkdtemp(prefix="native-full-"+mode+"-",dir=root))
state={"revision":revision,"root":str(root),"result_dir":str(result_dir),"mode":mode,
       "kernel_sha256":manifest["files"]["tilexr_alltoall_urma_jetty_peers_full_kernel.o"],"cases":{}}
if mode=="profile":
    env["PYTHONPATH"]=str(root/"source/tools/profiling/python")+":"+env.get("PYTHONPATH","")
    sys.path.insert(0,str(root/"source/tools/profiling/python"))
    from tilexr_profiling.records import parse_record_bytes
    options=result_dir/"internal-options.json"
    options.write_text(json.dumps({"cycles_per_us":1000,"clock_basis":"nominal 1GHz per prior public_fp8 profiling, uncalibrated trace","max_workspace_bytes":67108864}))

assert json.loads((root/"native-full-validation/summary.json").read_text())["stage"]=="passed"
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
pairs={"kernel_total":(1,2),"send_all":(10,11),"local_completion":(12,13),
       "receive_and_copyout":(20,21),"send_batch":(40,41),"prefill_load":(60,61),
       "wqe_patch":(62,63),"sq_publish":(64,65),"progress_notify":(66,67),
       "cq_wait":(68,69),"sdma_prewarm":(70,71),"sdma_copy":(72,73)}

def profile_summary(output):
    paths=sorted(output.rglob("*.records.bin"))
    ids=set()
    counts=collections.Counter()
    values=collections.defaultdict(list)
    rank_max=[]
    complete=dropped=overflow=0
    for path in paths:
        parsed=parse_record_bytes(path.read_bytes(),str(path))
        ids.add(str(parsed.capture_id))
        assert len(parsed.streams)==31
        totals=[]
        for stream in parsed.streams:
            complete+=int(stream.complete)
            dropped+=stream.dropped_count
            overflow+=int(stream.overflow)
            active_sender=any(r.event_id==60 for r in stream.records)
            for item in stream.records:
                counts[item.event_id]+=1
            for name,(begin,end) in pairs.items():
                pending=None
                duration=0
                observations=0
                for record in stream.records:
                    if record.event_id==begin:
                        assert pending is None
                        pending=record.timestamp
                    elif record.event_id==end:
                        assert pending is not None and record.timestamp>=pending
                        duration+=record.timestamp-pending
                        observations+=1
                        pending=None
                assert pending is None
                if observations:
                    if name=="kernel_total": totals.append(duration)
                    if name in ("send_all","local_completion") and not active_sender: continue
                    values[name].append(duration)
        rank_max.append(max(totals))
    assert len(paths)==8 and len(ids)==1 and complete==248 and dropped==0 and overflow==0
    assert all(counts[b]==counts[e] and counts[b]>0 for b,e in pairs.values())
    assert len(list(output.rglob("analysis.json")))==1 and len(list(output.rglob("perfetto_trace.json")))==1
    return {"record_files":len(paths),"streams":complete,"dropped":dropped,"overflow":overflow,
        "max_kernel_cycles":max(rank_max),"rank_max_kernel_cycles":rank_max,
        "stages":{name:{"lanes":len(v),"median_cycles":statistics.median(v),"max_cycles":max(v)}
                  for name,v in values.items()},"stage_events":{name:counts[b] for name,(b,e) in pairs.items()}}

for peer_bytes in sizes:
    repeats=1 if mode=="perf" else 3
    runs=[]
    for repeat in range(repeats):
        ok,ready,unknown=wait_idle()
        if not ok:
            state.update(stage="occupancy_blocked",idle=ready,indeterminate=unknown,next_peer_bytes=peer_bytes,next_repeat=repeat)
            break
        folder=result_dir/(str(peer_bytes)+"-"+str(repeat))
        folder.mkdir()
        case_data=json.loads(case.read_text())
        case_data["id"]="alltoall_full_8p_"+str(peer_bytes)+"b_peer"
        case_data["elements_per_peer"]=peer_bytes//4
        case_path=folder/"case.json"
        case_path.write_text(json.dumps(case_data,indent=2)+"\n")
        command=[str(install/"bin/tilexr-unitest"),"--case",str(case_path),"--devices","0,1,2,3,4,5,6,7",
                 "--target","npu","--mode","perf" if mode=="perf" else "single","--init-timeout","90","--timeout","120",
                 "--exit-timeout","90","--output-dir",str(folder/"unitest")]
        if mode=="perf":
            command+=["--warmup","30","--iterations","100","--batches","5","--no-profiling"]
        else:
            command+=["--profiling","--profiling-tool","internal","--profiling-options-file",str(options)]
        started=time.monotonic()
        with (folder/"controller.log").open("wb") as log:
            p=subprocess.run(["timeout","--signal=INT","--kill-after=30","900",*command],
                env=dict(env,ASCEND_PROCESS_LOG_PATH=str(folder/"plog")),cwd=folder,stdout=log,stderr=subprocess.STDOUT)
        summary=summarize(folder,p.returncode)
        summary.update(peer_bytes=peer_bytes,rank_bytes=peer_bytes*8,wall_seconds=round(time.monotonic()-started,2))
        if p.returncode==0 and summary.get("status")=="passed" and summary.get("released_ranks")==8:
            report=json.loads((folder/"unitest/result.json").read_text())
            if mode=="perf":
                measurement=report["measurement"]
                assert measurement["method"]=="host_batch" and (measurement["warmup"],measurement["iterations"],measurement["batches"])==(30,100,5)
                summary["rank_median_us"]=measurement["rank_median_batch_average_us"]["median"]
                summary["max_rank_median_us"]=measurement["maximum_rank_batch_average_us"]["summary"]["median_us"]
                summary["max_rank_range_us"]=[measurement["maximum_rank_batch_average_us"]["summary"][k] for k in ("min_us","max_us")]
            else:
                try:
                    summary.update(profile_summary(folder/"unitest"))
                except (AssertionError,ValueError,OSError) as error:
                    summary["status"]="profiling_audit_failed"
                    summary["audit_error"]=type(error).__name__
        if summary["status"]!="passed":
            detail=[]
            for log in sorted((folder/"unitest").glob("rank-*.log")):
                if log.is_file():
                    detail.extend(l[:600] for l in log.read_text(errors="replace").splitlines() if "TileXR Full" in l and any(x in l for x in ("failure","token count","GM token")))
            summary["full_diagnostic"]=detail[:16]
        runs.append(summary)
        state["cases"][str(peer_bytes)]=runs
        (result_dir/"summary.json").write_text(json.dumps(state,indent=2)+"\n")
        if p.returncode!=0 or summary.get("status")!="passed" or summary.get("released_ranks")!=8:
            state["stage"]="run_failed"
            break
    if state.get("stage") in ("run_failed","occupancy_blocked"): break
else:
    state["stage"]="passed"
ready,unknown=idle()
state.update(idle_after=ready,indeterminate_after=unknown)
(result_dir/"summary.json").write_text(json.dumps(state,indent=2)+"\n")
if mode=="profile":
    for size,runs in state["cases"].items():
        if all(r.get("status")=="passed" for r in runs):
            state["cases"][size]={"captures":len(runs),"max_kernel_cycles":[r["max_kernel_cycles"] for r in runs],
                "record_files":sum(r["record_files"] for r in runs),"streams":sum(r["streams"] for r in runs),
                "dropped":sum(r["dropped"] for r in runs),"overflow":sum(r["overflow"] for r in runs),
                "stages":{name:[statistics.median(r["stages"][name]["median_cycles"] for r in runs),
                                statistics.median(r["stages"][name]["max_cycles"] for r in runs)] for name in pairs}}
print(json.dumps(state,separators=(",",":")))
'''
command="source /usr/local/Ascend/ascend-toolkit/set_env.sh && "+shlex.join(["python3","-",root,revision,",".join(str(size) for size in args["peer_bytes"]),args["mode"]])
result=subprocess.run([*ssh,command],input=remote.encode(),capture_output=True,timeout=4500)
(workspace/"run-output.log").write_bytes(result.stdout+result.stderr)
if result.returncode==0:
    state=json.loads(result.stdout.decode("utf-8").splitlines()[-1])
else:
    state={"revision":revision,"root":root,"stage":"remote_execution_failed","ssh_exit":result.returncode}
(workspace/"receipt.json").write_text(json.dumps(state,indent=2),encoding="utf-8")
print(json.dumps(state,separators=(",",":")))

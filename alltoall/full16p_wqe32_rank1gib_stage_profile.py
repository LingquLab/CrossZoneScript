"""16P Full AllToAll 四次内部采集，保留原始周期。"""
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
roots=(Path("/root/tilexr-full-8p.oxwKShsm"),Path("/root/tilexr-full-8p.q0JSY3MN"))
revision="4aaaf22ae0156576519c171206d64abf874bacde"
kernel_sha="0cd18c3774cc932b577e413b5a88dd4cb5ecb4bb821d665e1b697877fc69488a"
lock=(root/"run.lock").open("a")
fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
assert json.loads((root/"qualification.json").read_text())["stage"]=="passed"
out=root/"full16p-wqe32-rank1gib-profile"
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
    except OSError: foreign+=1
print(json.dumps({'valid':p.returncode==0 and present==set(range(8)),'idle':len(idle),'owners':len(owners),'foreign':foreign}))
"""

def occupancy():
    def probe(node):
        command="python3 - "+shlex.quote(str(roots[hosts.index(node)]/"install-on-profile4/libexec/tilexr-unitest/tilexr_unitest_worker"))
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
    prefix=roots[i]/"install-on-profile4"
    verify_code="""import json,hashlib,sys,os,shutil
from pathlib import Path
root=Path(sys.argv[1])
m=json.loads((root/'manifest-on.json').read_text())
assert m['revision']==sys.argv[2] and m['profiling'] is True
for name,sha in m['files'].items():
    paths=list((root/'install-on').rglob(name))
    assert len(paths)==1 and hashlib.sha256(paths[0].read_bytes()).hexdigest()==sha
assert m['files']['tilexr_alltoall_urma_jetty_peers_full_kernel.o']==sys.argv[3]
dest=root/'install-on-profile4'
if not dest.exists():
    shutil.copytree(root/'install-on',dest,symlinks=True)
    file=dest/'share/tilexr-unitest/controller/profiling.py'
    text=file.read_text()
    begin=text.index('        if options["mode"] != "single"')
    end=text.index('        return',begin)
    replacement = chr(10).join([
        '        if options["mode"] != "correctness" or options["iterations"] != 4 or options["profiling"]["selection"]["kind"] != "all":',
        '            raise ValueError("diagnostic capture requires four correctness iterations")',
        '        if options["profiling"]["options"]["max_workspace_bytes"] < 64 * 1024 * 1024:',
        '            raise ValueError("capture workspace too small")',
        '        for iteration in range(1, 5):',
        '            capture_id = bytearray.fromhex(options["profiling"]["capture_seed"])',
        '            capture_id[15] ^= iteration',
        '            capture_id[6] = (capture_id[6] & 15) | 64',
        '            capture_id[8] = (capture_id[8] & 63) | 128',
        '            yield dict(magic=iteration, batch=0, iteration=iteration, operator="alltoall",',
        '                       capture_uuid=str(uuid.UUID(bytes=bytes(capture_id))))',
        '',
    ])
    file.write_text(text[:begin]+replacement+text[end:])
    compile(file.read_text(),str(file),'exec')
for name,sha in m['files'].items():
    paths=list(dest.rglob(name))
    assert len(paths)==1 and hashlib.sha256(paths[0].read_bytes()).hexdigest()==sha
print(json.dumps({'library_dirs':[d for d in os.environ.get('LD_LIBRARY_PATH','').split(':') if d.startswith('/') and 'devlib' not in Path(d).parts and Path(d).is_dir()]}))"""
    verify_command="source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 && "+shlex.join(["python3","-",str(roots[i]),revision,kernel_sha])
    checked=node_call(node,verify_command,verify_code.encode(),45)
    assert checked.returncode==0
    library_dirs=json.loads(checked.stdout.decode().splitlines()[-1])["library_dirs"]
    validated=node_call(node,"sha256sum "+shlex.quote(str(rootinfos[i])))
    assert validated.returncode==0 and validated.stdout.decode().split()[0]==rootinfo_hashes[i]
    env_script=roots[i]/"full16p-wqe32-rank1gib-profile-env.sh"
    remote_output=roots[i]/"full16p-results"
    shell="""#!/bin/bash
set -eo pipefail
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export TILEXR_ENABLE_UDMA=1 TILEXR_ENABLE_CREDIT_IPC=1 TILEXR_ENABLE_SDMA=1
export TILEXR_UDMA_SHARED_QP_COUNT=39 TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT=16
export TILEXR_UDMA_ROOTINFO_PATH="""+shlex.quote(str(rootinfos[i]))+"""
export PYTHONPATH="""+shlex.quote(str(roots[i]/"source/tools/profiling/python"))+""":$PYTHONPATH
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
case_template=json.loads((roots[0]/"install-on-profile4/share/tilexr-unitest/cases/alltoall_full_16p_1gib_total_npu.json").read_text())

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
        invocations=report["tool_result"]["hosts"]["node"+str(i)]["invocations"]
        requests=[(item["rank"],item["raw_output_dir"]) for item in invocations]
        assert sorted(r for r,_ in requests)==list(range(i*8,(i+1)*8))
        result=node_call(node,"python3 -c "+shlex.quote(parser_code),json.dumps(requests).encode(),45)
        assert result.returncode==0
        ranks.update(json.loads(result.stdout.decode().splitlines()[-1]))
    assert set(ranks)==set(map(str,range(16)))
    (folder/"device-times.json").write_text(json.dumps(ranks,indent=2)+"\n")
    if any(row["count"]!=100 for row in ranks.values()):
        return {"status":"profile_incomplete","rank_sample_counts":{k:v["count"] for k,v in ranks.items()}}
    means=[r["mean_us"] for r in ranks.values()]
    return {"status":"passed","rank0_us":ranks["0"]["mean_us"],"max_rank_us":max(means),"min_rank_us":min(means),"rank_means_us":means,"samples_per_rank":100}

def run_point(label,peer_bytes,mode):
    if state.get(label,{}).get("status")=="passed":
        return True
    ready,occupancy_before=wait_idle()
    if not ready:
        return False
    folder=out/(label+"-"+uuid.uuid4().hex[:8])
    folder.mkdir(mode=0o700)
    case=dict(case_template,id="alltoall_full_16p_"+str(peer_bytes)+"b_peer",elements_per_peer=peer_bytes//4)
    case_path=folder/"case.json"
    case_path.write_text(json.dumps(case,indent=2)+"\n")
    with socket.socket() as probe:
        probe.bind((hosts[0],0))
        port=probe.getsockname()[1]
    command=[str(roots[0]/"install-on-profile4/bin/tilexr-unitest"),"--case",str(case_path),"--inventory",str(inventory),"--cluster","full16p",
             "--placement",str(placement_path),"--comm-id",hosts[0]+":"+str(port),"--target","npu","--mode",mode,
             "--init-timeout","180","--timeout","240","--exit-timeout","120","--output-dir",str(folder/"controller")]
    options=folder/"internal-options.json"
    options.write_text(json.dumps({"cycles_per_us":1000,"clock_basis":"nominal mapping scale; comparative analysis uses raw cycle counts","max_workspace_bytes":67108864}))
    command+=["--iterations","4","--check-schedule","every_iteration","--profiling","--profiling-tool","internal","--profiling-options-file",str(options)]
    (folder/"command.json").write_text(json.dumps(command,indent=2)+"\n")
    reason=""
    with (folder/"controller.log").open("wb") as log:
        process=subprocess.Popen(command,cwd=folder,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        deadline=time.monotonic()+900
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
            assert len(report["phases"]["release"])==16 and all(v["status"]=="passed" for v in report["phases"]["release"].values())
            assert all(len(c["validate"])==16 and all(v["status"]=="passed" for v in c["validate"].values()) for c in report["checkpoints"])
            if mode=="correctness":assert report["last_passed_checkpoint"]==4
            if mode=="perf":
                m=report["measurement"]
                assert (m["warmup"],m["iterations"],m["batches"])==(30,100,1)
                assert len(report["host_batches"][0]["validate"])==16 and all(v["status"]=="passed" for v in report["host_batches"][0]["validate"].values())
                row.update(parse_perf(report,folder))
            else:row.update(status="passed",validated_ranks=16,checkpoints=len(report["checkpoints"]))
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
points=[("internal-4",67108864,"correctness")]
for label,bytes_,mode in points:
    if not run_point(label,bytes_,mode):
        status="waiting_for_idle" if label not in state else state[label]["status"]
        break
profile_parser = '\nimport json,statistics,sys\nfrom pathlib import Path\nsys.path.insert(0,sys.argv[2])\nfrom tilexr_profiling.records import parse_record_bytes\nroot=Path(sys.argv[1])\npairs={"kernel_total":(1,2),"send_all":(10,11),"local_completion":(12,13),"receive_and_copyout":(20,21),"send_batch":(40,41),"prefill_load":(60,61),"wqe_patch":(62,63),"sq_publish":(64,65),"progress_notify":(66,67),"cq_wait":(68,69),"sdma_prewarm":(70,71),"sdma_copy":(72,73)}\ncaptures=[[] for _ in range(4)]\nfor path in sorted(root.glob("rank-*-captures.json")):\n    rows=json.loads(path.read_text())\n    assert len(rows)==4\n    for i,row in enumerate(rows):\n        rank=row["rank"]\n        assert row["magic"]==i+1\n        record=parse_record_bytes(Path(row["records_path"]).read_bytes(),row["records_path"])\n        assert str(record.capture_id)==row["capture_uuid"] and len(record.streams)==31\n        for stream in record.streams:\n            assert stream.complete and not stream.overflow and not stream.dropped_count\n            assert stream.id>>16==rank\n            lane=stream.id&65535\n            durations={}\n            counts={}\n            for name,(begin,end) in pairs.items():\n                pending=None\n                values=[]\n                for event in stream.records:\n                    if event.event_id==begin:\n                        assert pending is None\n                        pending=event.timestamp\n                    elif event.event_id==end:\n                        assert pending is not None and event.timestamp>=pending\n                        values.append(event.timestamp-pending)\n                        pending=None\n                assert pending is None\n                if values:\n                    durations[name]=sum(values)\n                    counts[name]=len(values)\n            assert counts["kernel_total"]==1\n            if lane>=23:\n                durations["receive_residual"]=durations.get("receive_and_copyout",0)-durations.get("sdma_prewarm",0)-durations.get("sdma_copy",0)\n            else:\n                durations["send_residual"]=durations.get("send_all",0)-sum(durations.get(n,0) for n in ("prefill_load","wqe_patch","sq_publish","progress_notify","cq_wait"))\n            captures[i].append({"rank":rank,"lane":lane,"durations":durations,"counts":counts})\ngroups=[(0,7),(7,23),(23,31)]\nsummary=[]\nfor i,lanes in enumerate(captures):\n    assert len(lanes)==248\n    critical=[]\n    for lo,hi in groups:\n        subset=[l for l in lanes if lo<=l["lane"]<hi]\n        active=max(subset,key=lambda l:l["durations"]["kernel_total"])\n        critical.append(active)\n    summary.append({"iteration":i+1,"critical":critical,"max_cycles":max(l["durations"]["kernel_total"] for l in lanes)})\n(root/"stage-cycles.json").write_text(json.dumps(captures,indent=2)+"\\n")\nprint(json.dumps(summary,separators=(",",":")))\n'
stage_summaries=[]
row=state.get("internal-4",{})
if row.get("remote_outputs"):
    for i,node in enumerate(hosts):
        output_path=row["remote_outputs"].get("node"+str(i))
        reply=node_call(node,shlex.join(["python3","-",output_path,str(roots[i]/"source/tools/profiling/python")]),profile_parser.encode(),60)
        if reply.returncode==0:
            stage_summaries.append({"node":i,"captures":json.loads(reply.stdout.decode().splitlines()[-1])})
        else:
            stage_summaries.append({"node":i,"parse_exit":reply.returncode})
summary={"stage_summaries":stage_summaries,"stage":status,"revision":revision,"kernel_sha256":kernel_sha,"rank_count":16,"peer_bytes":67108864,
         "rank_bytes":1073741824,"global_bytes":17179869184,"result_dir":str(out),"rootinfo_hashes":rootinfo_hashes,"results":state,"occupancy_after":occupancy()}
(out/"summary.json").write_text(json.dumps(summary,indent=2)+"\n")
for node in stage_summaries:
    if "captures" not in node:continue
    for capture in node["captures"]:
        for row in capture["critical"]:
            row.pop("counts",None)
    cold=node["captures"][0]
    warm=node["captures"][1:]
    node["cold_max_cycles"]=cold["max_cycles"]
    node["warm_max_cycles"]=[c["max_cycles"] for c in warm]
    node["warm_critical"]=[max((c["critical"][g] for c in warm),key=lambda r:r["durations"]["kernel_total"]) for g in range(3)]
    del node["captures"]
print(json.dumps(summary,separators=(",",":")))
'''
cmd=ssh+["root@"+hosts[0],"source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 && python3 -"]
run=subprocess.run(cmd,input=remote.encode(),capture_output=True,timeout=3000)
(workspace/"output.log").write_bytes(run.stdout+run.stderr)
if run.returncode==0:
    print(run.stdout.decode().strip())
else:
    print(json.dumps({"stage":"remote_failed","exit":run.returncode,"error_types":[v for v in ("Traceback","AssertionError","TimeoutExpired","BlockingIOError") if v.encode() in run.stderr]}))

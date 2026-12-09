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
import fcntl, hashlib, json, math, os, re, signal, statistics, subprocess, sys, time, uuid
from pathlib import Path
root=Path(sys.argv[1]).resolve()
work=root/"hccl-aicpu"
prep=json.loads((work/"preparation.json").read_text())
binary=Path(prep["binary"])
assert hashlib.sha256(binary.read_bytes()).hexdigest()==prep["binary_sha256"]=="533f2a43c1c37e5357731881effa10128d7fa331f4a443ae7228705bb515666d"
out=work/"results-1gib-global-hccl-msprof-v3"
out.mkdir(exist_ok=True)
state_file=out/"state.json"
state=json.loads(state_file.read_text()) if state_file.exists() else {}
lock=(work/"run.lock").open("a")
lock_deadline=time.monotonic()+1050
while True:
    try:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        break
    except BlockingIOError:
        if time.monotonic()>=lock_deadline:
            print(json.dumps({"stage":"waiting_for_previous_comparison","result_dir":str(out)}))
            raise SystemExit(0)
        time.sleep(5)
deadline=time.monotonic()+1600
polls=0
iterations=100
sizes=(16777216,)
revision="2591c7ad8d43a76bc18642301d21e658cdab7633"
manifest=json.loads((root/"manifest.json").read_text())
install=root/"install-off"
assert manifest["revision"]==revision and manifest["profiling"] is False
for name,sha in manifest["files"].items():
    paths=list(install.rglob(name))
    assert len(paths)==1 and hashlib.sha256(paths[0].read_bytes()).hexdigest()==sha
lib=next(install.rglob("libtilexr-collectives.so")).parent
case=install/"share/tilexr-unitest/cases/alltoall_full_8p_512b_peer_npu.json"
assert case.is_file()


def save():
    temporary = state_file.with_suffix('.tmp')
    temporary.write_text(json.dumps(state, indent=2) + '\n')
    temporary.replace(state_file)


def occupancy():
    global polls
    polls += 1
    result = subprocess.run(['npu-smi', 'info'], capture_output=True, text=True, timeout=12)
    present = {int(x) for x in re.findall(r'^\|\s*(\d+)\s*\|\s*Ascend950', result.stdout, re.M)}
    assert result.returncode == 0 and present == set(range(8)), 'Device visibility is unknown'
    idle = {int(x) for x in re.findall(r'No running processes found in NPU (\d+)\b', result.stdout)}
    owners = {int(pid) for _, pid in re.findall(r'^\|\s*(\d+)\s*\|\s*(\d+)\s*\|', result.stdout, re.M)}
    (out / 'occupancy-latest.log').write_text(result.stdout + result.stderr)
    return idle, owners


def task_processes():
    active = []
    prefixes = (str(binary),str(install/"bin/tilexr-unitest"),str(install/"bin/tilexr_unitest_worker"))
    for process in Path('/proc').iterdir():
        if not process.name.isdigit() or int(process.name) == os.getpid():
            continue
        try:
            argv = (process / 'cmdline').read_bytes().decode(errors='replace').split('\0')
            if any(argument.startswith(prefixes) for argument in argv):
                active.append(int(process.name))
        except OSError:
            pass
    return active


def descendants(pid):
    links = [tuple(map(int, row.split())) for row in
             subprocess.check_output(['ps', '-eo', 'pid=,ppid='], text=True, timeout=5).splitlines()]
    owned = {pid}
    while True:
        expanded = owned | {child for child, parent in links if parent in owned}
        if expanded == owned:
            return owned
        owned = expanded


def identity(pid):
    try:
        return Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def archive_interruption():
    assert not task_processes(), 'Task processes still exist'
    points = [(label, p) for label, p in state.items() if p['status'] == 'interrupted']
    assert len(points) == 1 and points[0][1]['reason'] == 'foreign_process_detected'
    label, point = points[0]
    archive = out / 'interrupted' / (label + '-' + uuid.uuid4().hex[:8])
    archive.mkdir(parents=True)
    (archive / 'point.json').write_text(json.dumps(point, indent=2) + '\n')
    (archive / 'state-before.json').write_text(json.dumps(state, indent=2) + '\n')
    (out / label).rename(archive / 'output')
    del state[label]
    save()
    return archive


def stop_own(process, owned):
    # 先通知本次控制器释放自己的 rank，再按保存的进程身份收尾。
    if process.poll() is None:
        process.send_signal(signal.SIGINT)
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
    for sig in (signal.SIGTERM, signal.SIGKILL):
        remaining = [pid for pid, token in owned.items() if token and identity(pid) == token]
        for pid in remaining:
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                pass
        if remaining:
            time.sleep(1)
    assert not task_processes(), 'Task-owned process cleanup is incomplete'


def environment(folder, engine):
    env = {k: v for k, v in os.environ.items() if not k.startswith("HCCL_")}
    env.update(ASCEND_RT_VISIBLE_DEVICES="0,1,2,3,4,5,6,7", ASCEND_GLOBAL_LOG_LEVEL="2",
               ASCEND_PROCESS_LOG_PATH=str(folder/"plog"), HCCL_CONNECT_TIMEOUT="120", HCCL_EXEC_TIMEOUT="120")
    env["LD_LIBRARY_PATH"] = ":".join(["/usr/local/openmpi/lib", "/usr/local/Ascend/driver/lib64/driver",
        "/usr/local/Ascend/driver/lib64/common", "/usr/local/Ascend/driver/lib64", env.get("LD_LIBRARY_PATH", "")])
    if engine=="full":
        env.update(TILEXR_ENABLE_UDMA="1",TILEXR_ENABLE_CREDIT_IPC="1",TILEXR_ENABLE_SDMA="1",
                   TILEXR_UDMA_SHARED_QP_COUNT="39",TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT="16",
                   TILEXR_UDMA_ROOTINFO_PATH="/etc/hccl_rootinfo.json")
        env["LD_LIBRARY_PATH"]=str(lib)+":"+env["LD_LIBRARY_PATH"]
        for key in ("TILEXR_KERNEL_VARIANT","TILEXR_PROFILING_OUTPUT_DIR"):
            env.pop(key,None)
    return env


def command_for(engine, peer_bytes, folder):
    if engine=="full":
        data=json.loads(case.read_text())
        data.update(id="alltoall_full_8p_1gib_global",elements_per_peer=peer_bytes//4)
        case_path=folder/"case.json"
        case_path.write_text(json.dumps(data,indent=2)+"\n")
        return [str(install/"bin/tilexr-unitest"),"--case",str(case_path),"--devices","0,1,2,3,4,5,6,7",
                "--target","npu","--mode","perf","--timing","host_batch","--warmup","30","--iterations","100",
                "--batches","1","--no-profiling","--init-timeout","240","--timeout","240","--exit-timeout","120",
                "--output-dir",str(folder/"unitest")]
    assert engine == "aicpu_ts"
    application = [str(Path("/usr/local/openmpi/bin/mpirun").resolve(strict=True)), "--oversubscribe", "--bind-to", "none", "-np", "8",
            str(binary), "-p", "8", "-b", str(peer_bytes*8), "-e", str(peer_bytes*8), "-d", "int32",
            "-a", "aicpu_ts", "-t", "0", "-w", "30", "-n", "100", "-c", "1"]
    import shlex
    (folder/"profile").mkdir()
    return ["msprof","--application="+shlex.join(application),"--output="+str(folder/"profile"),"--task-time=on","--aicpu=on","--hccl=on","--export=on"]


def parse_result(engine, peer_bytes, folder):
    if engine=="full":
        report=json.loads((folder/"unitest/result.json").read_text())
        measurement=report["measurement"]
        assert report["status"]=="passed" and report["operator_result"]["status"]=="passed"
        assert measurement["method"]=="host_batch"
        assert (measurement["warmup"],measurement["iterations"],measurement["batches"])==(30,100,1)
        assert set(measurement["per_rank"])==set(map(str,range(8)))
        assert all(v["status"]=="passed" for v in report["host_batches"][0]["validate"].values())
        assert len(report["host_batches"][0]["validate"])==8
        assert len(report["phases"]["release"])==8 and all(v["status"]=="passed" for v in report["phases"]["release"].values())
        rank_times={k:v["batch_average_summary"]["mean_us"] for k,v in measurement["per_rank"].items()}
        return {"rank0_us":rank_times["0"],"max_rank_us":max(rank_times.values()),"validated_ranks":8,"timing":"host_batch"}
    text = (folder / 'controller.log').read_text(errors='replace')
    assert re.search(r'iters is ' + str(iterations) + r', warmup_iters is 30', text)
    assert not re.search(r'hccl interface return err|hccl_op_base execute failed|check[^\n]*failed|error while loading', text, re.I)
    rows = re.findall(r'^\s*(\d+)\s*\|\s*([0-9.eE+-]+)\s*\|[^\n]*\|\s*(\w+)\s*$', text, re.M)
    assert len(rows) == 1 and int(rows[0][0]) == peer_bytes * 8 and rows[0][2] == 'success', 'Official HCCL result is not successful'
    import csv, collections
    inventory=[]
    for path in sorted((folder/"profile").rglob("*.csv")):
        if not any(word in path.name.lower() for word in ("task_time","op_summary","aicpu","hccl","communication")):
            continue
        with path.open(newline="",errors="replace") as stream:
            reader=csv.DictReader(stream)
            fields=reader.fieldnames or []
            names=collections.Counter()
            total=0
            for row in reader:
                total+=1
                key=tuple(str(row.get(k,""))[:100] for k in fields if ("name" in k.lower() or "type" in k.lower()) and "time" not in k.lower())
                if key: names[key]+=1
            inventory.append({"file":str(path.relative_to(folder)),"columns":fields,"rows":total,"top_names":[[list(k),v] for k,v in names.most_common(8)]})
    (folder/"profile-inventory.json").write_text(json.dumps(inventory,indent=2)+"\n")
    export_count=sum(1 for item in inventory if item["rows"]>0)
    assert export_count>0, "no exported device task tables"
    return {"rank0_us":float(rows[0][1]),"official_check":rows[0][2],"exported_tables":export_count,"profile_inventory":str(folder/"profile-inventory.json")}


def run_point(repeat, peer_bytes, engine):
    label = f'r{repeat}-p{peer_bytes}-{engine}'
    if label in state:
        assert state[label]['status'] == 'passed', 'Inspect and recover the interrupted point first'
        return True
    assert not task_processes(), 'Existing task processes prevent a new launch'
    consecutive = 0
    while time.monotonic() < deadline - 620:
        idle, _ = occupancy()
        consecutive = consecutive + 1 if idle == set(range(8)) else 0
        if consecutive == 2:
            break
        time.sleep(5)
    if consecutive != 2:
        return False
    folder = out / label
    assert not folder.exists(), 'Inspect unfinished output before resuming'
    folder.mkdir()
    command = command_for(engine, peer_bytes, folder)
    (folder / 'command.json').write_text(json.dumps(command, indent=2) + '\n')
    reason = ''
    started = time.monotonic()
    with (folder / 'controller.log').open('wb') as log:
        process = subprocess.Popen(command, cwd=folder, env=environment(folder, engine), stdout=log,
                                   stderr=subprocess.STDOUT, start_new_session=True)
        owned = {}
        try:
            while process.poll() is None:
                for pid in descendants(process.pid):
                    owned.setdefault(pid, identity(pid))
                _, owners = occupancy()
                for pid in descendants(process.pid):
                    owned.setdefault(pid, identity(pid))
                foreign = {pid for pid in owners - owned.keys() if Path(f'/proc/{pid}').exists()}
                if foreign:
                    (folder / 'foreign-processes.json').write_text(json.dumps({
                        'detected_pids': sorted(foreign), 'own_pids': sorted(owned),
                        'npu_process_pids': sorted(owners)}, indent=2) + '\n')
                    reason = 'foreign_process_detected'
                    break
                if time.monotonic() - started > 600:
                    reason = 'test_timeout'
                    break
                time.sleep(1)
        finally:
            stop_own(process, owned)
    if reason or process.returncode != 0:
        state[label] = {'status': 'interrupted' if reason == 'foreign_process_detected' else 'failed',
                        'reason': reason or 'nonzero_exit', 'exit': process.returncode,
                        'engine': engine, 'peer_bytes': peer_bytes, 'repeat': repeat}
        save()
        raise RuntimeError(label + ': ' + state[label]['reason'])
    try:
        result = parse_result(engine, peer_bytes, folder)
        assert math.isfinite(result['rank0_us']) and result['rank0_us'] > 0
    except Exception:
        state[label] = {'status': 'failed', 'reason': 'result_validation_failed', 'exit': 0,
                        'engine': engine, 'peer_bytes': peer_bytes, 'repeat': repeat}
        save()
        raise
    state[label] = dict(result, status='passed', exit=0, engine=engine, peer_bytes=peer_bytes,
                        repeat=repeat, warmup=30, iterations=iterations, batches=1)
    save()
    return True



status="complete"
error=""
peer_bytes=sizes[0]
try:
    interruptions=0
    if any(point.get("status")=="interrupted" for point in state.values()):
        archive_interruption()
    for repeat in range(1):
        engines=("aicpu_ts",)
        for engine in engines:
            while True:
                try:
                    completed=run_point(repeat,peer_bytes,engine)
                    break
                except RuntimeError:
                    label=f"r{repeat}-p{peer_bytes}-{engine}"
                    point=state.get(label,{})
                    if point.get("status")!="interrupted" or point.get("reason")!="foreign_process_detected":
                        raise
                    archive_interruption()
                    interruptions+=1
                    if interruptions>=8:
                        completed=False
                        break
            if not completed:
                status="waiting_for_idle"
                break
        if status!="complete": break
except Exception as exc:
    status="failed"
    error=type(exc).__name__+": "+str(exc)[:180]
rows={}
for engine in ("aicpu_ts",):
    samples=[state[f"r{i}-p{peer_bytes}-{engine}"] for i in range(3) if state.get(f"r{i}-p{peer_bytes}-{engine}",{}).get("status")=="passed"]
    values=[v["rank0_us"] for v in samples]
    rows[engine]={"samples_us":values,"median_us":statistics.median(values) if values else None}
    if engine=="full": rows[engine]["max_rank_us"]=[v["max_rank_us"] for v in samples]
idle_devices,_=occupancy()
result={"stage":status,"error":error,"revision":revision,"peer_bytes":peer_bytes,"rank_bytes":peer_bytes*8,"global_bytes":peer_bytes*64,"warmup":30,"iterations":100,"hccl_t":0,"profile":"msprof_task_time","binary_sha256":prep["binary_sha256"],"full_kernel_sha256":manifest["files"]["tilexr_alltoall_urma_jetty_peers_full_kernel.o"],"result_dir":str(out),"rows":rows,"profile_tables":[{"name":Path(item["file"]).name,"rows":item["rows"],"columns":item["columns"],"top_names":item["top_names"][:4]} for path in out.glob("r*-aicpu_ts/profile-inventory.json") for item in json.loads(path.read_text())[:8]],"passed":sum(p.get("status")=="passed" for p in state.values()),"failed_points":[[k,v.get("reason"),v.get("exit")] for k,v in state.items() if v.get("status")!="passed"],"idle":sorted(idle_devices),"active_task_count":len(task_processes())}
(out/"summary.json").write_text(json.dumps(result,indent=2)+"\n")
print(json.dumps(result,separators=(",",":")))
'''
command="source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 && "+shlex.join(["python3","-",root])
result=subprocess.run([*ssh,command],input=remote.encode(),capture_output=True,timeout=4500)
(workspace/"run-output.log").write_bytes(result.stdout+result.stderr)
if result.returncode==0:
    state=json.loads(result.stdout.decode("utf-8").splitlines()[-1])
else:
    state={"revision":revision,"root":root,"stage":"remote_execution_failed","ssh_exit":result.returncode}
(workspace/"receipt.json").write_text(json.dumps(state,indent=2),encoding="utf-8")
print(json.dumps(state,separators=(",",":")))

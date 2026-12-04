"""只读定位固定容器SetDevice失败，读取对应rank错误、设备映射及同PID有限plog。"""
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess

from docker_green import HOSTS, TARGET, Parser
from docker_urma_prepare_build import URMA_CANDIDATE

REMOTE = r'''
import io,json,os,re,stat,subprocess,sys,tarfile
from pathlib import Path
candidate="8b395cbbbc3ac57cb6d6cd8ab869338238e3efaa"
root=Path("/home/c00996840/ai/ArcVexa")
variant=sys.argv[1] if len(sys.argv)>1 else "smoke"
assert variant in ("smoke","urma-device-probe","urma-ummu-probe","urma-strace-probe")
data=root/"run/docker"/candidate[:12]
receipt=json.loads((root/".arcvexa/docker-validation"/candidate/(variant+".json")).read_text())
assert receipt["status"]=="failed" or (variant=="urma-strace-probe" and receipt["status"]=="passed" and receipt.get("diagnostic_complete") is True)
def clean(line):
    line=re.sub(r"https?://[^\s'\"<>]+","<download-url>",line)
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]","",line)[:400]
ranks=[]
pids=set()
for path in (list((data/"arcvexa").rglob("operator-rank-*.json"))[:4] if variant=="smoke" else []):
    item=json.loads(path.read_text())
    error=item.get("error","")
    pids.update(re.findall(r"PID:(\d+)",error))
    lines=error.splitlines()
    ranks.append(dict(rank=item["rank"],status=item["status"],cleanup=item["cleanup"],
        error_excerpt=[clean(line) for line in (lines[:1]+lines[-7:])]))
node_errors=[]
logs=list((data/"mc2-smoke").glob("*/*/node-0.log"))[:2] if variant=="smoke" else [Path(receipt["logs"])]
loader_paths=[]
for path in logs:
    assert path.resolve().is_relative_to(root.resolve())
    with path.open("rb") as stream:
        stream.seek(max(0,path.stat().st_size-(1048576 if variant=="urma-ummu-probe" else 131072)))
        lines=stream.read().decode(errors="replace").splitlines()
    if variant!="smoke": pids.update(re.findall(r"PID:\s*(\d+)","\n".join(lines)))
    selected=[line for line in lines if re.search(r"(?i)(Inner Error|\bEE\d+|permission|cgroup|errno|drv\w*.*fail|open.*fail|retCode|ret=|RuntimeError|ImportError|OSError|cannot open|not found|Error response|strace:|^E:|^Err:)",line) and not line.startswith("ARCVEXA_RESULT") and not line.startswith("Error response from daemon: No such container:")]
    node_errors.extend(clean(line) for line in selected[:8])
    if variant=="urma-ummu-probe":
        selected=[line for line in lines if re.search(r"liburma[-_](?:udma|ubagg)|/urma/urma",line) and re.search(r"trying file|file=|dynamically loaded|error:",line)]
        loader_paths.extend(clean(line) for line in selected[:8])
name="arc-vexa-docker-"+candidate[:12]+("-"+variant if variant!="smoke" else "")
p=subprocess.run(["docker","container","inspect",name],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
assert p.returncode in (0,1)
receipt_fields=("status","failed_stage","error_type","exit_code","devices_passed","added_urma_devices","owned_container_stopped","pre_test_occupancy","post_test_occupancy","provider_load_passed","added_library",
                "diagnostic_complete","diagnostic_tooling_installed_in_container","device_init_exit_code","device_init_passed","trace_file","trace_bytes","syscall_evidence")
saved={key:receipt[key] for key in receipt_fields if key in receipt}
if p.returncode:
    print(json.dumps(dict(read_only=True,container_started=False,npu_tests_run=False,saved_receipt=saved,
                         container_inspect_exit_code=p.returncode,specific_node_errors=node_errors[:8])))
    raise SystemExit(0)
container=json.loads(p.stdout)[0]
assert container["State"]["Status"]=="exited"
assert container["Image"]==receipt["image_id"]
config=container["HostConfig"]
urma_metadata=None
if variant in ("urma-device-probe","urma-ummu-probe"):
    providers=[]
    for path in (Path("/usr/lib64/urma/liburma-udma.so"),Path("/usr/lib64/urma/liburma_ubagg.so")):
        if not path.is_file(): continue
        dynamic=subprocess.run(["readelf","-d",str(path.resolve())],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20)
        linked=subprocess.run(["ldd",str(path.resolve())],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20)
        providers.append(dict(path=str(path),resolved=str(path.resolve()),
            needed=re.findall(r"\(NEEDED\).*?\[([^\]]+)\]",dynamic.stdout.decode(errors="replace")),
            ldd_exit_code=linked.returncode,ldd_lines=linked.stdout.decode(errors="replace").splitlines()[:16]))
    extracted=subprocess.run(["strings","/usr/lib64/liburma.so.0"],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20)
    strings=extracted.stdout.decode(errors="replace").splitlines()
    markers=[line for line in strings if (re.fullmatch(r"/[a-zA-Z0-9/_.-]+",line) and re.search(r"urma|ubcore|udma",line)) or re.fullmatch(r"URMA_[A-Z0-9_]+",line)]
    controls=[]
    for directory in ("/dev/ubcore","/sys/class/ubcore","/sys/class/uburma"):
        path=Path(directory)
        controls.append(dict(path=directory,exists=path.is_dir(),entries=sorted(item.name for item in path.iterdir())[:32] if path.is_dir() else []))
    urma_metadata=dict(providers=providers,library_search_markers=markers[:16],control_directories=controls)
devices=[]
for pattern in ("davinci*","devmm*","hisi*","svm*","ub*"):
    for path in sorted(Path("/dev").glob(pattern))[:24]:
        info=path.stat()
        devices.append(dict(path=str(path),character_device=stat.S_ISCHR(info.st_mode),directory=path.is_dir(),
                            major=os.major(info.st_rdev),minor=os.minor(info.st_rdev)))
archive=subprocess.run(["docker","cp",name+":/root/ascend/log/debug/plog","-"],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=45)
plog=dict(copy_exit_code=archive.returncode,rank_pids=sorted(pids),matching_files=[],first_error_context=[],last_errors=[])
if archive.returncode==0:
    plog["archive_bytes"]=len(archive.stdout)
    if len(archive.stdout)<=16*1024*1024:
        with tarfile.open(fileobj=io.BytesIO(archive.stdout),mode="r:*") as contents:
            for member in sorted(contents.getmembers(),key=lambda x:x.name):
                if not member.isfile() or member.size>2*1024*1024: continue
                if not any(re.search(r"(?:-|_)"+pid+r"(?:-|_|\.)",Path(member.name).name) for pid in pids): continue
                plog["matching_files"].append(Path(member.name).name)
                lines=contents.extractfile(member).read().decode(errors="replace").splitlines()
                for index,line in enumerate(lines):
                    if re.search(r"(?i)(\bERROR\b|\bERR\b|drv\w*.*fail|open.*fail)",line):
                        plog["first_error_context"].extend(clean(x) for x in lines[max(0,index-1):index+2])
                        break
                errors=[line for line in lines if re.search(r"(?i)(\bERROR\b|\bERR\b|drv\w*.*fail|open.*fail)",line)]
                plog["last_errors"].extend(clean(line) for line in errors[-4:])
                if len(plog["matching_files"])>=4: break
        plog["first_error_context"]=plog["first_error_context"][:8]
        plog["last_errors"]=plog["last_errors"][:8]
    else:
        plog["content_inspected"]=False
print(json.dumps(dict(read_only=True,container_started=False,npu_tests_run=False,rank_results=ranks,saved_receipt=saved,
    specific_node_errors=node_errors[:8],host_device_metadata=devices,container_devices=config.get("Devices",[]),
    privileged=config["Privileged"],security_options=config.get("SecurityOpt"),cap_add=config.get("CapAdd"),
    plog=plog,urma_metadata=urma_metadata,provider_loader_paths=loader_paths[:8])))
'''


def main(variant="smoke"):
    parser = Parser(description=__doc__)
    parser.add_argument("--args-file", type=Path, help="Bridge参数JSON，仅接受空对象；不启动容器或设备")
    args = parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding="utf-8")) == {}
    assert variant in ("smoke", "urma-device-probe", "urma-ummu-probe", "urma-strace-probe")
    base = Path.cwd()
    context = json.loads((base / "arcvexa-green-deploy-context.json").read_text(encoding="utf-8"))
    assert context["hosts"] == HOSTS and context["target"] == TARGET
    env = dict(os.environ)
    env["PATH"] = str(Path(context["ssh"]).parent) + os.pathsep + env.get("PATH", "")

    def inspect(host):
        with (base / ("green-docker-device-init-inspect-" + host + ".log")).open("wb") as log:
            p = subprocess.run([context["ssh"], "-i", context["private_key_path"], "-o", "IdentitiesOnly=yes",
                "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "StrictHostKeyChecking=accept-new",
                "root@" + host, "/usr/bin/python3.11 -B - " + variant], env=env, input=REMOTE.encode(),
                stdout=subprocess.PIPE, stderr=log, timeout=150)
            log.write(p.stdout)
        assert p.returncode == 0, "device_init_inspection_failed"
        return dict(host=host, **json.loads(p.stdout))

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        hosts = list(pool.map(inspect, HOSTS))
    report = dict(inspection_complete=True, candidate=URMA_CANDIDATE, read_only=True, hosts=hosts)
    (base / ("green-docker-" + variant + "-device-init-inspect-results.json")).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True))


if __name__ == "__main__":
    main()

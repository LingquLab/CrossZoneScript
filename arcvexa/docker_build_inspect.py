"""只读检查固定候选的失败构建记录、精简错误与候选Docker对象，不重跑构建。"""
import concurrent.futures
import json
import os
from pathlib import Path
import shlex
import subprocess

from docker_green import CANDIDATE, HOSTS, TARGET, Parser

REMOTE = r'''
import json, os, re, subprocess, sys
from pathlib import Path
candidate,phase=sys.argv[1:]
assert candidate in ("66a3aeacf28f77582518ca2080ff5757cbf286e3","3f8d777268d31261d92907b4a2d8fe9dd3073dfc","7cf2a2cd6155b8e15876fe82d288e33f53dccd97","8b395cbbbc3ac57cb6d6cd8ab869338238e3efaa")
assert phase in ("build","build_resume","smoke")
root=Path("/home/c00996840/ai/ArcVexa")
state=root/".arcvexa/docker-validation"/candidate
receipt=state/(phase+".json")
report=dict(read_only=True, build_repeated=False, npu_tests_run=False, candidate=candidate)
fields=("status","phase","candidate","failed_stage","error_type","exit_code","reason","image","image_id","image_built","logs",
        "runtime_revision_verified","cpu_cli_passed","installation_passed","api_import_passed","npu_smoke_passed","npu_tests_run",
        "owned_container_stopped","cleanup","pre_test_occupancy","post_test_occupancy","versions","urma_lib_dir","urma_library_mounts_verified")
saved=json.loads(receipt.read_text()) if receipt.is_file() else {}
report["saved_receipt"]={key:saved[key] for key in fields if key in saved}
log=root/"run/scripts"/("green-docker-"+phase+"-"+candidate[:12]+".log")
assert str(log)==saved.get("logs",str(log))
def clean(line):
    line=re.sub(r"https?://[^\s'\"<>]+", "<download-url>", line)
    line=re.sub(r"(?i)(password|token|secret|authorization)(\s*[:=]\s*)\S+",r"\1\2<redacted>",line)
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", line)[:320]
if log.is_file():
    with log.open("rb") as stream:
        stream.seek(max(0,log.stat().st_size-262144))
        lines=stream.read().decode("utf-8",errors="replace").splitlines()
    errors=[line for line in lines if re.search(r"(?i)(error|failed|fatal|exception|no such|denied|cannot|timed? out|timeout|no space|read.only file|^E:|^Err:)",line)]
    report["error_excerpt"]=[clean(line) for line in errors[-8:]]
    upstream=[]
    for index,line in enumerate(lines):
        if re.search(r"(?i)(^Err:|^W: Failed|^W: Some|certificate verification|could not resolve|403 Forbidden|502 Bad|not signed|does not have a Release)",line):
            upstream.extend(lines[index:index+2] if line.startswith("Err:") else [line])
    report["upstream_error_excerpt"]=[clean(line) for line in upstream[:8]]
    causes=[line for line in lines if re.search(r"(?i)(ERROR:|CondaHTTPError|curl: \(|libmamba.*error|No module named|not found|Unsatisfiable|invalid choice|HTTPError)",line)]
    report["primary_error_excerpt"]=[clean(line) for line in causes[:8]]
    progress=[line for line in lines if re.match(r"^(Step \d|#\d+ \[|\[CMD\])",line)]
    report["last_build_steps"]=[clean(line) for line in progress[-4:]]
    report["log_bytes"]=log.stat().st_size
    report["log_age_seconds"]=max(0,int(__import__("time").time()-log.stat().st_mtime))
processes=[]
for item in Path("/proc").iterdir():
    if not item.name.isdecimal(): continue
    try:
        command=(item/"cmdline").read_bytes().replace(b"\0",b" ").decode(errors="replace")
        identity=(item/"comm").read_text().strip()
    except FileNotFoundError: continue
    if str(root/".arcvexa/docker-src"/candidate) in command and identity in {"bash","docker","skopeo","python3","python3.11","buildkitd"}:
        processes.append(dict(pid=int(item.name),kind=identity))
report["candidate_processes"]=processes[:20]
image="arcvexa:npu-"+candidate[:12]
probe=subprocess.run(["docker","image","inspect","--format","{{json .Id}}",image],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
assert probe.returncode in (0,1)
report["candidate_image_id"]=json.loads(probe.stdout) if probe.returncode==0 else None
name="arc-vexa-docker-"+candidate[:12]
probe=subprocess.run(["docker","container","inspect","--format","{{json .State.Status}}",name],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
assert probe.returncode in (0,1)
report["candidate_container_state"]=json.loads(probe.stdout) if probe.returncode==0 else None
if phase=="smoke":
    report["workload_repeated"]=False
    report["npu_workload_started"]=False
    inventory=dict(version=1,defaults=dict(devices=[0,1],probe_timeout_seconds=15),
                   environments=[dict(name="docker-green-local",ssh="local")])
    checker=root/".arcvexa/packages/docker"/candidate[:12]/"unpacked/check_npu_status.py"
    probe=subprocess.run([sys.executable,str(checker),"-"],input=json.dumps(inventory).encode(),
                         stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
    assert probe.returncode in (0,1,3)
    measured=json.loads(probe.stdout)
    report["occupancy_check_exit_code"]=probe.returncode
    report["safe_to_use"]=measured["safe_to_use"]
    report["current_occupancy"]=[dict(id=item["id"],state=item["state"]) for item in measured["environments"][0]["devices"]]
    results=[]
    data_root=root/"run/docker"/candidate[:12]
    data=data_root/"mc2-smoke"
    if data_root.is_dir():
        for path in list(data_root.rglob("operator-rank-*.json"))[:8]:
            item=json.loads(path.read_text())
            record={key:item[key] for key in ("rank","status","cleanup") if key in item}
            if "error" in item: record["error"]=clean(str(item["error"]))
            results.append(record)
    report["rank_results"]=results
    summaries=[]
    if data.is_dir():
        for path in list(data.glob("*/summary.json"))[:3]:
            for item in json.loads(path.read_text())[:3]:
                record={key:item[key] for key in ("case","status","error") if key in item}
                if "error" in record: record["error"]=clean(str(record["error"]))
                nodes=[]
                for node in item.get("nodes",[])[:2]:
                    details={key:node[key] for key in ("rank","returncode","operator_cleanup","artifact_dir") if key in node}
                    if node.get("log"):
                        node_log=(path.parent/node["log"]).resolve()
                        assert node_log.is_relative_to(data_root.resolve())
                        if node_log.is_file():
                            with node_log.open("rb") as stream:
                                stream.seek(max(0,node_log.stat().st_size-65536))
                                tail=stream.read().decode(errors="replace").splitlines()
                            failures=[line for line in tail if re.search(r"(?i)(error|exception|failed|not found|no such|cannot|traceback)",line) and not line.startswith("ARCVEXA_RESULT")]
                            details["error_excerpt"]=[clean(line) for line in failures[-8:]]
                    nodes.append(details)
                record["nodes"]=nodes
                summaries.append(record)
    report["batch_summaries"]=summaries
print(json.dumps(report,ensure_ascii=True))
'''


def main(candidate=CANDIDATE, task_id=None, default_phase="build"):
    parser = Parser(description=__doc__)
    parser.add_argument("--args-file", type=Path, help="Bridge参数JSON，接受可选phase字段，与--phase对应")
    parser.add_argument("--phase", choices=("build", "build_resume", "smoke"), default=default_phase, help="检查阶段，默认" + default_phase)
    args = parser.parse_args()
    phase = args.phase
    if args.args_file:
        options = json.loads(args.args_file.read_text(encoding="utf-8"))
        assert isinstance(options, dict) and set(options) <= {"phase"}
        phase = options.get("phase", phase)
    assert phase in ("build", "build_resume", "smoke")
    base = Path.cwd()
    task = task_id or "green-arcvexa-docker-" + phase.replace("_", "-")
    execution = base / "runs" / task / "1/execution"
    receipt = json.loads((execution / "execution.json").read_text(encoding="utf-8"))
    assert receipt["status"] == "EXITED" and receipt["exit_code"] == 1
    saved = json.loads((execution / "stdout.log").read_text(encoding="utf-8"))
    assert saved["candidate"] == candidate and saved["phase"] == phase
    context = json.loads((base / "arcvexa-green-deploy-context.json").read_text(encoding="utf-8"))
    assert context["hosts"] == HOSTS and context["target"] == TARGET
    env = dict(os.environ)
    env["PATH"] = str(Path(context["ssh"]).parent) + os.pathsep + env.get("PATH", "")

    def inspect(host):
        log_path = base / ("green-docker-" + phase + "-inspect-" + host + ".log")
        command = "/usr/bin/python3.11 -B - " + " ".join(map(shlex.quote, [candidate, phase]))
        with log_path.open("wb") as log:
            process = subprocess.run([context["ssh"], "-i", context["private_key_path"], "-o", "IdentitiesOnly=yes",
                "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "StrictHostKeyChecking=accept-new",
                "root@" + host, command], env=env, input=REMOTE.encode(), stdout=subprocess.PIPE, stderr=log, timeout=120)
            log.write(process.stdout)
        assert process.returncode == 0, "remote_inspection_failed"
        return dict(host=host, ssh_exit_code=0, **json.loads(process.stdout))

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        hosts = list(pool.map(inspect, HOSTS))
    fields = ("status", "phase", "candidate", "failed_stage", "error_type", "exit_code", "logs_saved_locally")
    report = dict(inspection_complete=True, read_only=True, build_repeated=False,
                  previous={key: saved[key] for key in fields if key in saved},
                  driver_hosts=[{key: host[key] for key in ("host", *fields, "ssh_exit_code") if key in host}
                                for host in saved.get("hosts", [])], hosts=hosts)
    (base / ("green-docker-" + phase + "-inspect-results.json")).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

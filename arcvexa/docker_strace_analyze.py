"""只读分析18已保存的完整初始化跟踪；63仅读取诊断工具安装错误。"""
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess

from docker_green import HOSTS, TARGET, Parser
from docker_urma_prepare_build import URMA_CANDIDATE

REMOTE = r'''
import json,re,sys
from pathlib import Path
role=sys.argv[1]
assert role in ("trace","install")
root=Path("/home/c00996840/ai/ArcVexa")
candidate="8b395cbbbc3ac57cb6d6cd8ab869338238e3efaa"
receipt=json.loads((root/".arcvexa/docker-validation"/candidate/"urma-strace-probe.json").read_text())
report=dict(read_only=True,container_started=False,npu_tests_run=False,role=role)
if role=="trace":
    assert receipt["status"]=="passed" and receipt["diagnostic_complete"] and receipt["device_init_exit_code"]==1
    path=Path(receipt["trace_file"])
    assert path==root/"run/docker"/(candidate[:12]+"-urma-strace-probe")/"strace-device-0.log"
    assert path.stat().st_size<=32*1024*1024
    provider=[]
    missing=[]
    rejected=[]
    ioctl=[]
    opened=[]
    count=0
    seen=set()
    with path.open(errors="replace") as stream:
        for line in stream:
            count+=1
            text=line.strip()[:600]
            is_provider=bool(re.search(r"liburma[-_](?:udma|ubagg)|/urma/urma",line)) or ("/urma" in line and "O_DIRECTORY" in line)
            if is_provider and len(provider)<12:
                provider.append(text)
            device=bool(re.search(r"/dev/(?:davinci|hisi|ub|ummu)|/sys/.*(?:ubcore|uburma|udmac)",line))
            if device and "= -1" in line:
                if "ENOENT" in line and len(missing)<8: missing.append(text)
                if re.search(r"\b(?:EPERM|EACCES)\b",line) and len(rejected)<8: rejected.append(text)
                if "ioctl(" in line and "TCGETS" not in line and len(ioctl)<8:
                    key=re.sub(r"^.*?ioctl\(","ioctl(",text)
                    key=re.sub(r"0x[0-9a-f]+","<hex>",key)
                    if key not in seen:
                        seen.add(key)
                        ioctl.append(text)
            if re.search(r'openat.*"/dev/(?:ubcore|ummu|ubagg|ubmempfd)',line) and len(opened)<8:
                opened.append(text)
    report.update(trace_bytes=path.stat().st_size,lines_inspected=count,complete_file_inspected=True,
                  provider_search_events=provider[:8],missing_platform_paths=missing,permission_failures=rejected,
                  device_ioctl_failures=ioctl,ub_control_open_events=opened,device_init_passed=False,
                  owned_container_stopped=receipt["owned_container_stopped"],post_test_occupancy=receipt["post_test_occupancy"])
else:
    assert receipt["status"]=="failed" and receipt["failed_stage"]=="install_strace_in_owned_container"
    path=Path(receipt["logs"])
    assert path.resolve().is_relative_to((root/"run/scripts").resolve())
    with path.open("rb") as stream:
        stream.seek(max(0,path.stat().st_size-65536))
        lines=stream.read().decode(errors="replace").splitlines()
    selected=[line for line in lines if re.search(r"(?i)(^E:|^Err:|Failed to fetch|could not|403|502|timed? out)",line)]
    report.update(error_excerpt=[re.sub(r"https?://[^\s'\"<>]+","<download-url>",line)[:400] for line in selected[-8:]],
                  owned_container_stopped=receipt["owned_container_stopped"],post_test_occupancy=receipt["post_test_occupancy"])
print(json.dumps(report))
'''


def main():
    parser = Parser(description=__doc__)
    parser.add_argument("--args-file", type=Path, help="Bridge参数JSON，仅接受空对象；只读完整现有跟踪")
    args = parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding="utf-8")) == {}
    base = Path.cwd()
    context = json.loads((base / "arcvexa-green-deploy-context.json").read_text(encoding="utf-8"))
    assert context["hosts"] == HOSTS and context["target"] == TARGET
    env = dict(os.environ)
    env["PATH"] = str(Path(context["ssh"]).parent) + os.pathsep + env.get("PATH", "")

    def inspect(item):
        host, role = item
        with (base / ("green-docker-strace-analyze-" + host + ".log")).open("wb") as log:
            process = subprocess.run([context["ssh"], "-i", context["private_key_path"], "-o", "IdentitiesOnly=yes",
                "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "StrictHostKeyChecking=accept-new",
                "root@" + host, "/usr/bin/python3.11 -B - " + role], env=env, input=REMOTE.encode(),
                stdout=subprocess.PIPE, stderr=log, timeout=120)
            log.write(process.stdout)
        assert process.returncode == 0, "saved_trace_analysis_failed"
        return dict(host=host, **json.loads(process.stdout))

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        hosts = list(pool.map(inspect, zip(HOSTS, ("trace", "install"))))
    report = dict(inspection_complete=True, candidate=URMA_CANDIDATE, read_only=True, hosts=hosts)
    (base / "green-docker-strace-analyze-results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True))


if __name__ == "__main__":
    main()

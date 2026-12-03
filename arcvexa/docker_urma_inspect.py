"""只读定位宿主机URMA库、ELF依赖和候选容器挂载，不启动容器或设备用例。"""
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess

from docker_green import HOSTS, TARGET, Parser
from docker_mirror_candidate_refresh import MIRROR_CANDIDATE

REMOTE = r'''
import json,re,shutil,subprocess
from pathlib import Path
def command(argv):
    p=subprocess.run(argv,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
    return p.returncode,p.stdout.decode(errors="replace")
code,cache=command([shutil.which("ldconfig") or "/sbin/ldconfig","-p"])
libraries=[]
for line in cache.splitlines():
    if re.search(r"\blib(?:urma|ubcore|udma|uvs)[\w.-]*\.so",line) and "=>" in line:
        libraries.append(line.split("=>",1)[1].strip())
for root in (Path("/usr/lib64"),Path("/usr/local/lib64"),Path("/usr/local/lib"),Path("/usr/lib/aarch64-linux-gnu")):
    libraries.extend(str(x) for x in root.glob("liburma.so*"))
records=[]
for name in sorted(set(libraries))[:12]:
    path=Path(name)
    if not path.is_file(): continue
    real=path.resolve()
    _,dynamic=command(["readelf","-d",str(real)])
    ldd_code,linked=command(["ldd",str(real)])
    records.append(dict(path=str(path),resolved=str(real),bytes=real.stat().st_size,
        needed=re.findall(r"\(NEEDED\).*?\[([^\]]+)\]",dynamic),
        search_paths=re.findall(r"\((?:RPATH|RUNPATH)\).*?\[([^\]]+)\]",dynamic),
        ldd_exit_code=ldd_code,ldd_lines=linked.splitlines()[:20]))
directories=[]
for directory in ("/usr/lib64/urma","/usr/lib/aarch64-linux-gnu/urma","/etc/urma","/dev/uburma"):
    path=Path(directory)
    directories.append(dict(path=directory,exists=path.is_dir(),entries=sorted(x.name for x in path.iterdir())[:32] if path.is_dir() else []))
name="arc-vexa-docker-7cf2a2cd6155"
inspect_code,raw=command(["docker","container","inspect",name])
assert inspect_code==0
container=json.loads(raw)[0]
mounts=[dict(source=item["Source"],destination=item["Destination"],readonly=not item["RW"]) for item in container["Mounts"]]
print(json.dumps(dict(read_only=True,container_started=False,npu_tests_run=False,ldconfig_exit_code=code,libraries=records,
    related_directories=directories,container_state=container["State"]["Status"],container_mounts=mounts)))
'''


def main():
    parser = Parser(description=__doc__)
    parser.add_argument("--args-file", type=Path, help="Bridge参数JSON，仅接受空对象")
    args = parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding="utf-8")) == {}
    base = Path.cwd()
    context = json.loads((base / "arcvexa-green-deploy-context.json").read_text(encoding="utf-8"))
    assert context["hosts"] == HOSTS and context["target"] == TARGET
    env = dict(os.environ)
    env["PATH"] = str(Path(context["ssh"]).parent) + os.pathsep + env.get("PATH", "")

    def inspect(host):
        with (base / ("green-docker-urma-inspect-" + host + ".log")).open("wb") as log:
            p = subprocess.run([context["ssh"], "-i", context["private_key_path"], "-o", "IdentitiesOnly=yes",
                "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "StrictHostKeyChecking=accept-new",
                "root@" + host, "/usr/bin/python3.11 -B -"], env=env, input=REMOTE.encode(),
                stdout=subprocess.PIPE, stderr=log, timeout=150)
            log.write(p.stdout)
        assert p.returncode == 0, "urma_inspection_failed"
        return dict(host=host, **json.loads(p.stdout))

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        hosts = list(pool.map(inspect, HOSTS))
    report = dict(inspection_complete=True, candidate=MIRROR_CANDIDATE, read_only=True, hosts=hosts)
    (base / "green-docker-urma-inspect-results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True))


if __name__ == "__main__":
    main()

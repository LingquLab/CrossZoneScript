"""只读检查Ubuntu官方镜像及公共缓存入口，仅返回manifest摘要和错误类别。"""
import concurrent.futures
import json
import os
from pathlib import Path
import shlex
import subprocess

from docker_green import CANDIDATE, HOSTS, TARGET, Parser

REMOTE = r'''
import hashlib, json, os, re, subprocess
targets=[
    ("docker-hub-proxy", "docker.io/library/ubuntu:24.04", True),
    ("docker-hub-direct", "docker.io/library/ubuntu:24.04", False),
    ("google-cache-proxy", "mirror.gcr.io/library/ubuntu:24.04", True),
    ("ecr-library-proxy", "public.ecr.aws/docker/library/ubuntu:24.04", True),
]
results=[]
for label, image, proxied in targets:
    env=dict(os.environ)
    for name in ("http_proxy","https_proxy","all_proxy","HTTP_PROXY","HTTPS_PROXY","ALL_PROXY","NO_PROXY","no_proxy"):
        env.pop(name,None)
    if proxied:
        for name in ("http_proxy","https_proxy","HTTP_PROXY","HTTPS_PROXY"):
            env[name]="http://141.1.209.5:9999"
    row=dict(label=label,image=image,proxy_used=proxied,tls_verification=False)
    try:
        p=subprocess.run(["skopeo","inspect","--raw","--tls-verify=false","docker://"+image],
                         env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=45)
        row["exit_code"]=p.returncode
        if p.returncode==0:
            data=json.loads(p.stdout)
            arm=[x for x in data.get("manifests",[]) if x.get("platform",{}).get("os")=="linux" and x.get("platform",{}).get("architecture")=="arm64"]
            row.update(status="passed" if arm else "no_arm64_index",index_digest="sha256:"+hashlib.sha256(p.stdout).hexdigest(),
                       arm64_digests=[x["digest"] for x in arm])
        else:
            error=p.stderr.decode(errors="replace")
            row.update(status="failed",http_statuses=sorted(set(re.findall(r"\b(?:400|401|403|404|407|429|500|502|503|504)\b",error))),
                       dns_error=bool(re.search(r"(?i)(no such host|resolve host|name resolution)",error)),
                       timeout=bool(re.search(r"(?i)(timeout|timed out)",error)),
                       authentication_error=bool(re.search(r"(?i)(unauthorized|authentication required|access denied)",error)))
    except subprocess.TimeoutExpired:
        row.update(status="failed",error_type="TimeoutExpired",timeout=True)
    results.append(row)
print(json.dumps(dict(read_only=True,images_downloaded=False,npu_tests_run=False,probes=results)))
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

    def probe(host):
        with (base / ("green-docker-registry-probe-" + host + ".log")).open("wb") as log:
            process = subprocess.run([context["ssh"], "-i", context["private_key_path"],
                "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
                "-o", "StrictHostKeyChecking=accept-new", "root@" + host, "/usr/bin/python3.11 -B -"],
                env=env, input=REMOTE.encode(), stdout=subprocess.PIPE, stderr=log, timeout=210)
            log.write(process.stdout)
        assert process.returncode == 0, "registry_probe_execution_failed"
        return dict(host=host, **json.loads(process.stdout))

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        hosts = list(pool.map(probe, HOSTS))
    result = dict(inspection_complete=True, candidate=CANDIDATE, read_only=True, hosts=hosts)
    (base / "green-docker-registry-probe-results.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()

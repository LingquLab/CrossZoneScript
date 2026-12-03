"""只读探测Miniconda安装包和Conda channel；最多读取每个目标64KiB，不运行安装器。"""
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess

from docker_green import HOSTS, TARGET, Parser
from docker_candidate_refresh import NEW_CANDIDATE

REMOTE = r'''
import concurrent.futures, hashlib, json, ssl
from urllib.error import HTTPError
from urllib.request import Request, ProxyHandler, HTTPSHandler, build_opener
targets=[
    ("miniconda-default","installer","https://repo.anaconda.com/miniconda/Miniconda3-latest-Linux-aarch64.sh"),
    ("miniconda-tsinghua","installer","https://mirrors.tuna.tsinghua.edu.cn/anaconda/miniconda/Miniconda3-latest-Linux-aarch64.sh"),
    ("miniconda-huawei","installer","https://repo.huaweicloud.com/miniconda/Miniconda3-latest-Linux-aarch64.sh"),
    ("conda-forge-default","channel","https://conda.anaconda.org/conda-forge/linux-aarch64/current_repodata.json"),
    ("conda-forge-tsinghua","channel","https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge/linux-aarch64/current_repodata.json"),
]
def probe(item):
    label,kind,url=item
    row=dict(label=label,kind=kind,url=url,tls_verification=False)
    opener=build_opener(ProxyHandler(dict(http="http://141.1.209.5:9999",https="http://141.1.209.5:9999")),
                        HTTPSHandler(context=ssl._create_unverified_context()))
    try:
        with opener.open(Request(url,headers={"Range":"bytes=0-65535","User-Agent":"curl/8.5.0"}),timeout=35) as response:
            data=response.read(65536)
            valid=data.startswith(b"#!") if kind=="installer" else data.lstrip().startswith(b"{")
            row.update(status="passed" if valid else "unexpected_content",http_status=response.status,
                       sampled_bytes=len(data),sample_sha256=hashlib.sha256(data).hexdigest())
    except HTTPError as error:
        row.update(status="failed",http_status=error.code,error_type="HTTPError")
    except Exception as error:
        row.update(status="failed",error_type=type(error).__name__)
    return row
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
    results=list(pool.map(probe,targets))
print(json.dumps(dict(read_only=True,installer_executed=False,npu_tests_run=False,probes=results)))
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
        with (base / ("green-docker-bootstrap-probe-" + host + ".log")).open("wb") as log:
            process = subprocess.run([context["ssh"], "-i", context["private_key_path"], "-o", "IdentitiesOnly=yes",
                "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "StrictHostKeyChecking=accept-new",
                "root@" + host, "/usr/bin/python3.11 -B -"], env=env, input=REMOTE.encode(),
                stdout=subprocess.PIPE, stderr=log, timeout=100)
            log.write(process.stdout)
        assert process.returncode == 0, "bootstrap_probe_execution_failed"
        return dict(host=host, **json.loads(process.stdout))

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        hosts = list(pool.map(inspect, HOSTS))
    report = dict(inspection_complete=True, candidate=NEW_CANDIDATE, read_only=True, hosts=hosts)
    (base / "green-docker-bootstrap-probe-results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True))


if __name__ == "__main__":
    main()

"""用现有镜像，仅增加URMA字符设备映射验证0/1卡初始化；停止临时容器后返回。"""
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess

from docker_green import HOSTS, TARGET, Parser
from docker_urma_prepare_build import URMA_CANDIDATE


def main(variant="urma-device-probe"):
    parser = Parser(description=__doc__)
    parser.add_argument("--args-file", type=Path, help="Bridge参数JSON，仅接受空对象；执行有界SetDevice诊断")
    args = parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding="utf-8")) == {}
    assert variant in ("urma-device-probe", "urma-ummu-probe", "urma-strace-probe")
    base = Path.cwd()
    context = json.loads((base / "arcvexa-green-deploy-context.json").read_text(encoding="utf-8"))
    assert context["hosts"] == HOSTS and context["target"] == TARGET
    env = dict(os.environ)
    env["PATH"] = str(Path(context["ssh"]).parent) + os.pathsep + env.get("PATH", "")
    code = Path(__file__).with_name("docker_urma_device_probe_remote.py").read_bytes()

    def probe(host):
        with (base / ("green-docker-" + variant + "-" + host + ".log")).open("wb") as log:
            p = subprocess.run([context["ssh"], "-i", context["private_key_path"], "-o", "IdentitiesOnly=yes",
                "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "StrictHostKeyChecking=accept-new",
                "root@" + host, "/usr/bin/python3.11 -B - " + variant], env=env, input=code,
                stdout=subprocess.PIPE, stderr=log, timeout=1200 if variant == "urma-strace-probe" else 840)
            log.write(p.stdout)
        return dict(host=host, ssh_exit_code=p.returncode, **json.loads(p.stdout))

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        hosts = list(pool.map(probe, HOSTS))
    passed = all(item["ssh_exit_code"] == 0 and item["status"] == "passed" for item in hosts)
    report = dict(status="passed" if passed else "failed", phase=variant.replace("-", "_"), candidate=URMA_CANDIDATE, hosts=hosts)
    (base / ("green-docker-" + variant + "-results.json")).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())

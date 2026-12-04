"""固定新版host启动器，复用8b镜像；空闲检查后顺序验证SetDevice和MC2，不重建镜像。"""
import base64
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import subprocess

from docker_green import HOSTS, TARGET, Parser

TOOLING = "a967cb95fe4e3cf727a4aa33e8447509b714f596"
RUNTIME = "8b395cbbbc3ac57cb6d6cd8ab869338238e3efaa"


def main(tooling=TOOLING, variant="urma-launcher-probe"):
    parser = Parser(description=__doc__)
    parser.add_argument("--args-file", type=Path, help="Bridge参数JSON；仅接受空对象；默认执行有界初始化和MC2验证")
    args = parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding="utf-8")) == {}
    assert (variant, tooling) in (("urma-launcher-probe", TOOLING),
        ("urma-tid-probe", "2dd9a21a9fb441482ad7f4725d61bf9642d6c9b2"),
        ("rdma-hrn5-probe", "379942e479be956b79e2e309ab0db573f60315bf"),
        ("rdma-mapped18-probe", "379942e479be956b79e2e309ab0db573f60315bf"),
        ("rdma-enumerate63-probe", "379942e479be956b79e2e309ab0db573f60315bf"))
    base = Path.cwd()
    report = dict(status="failed", phase=variant, runtime_candidate=RUNTIME, host_tooling_commit=tooling)
    stage = "read_context"
    try:
        context = json.loads((base / "arcvexa-green-deploy-context.json").read_text(encoding="utf-8"))
        source = Path(context["source"])
        assert source == Path("D:/cross_zone/ArcVexa")
        assert context["hosts"] == HOSTS and context["target"] == TARGET
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_LFS_SKIP_SMUDGE="1")
        env["PATH"] = str(Path(context["ssh"]).parent) + os.pathsep + env.get("PATH", "")
        with (base / ("green-docker-" + variant + "-driver.log")).open("wb") as log:
            def git(*argv):
                p = subprocess.run(["git", *argv], cwd=source, env=env, stdout=subprocess.PIPE, stderr=log, timeout=180)
                assert p.returncode == 0, "fixed_tooling_git_failed"
                return p.stdout

            stage = "fetch_fixed_tooling_without_checkout"
            assert git("remote", "get-url", "origin").decode().strip() == "https://github.com/LingquLab/ArcVexa.git"
            assert not git("status", "--porcelain").strip()
            assert git("rev-parse", "HEAD").decode().strip() == RUNTIME
            git("fetch", "origin", tooling)
            assert git("rev-parse", "FETCH_HEAD").decode().strip() == tooling
            files = []
            for path in ("tools/docker/container.sh", "tools/common/tool_logging.sh"):
                data = git("show", tooling + ":" + path)
                files.append(dict(path=path, sha256=hashlib.sha256(data).hexdigest(), data=base64.b64encode(data).decode()))
            assert git("rev-parse", "HEAD").decode().strip() == RUNTIME
            remote = Path(__file__).with_name("docker_urma_launcher_probe_remote.py").read_bytes()
            code = ("TOOLING_FILES = " + repr(files) + "\n").encode() + remote
            stage = "probe_hosts"

            def probe(host):
                with (base / ("green-docker-" + variant + "-" + host + ".log")).open("wb") as host_log:
                    command = [context["ssh"], "-i", context["private_key_path"], "-o", "IdentitiesOnly=yes",
                               "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "StrictHostKeyChecking=accept-new",
                               "root@" + host, "/usr/bin/python3.11 -B - " + tooling + " " + variant]
                    p = subprocess.run(command, env=env, input=code, stdout=subprocess.PIPE, stderr=host_log, timeout=1500)
                    host_log.write(p.stdout)
                return dict(host=host, ssh_exit_code=p.returncode, **json.loads(p.stdout))

            targets = HOSTS[:1] if variant == "rdma-mapped18-probe" else (HOSTS[1:] if variant == "rdma-enumerate63-probe" else HOSTS)
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                report["hosts"] = list(pool.map(probe, targets))
            if all(item["status"] == "passed" and item["ssh_exit_code"] == 0 for item in report["hosts"]):
                report["status"] = "passed"
    except Exception as error:
        report.update(failed_stage=stage, error_type=type(error).__name__, partial_work_preserved=True)
    (base / ("green-docker-" + variant + "-results.json")).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())

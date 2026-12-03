"""复用已准备源码，用固定版本host工具恢复Docker依赖安装；不构建镜像或使用NPU。"""
import base64
import concurrent.futures
import datetime
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess

from docker_green import CANDIDATE, HOSTS, TARGET, Parser

TOOLING = "2aac2414fced0fd81e8b4cd90710dfbdbeffffa3"
FILES = ("tools/docker/host_install.sh", "tools/common/tool_logging.sh")


def main():
    parser = Parser(description=__doc__)
    parser.add_argument("--args-file", type=Path, help="Bridge参数JSON，仅接受空对象")
    base = Path.cwd()
    stage = "arguments"
    report = dict(status="failed", candidate=CANDIDATE, host_tooling_commit=TOOLING,
                  phase="prepare_resume", npu_tests_run=False)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = base / ("green-docker-prepare-resume_" + stamp + ".log")
    try:
        args = parser.parse_args()
        if args.args_file:
            assert json.loads(args.args_file.read_text(encoding="utf-8")) == {}
        stage = "read_green_context"
        context = json.loads((base / "arcvexa-green-deploy-context.json").read_text(encoding="utf-8"))
        source = Path(context["source"])
        assert source == Path("D:/cross_zone/ArcVexa")
        assert context["hosts"] == HOSTS and context["target"] == TARGET
        assert Path(context["private_key_path"]).is_file()
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_LFS_SKIP_SMUDGE="1")
        env["PATH"] = str(Path(context["ssh"]).parent) + os.pathsep + env.get("PATH", "")
        with log_path.open("wb") as log:
            def git(*arguments, capture=False):
                result = subprocess.run(["git", *arguments], cwd=source, env=env,
                                        stdout=subprocess.PIPE if capture else log, stderr=log, timeout=180)
                if result.returncode:
                    raise subprocess.CalledProcessError(result.returncode, "scoped-tooling-git")
                return result.stdout if capture else None

            stage = "fetch_fixed_host_tooling"
            assert git("remote", "get-url", "origin", capture=True).decode().strip() == "https://github.com/LingquLab/ArcVexa.git"
            assert git("rev-parse", "HEAD", capture=True).decode().strip() == CANDIDATE
            assert not git("status", "--porcelain", capture=True).strip()
            git("fetch", "origin", TOOLING)
            assert git("rev-parse", "FETCH_HEAD", capture=True).decode().strip() == TOOLING
            payload = {}
            for relative in FILES:
                content = git("show", TOOLING + ":" + relative, capture=True)
                payload[relative] = dict(base64=base64.b64encode(content).decode("ascii"),
                                         sha256=hashlib.sha256(content).hexdigest())
            assert git("rev-parse", "HEAD", capture=True).decode().strip() == CANDIDATE
            code = ("TOOL_FILES = " + repr(payload) + "\n").encode() + Path(__file__).with_name("docker_prepare_resume_remote.py").read_bytes()
            stage = "resume_host_dependencies"

            def host_phase(host):
                host_log = base / ("green-docker-prepare-resume-" + host + "_" + stamp + ".log")
                try:
                    command = "/usr/bin/python3.11 -B - " + " ".join(map(shlex.quote, [CANDIDATE, TOOLING]))
                    with host_log.open("wb") as errors:
                        process = subprocess.run([context["ssh"], "-i", context["private_key_path"],
                            "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
                            "-o", "StrictHostKeyChecking=accept-new", "root@" + host, command],
                            env=env, input=code, stdout=subprocess.PIPE, stderr=errors, timeout=1440)
                        errors.write(process.stdout)
                    result = json.loads(process.stdout)
                    assert result["candidate"] == CANDIDATE and result["host_tooling_commit"] == TOOLING
                    return dict(host=host, ssh_exit_code=process.returncode, **result)
                except Exception as error:
                    return dict(host=host, status="failed", error_type=type(error).__name__, logs_saved_locally=True)

            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(host_phase, HOSTS))
            report["hosts"] = results
            if all(item.get("status") == "passed" and item.get("ssh_exit_code") == 0 for item in results):
                report["status"] = "passed"
    except Exception as error:
        report.update(failed_stage=stage, error_type=type(error).__name__, exit_code=getattr(error, "returncode", None))
    report["logs_saved_locally"] = True
    (base / "green-docker-prepare-resume-results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    if log_path.exists():
        (base / "green-docker-prepare-resume_final.log").write_bytes(log_path.read_bytes())
    print(json.dumps(report, ensure_ascii=True))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())

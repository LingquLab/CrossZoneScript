"""同步修复APT代理后的固定主仓提交；仅传主仓bundle，绿区复用后端与基础镜像。"""
import concurrent.futures
import datetime
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess

from docker_green import CANDIDATE as OLD, HOSTS, TARGET, Parser

NEW_CANDIDATE = "3f8d777268d31261d92907b4a2d8fe9dd3073dfc"


def main(previous_candidate=OLD):
    base = Path.cwd()
    stage = "arguments"
    report = dict(status="failed", candidate=NEW_CANDIDATE, phase="refresh", npu_tests_run=False)
    try:
        parser = Parser(description=__doc__)
        parser.add_argument("--args-file", type=Path, help="Bridge参数JSON，仅接受空对象")
        args = parser.parse_args()
        if args.args_file:
            assert json.loads(args.args_file.read_text(encoding="utf-8")) == {}
        assert len(NEW_CANDIDATE) == 40 and int(NEW_CANDIDATE, 16)
        context = json.loads((base / "arcvexa-green-deploy-context.json").read_text(encoding="utf-8"))
        source = Path(context["source"])
        assert source == Path("D:/cross_zone/ArcVexa") and context["hosts"] == HOSTS and context["target"] == TARGET
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_LFS_SKIP_SMUDGE="1")
        env["PATH"] = str(Path(context["ssh"]).parent) + os.pathsep + env.get("PATH", "")
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        log_path = base / ("green-docker-candidate-refresh_" + stamp + ".log")
        with log_path.open("wb") as log:
            def run(command, cwd=base, capture=False, timeout=180, data=None):
                p = subprocess.run(list(map(str, command)), cwd=cwd, env=env, input=data,
                                   stdout=subprocess.PIPE if capture else log, stderr=log, timeout=timeout)
                if p.returncode:
                    raise subprocess.CalledProcessError(p.returncode, "scoped-refresh-driver-command")
                return p.stdout if capture else None

            stage = "fetch_and_bundle_new_main"
            git = ["git", "-c", "filter.lfs.process=", "-c", "filter.lfs.smudge=", "-c", "filter.lfs.required=false"]
            assert run(git + ["remote", "get-url", "origin"], cwd=source, capture=True).decode().strip() == "https://github.com/LingquLab/ArcVexa.git"
            assert not run(git + ["status", "--porcelain"], cwd=source, capture=True).strip()
            previous = run(git + ["rev-parse", "HEAD"], cwd=source, capture=True).decode().strip()
            assert previous in (previous_candidate, NEW_CANDIDATE)
            if previous != NEW_CANDIDATE:
                run(git + ["fetch", "origin", NEW_CANDIDATE], cwd=source)
                run(git + ["merge", "--ff-only", NEW_CANDIDATE], cwd=source)
            assert run(git + ["rev-parse", "HEAD"], cwd=source, capture=True).decode().strip() == NEW_CANDIDATE
            cache = source / "run/scripts/docker-green-bundles" / NEW_CANDIDATE
            cache.mkdir(parents=True, exist_ok=True)
            bundle = cache / "main.bundle"
            assert not bundle.exists(), "new_bundle_already_exists"
            run(git + ["bundle", "create", bundle, "HEAD"], cwd=source, timeout=300)
            sha = hashlib.sha256(bundle.read_bytes()).hexdigest()
            options = ["-i", context["private_key_path"], "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
                       "-o", "ConnectTimeout=15", "-o", "StrictHostKeyChecking=accept-new"]
            package = TARGET + "/.arcvexa/packages/docker/" + NEW_CANDIDATE[:12]
            code = Path(__file__).with_name("docker_candidate_refresh_remote.py").read_bytes()
            stage = "prepare_new_candidate_on_hosts"

            def host_phase(host):
                with (base / ("green-docker-refresh-" + host + ".log")).open("wb") as host_log:
                    command = "/usr/bin/python3.11 -c " + shlex.quote("from pathlib import Path; p=Path(" + repr(package) + "); assert not p.exists(); p.mkdir()")
                    p = subprocess.run([context["ssh"], *options, "root@" + host, command], env=env, stdout=host_log, stderr=host_log, timeout=60)
                    if p.returncode:
                        return dict(host=host, status="failed", failed_stage="create_new_package", exit_code=p.returncode)
                    scp = str(Path(context["ssh"]).with_name("scp.exe"))
                    p = subprocess.run([scp, *options, str(bundle), "root@" + host + ":" + package + "/main.bundle"], env=env,
                                       stdout=host_log, stderr=host_log, timeout=600)
                    if p.returncode:
                        return dict(host=host, status="failed", failed_stage="transfer_main_bundle", exit_code=p.returncode)
                    command = "/usr/bin/python3.11 -B - " + " ".join(map(shlex.quote, [NEW_CANDIDATE, sha]))
                    p = subprocess.run([context["ssh"], *options, "root@" + host, command], env=env, input=code,
                                       stdout=subprocess.PIPE, stderr=host_log, timeout=1200)
                    host_log.write(p.stdout)
                    return dict(host=host, ssh_exit_code=p.returncode, **json.loads(p.stdout))

            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(host_phase, HOSTS))
            report.update(hosts=results, main_bundle_sha256=sha, main_bundle_bytes=bundle.stat().st_size)
            if all(item.get("status") == "passed" and item.get("ssh_exit_code") == 0 for item in results):
                report["status"] = "passed"
        (base / "green-docker-candidate-refresh_final.log").write_bytes(log_path.read_bytes())
    except Exception as error:
        report.update(failed_stage=stage, error_type=type(error).__name__, exit_code=getattr(error, "returncode", None), partial_work_preserved=True)
    (base / "green-docker-candidate-refresh-results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())

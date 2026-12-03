"""仅恢复已检查的host依赖失败；保留源码及原失败receipt。由driver固定TOOL_FILES。"""
import base64
import datetime
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys


def main():
    candidate, tooling = sys.argv[1:]
    root = Path("/home/c00996840/ai/ArcVexa")
    source = root / ".arcvexa/docker-src" / candidate
    state = root / ".arcvexa/docker-validation" / candidate
    package = root / ".arcvexa/packages/docker" / candidate[:12] / "unpacked"
    overlay = root / ".arcvexa/docker-tooling" / tooling
    receipt = state / "prepare-resume.json"
    stage = "validate_scope"
    result = dict(status="failed", phase="prepare_resume", candidate=candidate,
                  host_tooling_commit=tooling, npu_tests_run=False)
    claimed = False
    log = None

    def run(argv, cwd=root, timeout=60, capture=False):
        process = subprocess.Popen(list(map(str, argv)), cwd=cwd, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if capture else log, stderr=log, start_new_session=True)
        try:
            out, _ = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.communicate(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate(timeout=15)
            raise
        if process.returncode:
            raise subprocess.CalledProcessError(process.returncode, "scoped-host-dependency-command")
        return out.decode().strip() if capture else ""

    def read(path):
        return json.loads(path.read_text(encoding="utf-8"))

    def save(path, value):
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, path)

    def verify_sources():
        manifest = read(package / "manifest.json")
        assert manifest["candidate"] == candidate
        for entry in manifest["repositories"]:
            path = source / entry["path"]
            assert not path.is_symlink() and (path / ".git").is_dir()
            assert run(["git", "rev-parse", "HEAD"], cwd=path, capture=True) == entry["commit"]
            assert not run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=path, capture=True)
            assert not run(["git", "remote"], cwd=path, capture=True)
        return len(manifest["repositories"])

    try:
        assert candidate == "66a3aeacf28f77582518ca2080ff5757cbf286e3"
        assert tooling == "2aac2414fced0fd81e8b4cd90710dfbdbeffffa3"
        assert os.geteuid() == 0 and root.is_dir()
        assert all(not path.is_symlink() for path in (root, source, state, package, overlay))
        assert state.is_dir() and source.is_dir() and package.is_dir()
        if receipt.exists():
            previous = read(receipt)
            assert previous["status"] == "passed", "existing_resume_requires_inspection"
            assert previous["candidate"] == candidate and previous["host_tooling_commit"] == tooling
            result = dict(previous, reused_completed_phase=True)
            return 0
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        log_path = root / "run/scripts" / ("green-docker-prepare-resume_" + stamp + ".log")
        log = log_path.open("ab")
        stage = "verify_previous_failure_and_sources"
        original = read(state / "prepare.json")
        assert original["candidate"] == candidate and original["phase"] == "prepare"
        assert original["status"] == "failed" and original["failed_stage"] == "install_host_docker"
        assert original["error_type"] == "CalledProcessError" and original["exit_code"] == 1
        result["verified_repositories"] = verify_sources()
        assert result["verified_repositories"] == 12
        for process in Path("/proc").iterdir():
            if process.name.isdecimal():
                try:
                    identity = (process / "comm").read_text().strip()
                except FileNotFoundError:
                    continue
                assert identity not in {"dnf", "yum", "rpm", "apt-get", "dpkg"}, "package_manager_active"
        with receipt.open("x", encoding="utf-8") as output:
            json.dump(dict(result, status="started"), output)
        claimed = True
        stage = "materialize_fixed_host_tooling"
        assert set(TOOL_FILES) == {"tools/docker/host_install.sh", "tools/common/tool_logging.sh"}
        for relative, entry in TOOL_FILES.items():
            content = base64.b64decode(entry["base64"], validate=True)
            assert hashlib.sha256(content).hexdigest() == entry["sha256"]
            path = overlay / relative
            assert not path.is_symlink()
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists():
                assert path.read_bytes() == content
            else:
                path.write_bytes(content)
        stage = "install_host_docker_with_proxy"
        run(["bash", overlay / "tools/docker/host_install.sh", "--install",
             "--proxy", "http://141.1.209.5:9999", "--insecure"], timeout=1200)
        run(["docker", "info"], timeout=45)
        run(["skopeo", "--version"])
        assert verify_sources() == result["verified_repositories"]
        stage = "preserve_failure_and_record_recovery"
        preserved = state / "prepare.install_host_docker.failed.json"
        if preserved.exists():
            assert read(preserved) == original
        else:
            with preserved.open("x", encoding="utf-8") as output:
                json.dump(original, output, indent=2)
        result.update(status="passed", host_docker_ready=True, source_commit_verified=True,
                      source_recreated=False, bundles_retransferred=False, original_failure_preserved=True,
                      logs=str(log_path), command_local_proxy=True, command_local_tls_bypass=True)
        save(receipt, result)
        # prepare仍保留失败阶段历史，以显式恢复记录解锁后续构建。
        save(state / "prepare.json", dict(result, phase="prepare", recovered_from="install_host_docker",
             original_failure_receipt=str(preserved), recovery_receipt=str(receipt)))
    except Exception as error:
        result.update(status="failed", failed_stage=stage, error_type=type(error).__name__,
                      exit_code=getattr(error, "returncode", None), partial_work_preserved=True)
        if claimed:
            save(receipt, result)
    finally:
        if log:
            log.close()
            (root / "run/scripts/green-docker-prepare-resume_final.log").write_bytes(log_path.read_bytes())
        print(json.dumps(result, ensure_ascii=True))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())

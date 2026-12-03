"""为修正后的主仓提交创建隔离源码，复用原固定后端与已校验基础镜像。"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

OLD = "66a3aeacf28f77582518ca2080ff5757cbf286e3"
ROOT = Path("/home/c00996840/ai/ArcVexa")


def main():
    candidate, expected = sys.argv[1:]
    package = ROOT / ".arcvexa/packages/docker" / candidate[:12]
    state = ROOT / ".arcvexa/docker-validation" / candidate
    source = ROOT / ".arcvexa/docker-src" / candidate
    old_package = ROOT / ".arcvexa/packages/docker" / OLD[:12] / "unpacked"
    old_source = ROOT / ".arcvexa/docker-src" / OLD
    stage = "validate_scope"
    result = dict(status="failed", phase="prepare", candidate=candidate, previous_candidate=OLD,
                  npu_tests_run=False, backend_sources_retransferred=False)
    log = None

    def run(command, cwd=ROOT, capture=False):
        p = subprocess.run(list(map(str, command)), cwd=cwd, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE if capture else log, stderr=log, timeout=180)
        if p.returncode:
            raise subprocess.CalledProcessError(p.returncode, "scoped-candidate-refresh-command")
        return p.stdout.decode().strip() if capture else ""

    def check(path, revision):
        assert not path.is_symlink() and (path / ".git").is_dir()
        assert run(["git", "rev-parse", "HEAD"], cwd=path, capture=True) == revision
        assert not run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=path, capture=True)
        assert not run(["git", "remote"], cwd=path, capture=True)

    try:
        assert len(candidate) == 40 and int(candidate, 16) and candidate != OLD
        assert len(expected) == 64 and int(expected, 16)
        assert os.geteuid() == 0
        for path in (ROOT, package, state, source):
            assert not path.is_symlink()
        assert package.is_dir() and old_source.is_dir()
        state.mkdir(exist_ok=True)
        receipt = state / "prepare.json"
        assert not receipt.exists(), "candidate_preparation_already_attempted"
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        log_path = ROOT / "run/scripts" / ("green-docker-refresh-" + candidate[:12] + "_" + stamp + ".log")
        log = log_path.open("ab")
        result["logs"] = str(log_path)
        stage = "verify_existing_sources_and_new_bundle"
        old_manifest = json.loads((old_package / "manifest.json").read_text())
        assert old_manifest["candidate"] == OLD and len(old_manifest["repositories"]) == 12
        for entry in old_manifest["repositories"]:
            check(old_source / entry["path"], entry["commit"])
        bundle = package / "main.bundle"
        assert not bundle.is_symlink() and hashlib.sha256(bundle.read_bytes()).hexdigest() == expected
        run(["git", "bundle", "verify", bundle], cwd=old_source)
        assert run(["git", "bundle", "list-heads", bundle, "HEAD"], capture=True).split()[0] == candidate
        stage = "clone_new_main_and_reuse_backends"
        assert not source.exists(), "new_source_path_already_exists"
        run(["git", "clone", "--no-checkout", bundle, source])
        run(["git", "checkout", "--detach", candidate], cwd=source)
        run(["git", "remote", "remove", "origin"], cwd=source)
        entries = [dict(path="", commit=candidate)]
        for entry in old_manifest["repositories"][1:]:
            relative = entry["path"]
            parent = next(item for item in reversed(entries) if relative.startswith(item["path"] + "/") or not item["path"])
            local = relative[len(parent["path"]):].lstrip("/")
            pin = run(["git", "ls-tree", "HEAD", "--", local], cwd=source / parent["path"], capture=True)
            assert pin.startswith("160000 commit " + entry["commit"] + "\t"), "backend_pin_changed"
            destination = source / relative
            run(["git", "clone", "--no-checkout", old_source / relative, destination])
            run(["git", "checkout", "--detach", entry["commit"]], cwd=destination)
            run(["git", "remote", "remove", "origin"], cwd=destination)
            entries.append(dict(path=relative, commit=entry["commit"]))
        for entry in entries:
            check(source / entry["path"], entry["commit"])
        stage = "record_reused_base_and_manifest"
        unpacked = package / "unpacked"
        unpacked.mkdir()
        checker = "check_npu_status.py"
        shutil.copyfile(old_package / checker, unpacked / checker)
        (unpacked / "manifest.json").write_text(json.dumps(dict(candidate=candidate, repositories=entries,
            main_bundle_sha256=expected, reused_backend_candidate=OLD), indent=2), encoding="utf-8")
        original = ROOT / ".arcvexa/docker-validation" / OLD / "base-import.json"
        base = json.loads(original.read_text())
        assert base["status"] == "passed" and base["candidate"] == OLD
        observed = json.loads(run(["docker", "image", "inspect", base["base_image"]], capture=True))[0]
        assert observed["Id"] == base["image_id"] and observed["Architecture"] == "arm64" and observed["Os"] == "linux"
        (state / "base-import.json").write_text(json.dumps(dict(base, candidate=candidate,
             reused_from_candidate=OLD, original_import_receipt=str(original)), indent=2), encoding="utf-8")
        run(["docker", "info"])
        run(["skopeo", "--version"])
        result.update(status="passed", source_commit_verified=True, verified_repositories=12,
                      isolated_source=str(source), host_docker_ready=True, base_image_id=base["image_id"],
                      original_candidate_preserved=True)
    except Exception as error:
        result.update(status="failed", failed_stage=stage, error_type=type(error).__name__,
                      exit_code=getattr(error, "returncode", None), partial_work_preserved=True)
    finally:
        if log:
            log.close()
            (ROOT / "run/scripts/green-docker-refresh_final.log").write_bytes(log_path.read_bytes())
            (state / "prepare.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=True))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())

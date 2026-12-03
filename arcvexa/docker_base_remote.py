"""按固定arm64 manifest下载/导入基础镜像，校验绿区内部转运文件哈希。"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys

CANDIDATE = "66a3aeacf28f77582518ca2080ff5757cbf286e3"
DIGEST = "sha256:0441d7a15b4d567b3e581c598cea45bd2f38cb2834c3b706550c8bebf075064f"
TAG = "arcvexa-base:ubuntu24.04-arm64-0441d7a15b4d"
SOURCE = "public.ecr.aws/docker/library/ubuntu@" + DIGEST
ROOT = Path("/home/c00996840/ai/ArcVexa")


def checksum(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def main():
    phase, expected = sys.argv[1:]
    state = ROOT / ".arcvexa/docker-validation" / CANDIDATE
    package = ROOT / ".arcvexa/packages/docker" / CANDIDATE[:12]
    archive = package / "ubuntu24.04-arm64-0441d7a15b4d.tar"
    receipt = state / ("base-" + phase + ".json")
    stage = "validate_scope"
    result = dict(status="failed", phase="base_" + phase, candidate=CANDIDATE, npu_tests_run=False,
                  base_image=TAG, source=SOURCE, manifest_digest=DIGEST)
    claimed = False
    log = None

    def run(argv, timeout=60, capture=False, env=None):
        process = subprocess.Popen(argv, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE if capture else log,
                                   stderr=log, start_new_session=True, env=env)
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
            raise subprocess.CalledProcessError(process.returncode, "scoped-base-image-command")
        return out if capture else None

    def image():
        data = json.loads(run(["docker", "image", "inspect", TAG], capture=True))[0]
        assert data["Architecture"] == "arm64" and data["Os"] == "linux"
        return data["Id"]

    try:
        assert phase in ("download", "import") and os.geteuid() == 0
        assert all(path.is_dir() and not path.is_symlink() for path in (ROOT, state, package))
        assert not archive.is_symlink() and not receipt.is_symlink()
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        log_path = ROOT / "run/scripts" / ("green-docker-base-" + phase + "_" + stamp + ".log")
        log = log_path.open("ab")
        if receipt.exists():
            previous = json.loads(receipt.read_text())
            assert previous["status"] == "passed", "base_phase_requires_inspection"
            assert previous["candidate"] == CANDIDATE and previous["manifest_digest"] == DIGEST
            assert checksum(archive) == previous["archive_sha256"]
            if phase == "import":
                assert image() == previous["image_id"]
            result = dict(previous, reused_completed_phase=True)
            return 0
        with receipt.open("x", encoding="utf-8") as output:
            json.dump(dict(result, status="started"), output)
        claimed = True
        if phase == "download":
            assert expected == "none" and not archive.exists()
            env = dict(os.environ)
            for key in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
                env[key] = "http://141.1.209.5:9999"
            for key in ("NO_PROXY", "no_proxy", "ALL_PROXY", "all_proxy"):
                env.pop(key, None)
            stage = "verify_pinned_manifest"
            raw = run(["skopeo", "inspect", "--raw", "--tls-verify=false", "docker://" + SOURCE], capture=True, env=env, timeout=90)
            assert "sha256:" + hashlib.sha256(raw).hexdigest() == DIGEST
            stage = "download_pinned_base"
            partial = archive.with_suffix(".partial.tar")
            assert not partial.exists()
            run(["skopeo", "copy", "--src-tls-verify=false", "docker://" + SOURCE,
                 "docker-archive:" + str(partial) + ":" + TAG], env=env, timeout=1500)
            os.replace(partial, archive)
            result["command_local_tls_bypass"] = True
        else:
            assert re.fullmatch(r"[0-9a-f]{64}", expected)
            stage = "verify_archive_hash"
            if not archive.exists():
                incoming = package / (expected + ".incoming.tar")
                assert not incoming.is_symlink() and checksum(incoming) == expected
                os.replace(incoming, archive)
            assert checksum(archive) == expected
            stage = "import_verified_base"
            existing = subprocess.run(["docker", "image", "inspect", TAG], stdout=subprocess.DEVNULL, stderr=log, timeout=30)
            assert existing.returncode in (0, 1)
            assert existing.returncode == 1, "unexpected_existing_base_tag"
            run(["docker", "load", "--input", str(archive)], timeout=300)
            result["image_id"] = image()
        result.update(status="passed", archive=str(archive), archive_sha256=checksum(archive),
                      archive_bytes=archive.stat().st_size, logs=str(log_path))
    except Exception as error:
        result.update(status="failed", failed_stage=stage, error_type=type(error).__name__,
                      exit_code=getattr(error, "returncode", None), partial_work_preserved=True)
    finally:
        if claimed:
            temporary = receipt.with_suffix(".tmp")
            temporary.write_text(json.dumps(result, indent=2), encoding="utf-8")
            os.replace(temporary, receipt)
        if log:
            log.close()
            (ROOT / "run/scripts" / ("green-docker-base-" + phase + "_final.log")).write_bytes(log_path.read_bytes())
        print(json.dumps(result, ensure_ascii=True))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())

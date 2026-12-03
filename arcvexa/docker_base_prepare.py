"""在18按摘要下载一次Ubuntu arm64基础镜像，经绿区Windows中转后在18/63校验导入。"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess

from docker_green import CANDIDATE, HOSTS, TARGET, Parser


def checksum(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def main():
    base = Path.cwd()
    parser = Parser(description=__doc__)
    parser.add_argument("--args-file", type=Path, help="Bridge参数JSON，仅接受空对象")
    report = dict(status="failed", phase="base_prepare", candidate=CANDIDATE, npu_tests_run=False)
    stage = "arguments"
    log = None
    try:
        args = parser.parse_args()
        if args.args_file:
            assert json.loads(args.args_file.read_text(encoding="utf-8")) == {}
        context = json.loads((base / "arcvexa-green-deploy-context.json").read_text(encoding="utf-8"))
        assert context["hosts"] == HOSTS and context["target"] == TARGET
        env = dict(os.environ)
        env["PATH"] = str(Path(context["ssh"]).parent) + os.pathsep + env.get("PATH", "")
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        log_path = base / ("green-docker-base-prepare_" + stamp + ".log")
        log = log_path.open("wb")
        code = Path(__file__).with_name("docker_base_remote.py").read_bytes()
        options = ["-i", context["private_key_path"], "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
                   "-o", "ConnectTimeout=15", "-o", "StrictHostKeyChecking=accept-new"]

        def remote(host, phase, expected):
            command = "/usr/bin/python3.11 -B - " + " ".join(map(shlex.quote, [phase, expected]))
            p = subprocess.run([context["ssh"], *options, "root@" + host, command], env=env, input=code,
                               stdout=subprocess.PIPE, stderr=log, timeout=1800 if phase == "download" else 420)
            log.write(p.stdout)
            result = dict(host=host, ssh_exit_code=p.returncode, **json.loads(p.stdout))
            report.setdefault("steps", []).append(result)
            assert p.returncode == 0 and result["status"] == "passed", "base_phase_failed"
            return result

        stage = "download_on_18"
        downloaded = remote(HOSTS[0], "download", "none")
        sha = downloaded["archive_sha256"]
        assert len(sha) == 64 and int(sha, 16)
        cache = base / "cache/docker-base" / CANDIDATE
        cache.mkdir(parents=True, exist_ok=True)
        local = cache / (sha + ".tar")
        scp = str(Path(context["ssh"]).with_name("scp.exe"))

        def transfer(source, destination):
            p = subprocess.run([scp, *options, str(source), str(destination)], env=env,
                               stdin=subprocess.DEVNULL, stdout=log, stderr=log, timeout=600)
            assert p.returncode == 0, "base_archive_transfer_failed"

        stage = "transfer_within_green_zone"
        if not local.exists():
            partial = local.with_suffix(".partial.tar")
            assert not partial.exists()
            transfer("root@" + HOSTS[0] + ":" + downloaded["archive"], partial)
            assert checksum(partial) == sha
            os.replace(partial, local)
        assert checksum(local) == sha
        target = TARGET + "/.arcvexa/packages/docker/" + CANDIDATE[:12] + "/" + sha + ".incoming.tar"
        transfer(local, "root@" + HOSTS[1] + ":" + target)
        stage = "import_verified_archives"
        imported = [remote(host, "import", sha) for host in HOSTS]
        assert len({item["image_id"] for item in imported}) == 1
        report.update(status="passed", archive_sha256=sha, base_image=downloaded["base_image"],
                      manifest_digest=downloaded["manifest_digest"], image_id=imported[0]["image_id"],
                      downloads=1, transferred_only_within_green_zone=True)
    except Exception as error:
        report.update(failed_stage=stage, error_type=type(error).__name__, exit_code=getattr(error, "returncode", None),
                      partial_work_preserved=True)
    finally:
        if log:
            log.close()
            (base / "green-docker-base-prepare_final.log").write_bytes(log_path.read_bytes())
    (base / "green-docker-base-prepare-results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())

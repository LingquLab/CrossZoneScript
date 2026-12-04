#!/usr/bin/env python3
"""复用已完成的运行包，清理无设备启动探针后继续第二节点部署。"""
import hashlib
import json
import logging
from pathlib import Path
import shlex
from pod_common import connect, credentials
from pod_deploy_build import REMOTE, REVISION


def main():
    logging.disable(logging.CRITICAL)
    root = Path.cwd() / "urma-bench" / REVISION
    client = None
    stage = "load_completed_archive_receipt"
    try:
        receipt = json.loads((root / "runtime-prepare.stdout.json").read_text())
        assert receipt["artifacts_match_build"] and receipt["archive_sha256"] and receipt["revision"] == REVISION
        stage = "host0_auth"
        client = connect(0)
        sftp = client.open_sftp()
        sftp.put(str(Path(__file__).with_name("remote_manual_probe.py")), REMOTE + "/remote_manual_probe.py")
        stage = "manual_probe_recovery"
        hosts, _, _ = credentials()
        cmd = "timeout -k 3 25 python3 " + shlex.join([REMOTE + "/remote_manual_probe.py", REMOTE, *hosts[:2]])
        _, out, err = client.exec_command(cmd, timeout=35)
        output, errors = out.read(32769), err.read(8193)
        code = out.channel.recv_exit_status()
        (root / "manual-probe.stdout.json").write_bytes(output)
        (root / "manual-probe.stderr.log").write_bytes(errors)
        report = json.loads(output)
        print(json.dumps(report))
        assert code == 0 and report.get("probe_terminated") and not errors
        stage = "download_existing_archive"
        archive = root / "runtime.tar.gz"
        sftp.get(REMOTE + "/runtime.tar.gz", str(archive))
        assert hashlib.sha256(archive.read_bytes()).hexdigest() == receipt["archive_sha256"]
        sftp.close()
        client.close()
        client = None
        stage = "host1_auth"
        client = connect(1)
        sftp = client.open_sftp()
        try:
            sftp.stat(REMOTE)
        except FileNotFoundError:
            sftp.mkdir(REMOTE, mode=0o700)
        stage = "host1_transfer"
        sftp.put(str(archive), REMOTE + "/runtime.tar.gz")
        sftp.put(str(Path(__file__).with_name("remote_stage_runtime.py")), REMOTE + "/remote_stage_runtime.py")
        sftp.close()
        stage = "host1_verify"
        _, out, err = client.exec_command("timeout -k 3 120 python3 " + shlex.join([
            REMOTE + "/remote_stage_runtime.py", REMOTE, "verify"]), timeout=135)
        output, errors = out.read(65537), err.read(8193)
        code = out.channel.recv_exit_status()
        (root / "runtime-verify.stdout.json").write_bytes(output)
        (root / "runtime-verify.stderr.log").write_bytes(errors)
        report = json.loads(output)
        print(json.dumps(report))
        assert code == 0 and report["status"] == "PASS" and not errors
        return 0
    except Exception as exc:
        result = {"stage": stage, "revision": REVISION, "error_type": type(exc).__name__}
        (root / "runtime-resume-failure.json").write_text(json.dumps(result))
        print(json.dumps(result))
        return 2
    finally:
        if client:
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())

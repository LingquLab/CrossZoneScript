#!/usr/bin/env python3
"""串行密码连接两台 Pod，复用安装包部署第二节点，保留每阶段结果。"""
import hashlib
import json
import logging
from pathlib import Path
import shlex
from pod_common import connect
from pod_deploy_build import REMOTE, REVISION


def main(clients=None):
    logging.disable(logging.CRITICAL)
    root = Path.cwd() / "urma-bench" / REVISION
    client = None
    stage = "host0_auth"
    try:
        client = connect(0) if clients is None else clients[0]
        sftp = client.open_sftp()
        sftp.put(str(Path(__file__).with_name("remote_stage_read_runtime.py")), REMOTE + "/remote_stage_read_runtime.py")
        stage = "host0_prepare"
        _, out, err = client.exec_command("timeout 180 python3 " + shlex.quote(REMOTE + "/remote_stage_read_runtime.py") +
            " " + shlex.quote(REMOTE) + " prepare " + shlex.quote(REVISION), timeout=195)
        output, errors = out.read(65537), err.read(8193)
        code = out.channel.recv_exit_status()
        (root / "runtime-prepare.stdout.json").write_bytes(output)
        (root / "runtime-prepare.stderr.log").write_bytes(errors)
        report = json.loads(output)
        print(json.dumps(report, ensure_ascii=False))
        assert code == 0 and report["status"] == "PASS" and not errors
        archive = root / "runtime.tar.gz"
        sftp.get(REMOTE + "/runtime.tar.gz", str(archive))
        assert hashlib.sha256(archive.read_bytes()).hexdigest() == report["archive_sha256"]
        sftp.close()
        if clients is None:
            client.close()
            client = None
        stage = "host1_auth"
        client = connect(1) if clients is None else clients[1]
        sftp = client.open_sftp()
        try:
            sftp.stat(REMOTE)
        except FileNotFoundError:
            sftp.mkdir(REMOTE, mode=0o700)
        stage = "host1_transfer"
        sftp.put(str(archive), REMOTE + "/runtime.tar.gz")
        sftp.put(str(Path(__file__).with_name("remote_stage_read_runtime.py")), REMOTE + "/remote_stage_read_runtime.py")
        sftp.close()
        stage = "host1_verify"
        _, out, err = client.exec_command("timeout 120 python3 " + shlex.quote(REMOTE + "/remote_stage_read_runtime.py") +
            " " + shlex.quote(REMOTE) + " verify " + shlex.quote(REVISION), timeout=135)
        output, errors = out.read(65537), err.read(8193)
        code = out.channel.recv_exit_status()
        (root / "runtime-verify.stdout.json").write_bytes(output)
        (root / "runtime-verify.stderr.log").write_bytes(errors)
        report = json.loads(output)
        print(json.dumps(report, ensure_ascii=False))
        assert code == 0 and report["status"] == "PASS" and not errors
        return 0
    except Exception as exc:
        result = {"stage": stage, "revision": REVISION, "error_type": type(exc).__name__}
        (root / "runtime-stage-failure.json").write_text(json.dumps(result))
        print(json.dumps(result))
        return 2
    finally:
        if client and clients is None:
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())

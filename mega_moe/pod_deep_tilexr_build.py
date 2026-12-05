#!/usr/bin/env python3
"""从用户 Deep fork 取得固定提交，在 Pod 4 只构建，不启动带宽测试。"""
import argparse
from hashlib import sha256
import json
import logging
from pathlib import Path
import re
import shlex
import subprocess
import sys

from pod_ep64_mte_read import connect_hosts
from pod_hccl_qualify import ENV

REPOSITORY = "https://gitcode.com/WUHUastronaut/megaMOE.git"
BRANCH = "codex/tilexr-bench-deep-urma"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    options = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    revision, tree = options["revision"], options["tree"]
    assert re.fullmatch(r"[0-9a-f]{40}", revision) and re.fullmatch(r"[0-9a-f]{40}", tree)
    root = Path.cwd() / "urma-bench" / revision / "pod-deep-tilexr-build"
    root.mkdir(parents=True, exist_ok=True)
    logging.disable(logging.CRITICAL)
    old = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(old / "urma-bench" / "ssh-deps"))
    connected = {}
    stage = "fetch"
    try:
        source = root / "source-git"
        with (root / "git.log").open("wb") as log:
            if not (source / ".git").exists():
                subprocess.run(["git", "init", str(source)], stdout=log, stderr=log, check=True, timeout=30)
            subprocess.run(["git", "-C", str(source), "fetch", "--depth=1", REPOSITORY, BRANCH],
                           stdout=log, stderr=log, check=True, timeout=120)
        actual = subprocess.check_output(["git", "-C", str(source), "rev-parse", revision + "^{tree}"], timeout=15).decode().strip()
        assert actual == tree
        archive = root / "source.tar.gz"
        subprocess.run(["git", "-C", str(source), "archive", "--format=tar.gz", "--output=" + str(archive), revision,
                        "csrc/backends", "deep_gemm/include", "tests/tilexr_urma_bench", "LICENSE"],
                       check=True, capture_output=True, timeout=45)
        digest = sha256(archive.read_bytes()).hexdigest()
        manifest = {"revision": revision, "tree": tree, "repository": REPOSITORY, "sha256": digest}
        (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        stage = "connect"
        client = connect_hosts(connected, (4,))[0]
        remote = "/tmp/mega-moe-ceab9981-deep-tilexr-" + revision[:8]
        stage = "upload"
        with client.open_sftp() as sftp:
            sftp.get_channel().settimeout(60)
            try: sftp.mkdir(remote)
            except OSError: sftp.stat(remote)
            for local, name in ((archive, "source.tar.gz"), (root / "manifest.json", "manifest.json"),
                                (Path(__file__).with_name("remote_deep_tilexr_build.py"), "remote_build.py")):
                sftp.put(str(local), remote + "/" + name)
        stage = "build"
        env = ENV + ('export PATH="/home/anaconda3/envs/dsv4_bf16/bin:$PATH"; '
                     'export LD_LIBRARY_PATH="/home/anaconda3/envs/dsv4_bf16/lib:${LD_LIBRARY_PATH:-}"; '
                     'export MAX_JOBS=4 PYTHONDONTWRITEBYTECODE=1; ')
        shell = env + "exec " + shlex.join(["timeout", "-k", "10", "1500", "python3", remote + "/remote_build.py", remote])
        stdin, out, err = client.exec_command("bash -c " + shlex.quote(shell), timeout=1520)
        stdin.close()
        raw, errors = out.read(), err.read()
        exit_code = out.channel.recv_exit_status()
        (root / "build.stdout.log").write_bytes(raw)
        (root / "build.stderr.log").write_bytes(errors)
        report = json.loads(raw) if raw else {"status": "FAIL", "stage": stage}
        (root / "build-summary.json").write_text(json.dumps(report), encoding="utf-8")
        print(json.dumps({"host_index": 4, "exit_code": exit_code, "stderr_bytes": len(errors), **report}), flush=True)
        assert exit_code == 0 and not errors and report["status"] == "PASS"
        assert report["revision"] == revision and report["tree"] == tree
        return 0
    except Exception as error:
        failure = {"stage": stage, "error_type": type(error).__name__, "revision": revision}
        (root / "failure.json").write_text(json.dumps(failure), encoding="utf-8")
        print(json.dumps(failure), flush=True)
        return 2
    finally:
        for client in connected.values(): client.close()


if __name__ == "__main__":
    raise SystemExit(main())

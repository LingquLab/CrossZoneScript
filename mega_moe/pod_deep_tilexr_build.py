#!/usr/bin/env python3
"""从用户 Deep fork 取得固定提交，在 Pod 4 只构建，不启动带宽测试。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import logging
from pathlib import Path, PurePosixPath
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
    python = options.get("python", "/home/anaconda3/envs/dsv4_bf16/bin/python3")
    assert python in ("/home/anaconda3/envs/dsv4_bf16/bin/python3", "/home/anaconda3/envs/lmy_kimi_a5/bin/python3")
    prefix = str(PurePosixPath(python).parent.parent)
    env = ENV + "export PATH=" + shlex.quote(prefix + "/bin") + ":$PATH; " + (
        "export LD_LIBRARY_PATH=" + shlex.quote(prefix + "/lib") + ":${LD_LIBRARY_PATH:-}; "
        "export MAX_JOBS=4 PYTHONDONTWRITEBYTECODE=1; ")
    assert re.fullmatch(r"[0-9a-f]{40}", revision) and re.fullmatch(r"[0-9a-f]{40}", tree)
    root = Path.cwd() / "urma-bench" / revision / "pod-deep-tilexr-build"
    root.mkdir(parents=True, exist_ok=True)
    logging.disable(logging.CRITICAL)
    old = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(old / "urma-bench" / "ssh-deps"))
    connected = {}
    stage = "fetch"
    try:
        if options.get("require_uniform_python"):
            stage = "python_inventory"
            clients = connect_hosts(connected)
            probe = "import importlib.metadata as m,json,sys; print(json.dumps({'python':list(sys.version_info[:2]),'torch':m.version('torch'),'torch_npu':m.version('torch-npu')}))"
            def inspect(pair):
                node, client = pair
                shell = env + "exec " + shlex.join([python, "-c", probe])
                stdin, out, err = client.exec_command("bash -c " + shlex.quote(shell), timeout=30)
                stdin.close()
                raw, errors = out.read(), err.read()
                code = out.channel.recv_exit_status()
                (root / f"python-node{node}.stderr").write_bytes(errors)
                return {"host_index": node, "exit_code": code, **(json.loads(raw) if raw else {})}
            with ThreadPoolExecutor(max_workers=8) as pool:
                inventory = list(pool.map(inspect, enumerate(clients)))
            (root / "python-inventory.json").write_text(json.dumps(inventory))
            print(json.dumps({"python_inventory": inventory}), flush=True)
            assert all(row.get("exit_code") == 0 and row.get("python") == [3, 12] and
                       row.get("torch", "").split("+")[0] == "2.10.0" and
                       row.get("torch_npu") == "2.10.0" for row in inventory), "UNIFORM_PYTHON_UNAVAILABLE"
        stage = "fetch"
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
        manifest = {"revision": revision, "tree": tree, "repository": REPOSITORY, "sha256": digest, "python": python}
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
        shell = env + "exec " + shlex.join(["timeout", "-k", "10", "1500", python, remote + "/remote_build.py", remote])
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

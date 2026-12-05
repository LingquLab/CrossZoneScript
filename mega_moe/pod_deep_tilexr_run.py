#!/usr/bin/env python3
"""部署固定构建，确认 64 卡空闲后运行功能或性能小矩阵；不排队等待。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
import json
import logging
from pathlib import Path, PurePosixPath
import re
import shlex
import sys

from pod_common import credentials
from pod_ep64_mte_read import connect_hosts
from pod_ep64_read import check_idle
from pod_hccl_qualify import ENV

TIMEOUT = 900
PYTHON = "/home/anaconda3/envs/dsv4_bf16/bin/python3"
def runtime_env(python):
    prefix = str(PurePosixPath(python).parent.parent)
    return ENV + "export PATH=" + shlex.quote(prefix + "/bin") + ":$PATH; " + (
        "export LD_LIBRARY_PATH=" + shlex.quote(prefix + "/lib") + ":${LD_LIBRARY_PATH:-}; "
        "export OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1; ")


RUNTIME_ENV = runtime_env(PYTHON)


def emit(row):
    print(json.dumps(row, allow_nan=False), flush=True)


def command(client, argv, timeout, python=PYTHON, log=None):
    shell = runtime_env(python) + "exec " + shlex.join(argv)
    stdin, out, err = client.exec_command("bash -c " + shlex.quote(shell), timeout=timeout)
    stdin.close()
    raw, errors = out.read(), err.read()
    code = out.channel.recv_exit_status()
    if log is not None:
        log.with_suffix(".stdout").write_bytes(raw)
        log.with_suffix(".stderr").write_bytes(errors)
    assert code == 0, "REMOTE_PREPARATION_FAILED"
    return json.loads(raw)


def deploy(client, remote, archive, digest, revision, tree, python, log):
    helper = Path(__file__).with_name("remote_deep_tilexr_runtime.py")
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(60)
        try:
            sftp.mkdir(remote, mode=0o700)
        except OSError:
            sftp.stat(remote)
        sftp.put(str(archive), remote + "/runtime.tar.gz")
        sftp.put(str(helper), remote + "/runtime.py")
    return command(client, [python, remote + "/runtime.py", "deploy", remote, revision, tree, digest], 120, python, log)


def execute(node, client, remote, bootstrap, root, config, python):
    argv = ["timeout", "-k", "20", str(TIMEOUT), python, "-m", "torch.distributed.run",
            "--nnodes=8", "--nproc-per-node=8", "--node-rank=" + str(node),
            "--master-addr=" + bootstrap, "--master-port=49870", "--max-restarts=0",
            remote + "/source/tests/tilexr_urma_bench/run.py", "--build", remote + "/build",
            "--output", remote + "/results", "--bs", *map(str, config["bs"]), "--hidden", "5120",
            "--warmup", str(config["warmup"]), "--samples", str(config["samples"])]
    # Remote exclusive marker prevents replay even if the local launch receipt was lost.
    shell = (runtime_env(python) + "mkdir " + shlex.quote(remote + "/launch-once") + " || exit 73\n"
             + "exec " + shlex.join(argv) + " >" + shlex.quote(remote + f"/node{node}.stdout.log")
             + " 2>" + shlex.quote(remote + f"/node{node}.stderr.log"))
    stdin, out, err = client.exec_command("bash -c " + shlex.quote(shell), timeout=TIMEOUT + 40)
    stdin.close()
    raw, errors = out.read(), err.read()
    code = out.channel.recv_exit_status()
    (root / f"node{node}-launcher.stdout").write_bytes(raw)
    (root / f"node{node}-launcher.stderr").write_bytes(errors)
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(45)
        for suffix in ("stdout", "stderr"):
            try:
                sftp.get(remote + f"/node{node}.{suffix}.log", str(root / f"node{node}.{suffix}.log"))
            except FileNotFoundError:
                pass
    (root / f"node{node}-exit.json").write_text(json.dumps({"exit_code": code}))
    return code


def collect(client, remote, root, config):
    cases = []
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(45)
        for bs in config["bs"]:
            for grouped in (False, True):
                name = f"bs{bs}-h5120-write-" + ("group32p" if grouped else "flat64p")
                with sftp.open(remote + "/results/" + name + "/result.json", "rb") as stream:
                    result = json.load(stream)
                assert result["status"] == result["data_and_guard"] == "PASS"
                assert result["world"] == 64 and result["samples"] == config["samples"] and result["warmup"] == config["warmup"]
                assert (result["aiv_cores"], result["owner_sqs"], result["sq_per_core"], result["pack"],
                        result["tokens_per_doorbell"], result["plane"]) == (16, 64, 4, 1, 8, "clos_only")
                assert result["case"] == {"bs": bs, "hidden": 5120, "grouped": grouped, "row_bytes": 10240}
                assert len(result["ledger"]) == 64 and len(result["rounds"]) == config["samples"]
                expected = 56 * 6 * bs * 10240
                assert all(row["payload_bytes"] == expected for row in result["rounds"])
                (root / (name + ".json")).write_text(json.dumps(result), encoding="utf-8")
                cases.append({"bs": bs, "grouped": grouped, "status": "PASS",
                              "GBps_per_rank": result["bandwidth_GBps_per_rank"],
                              "elapsed_us": result["slowest_rank_us"],
                              "clock_precision_ns": result["clock_precision_ns"],
                              **{key: result["rounds"][0][key] for key in ("wqes", "doorbells", "cqes")}})
    return cases


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    options = json.loads(parser.parse_args().args_file.read_text())
    revision, tree = options["revision"], options["tree"]
    python = options.get("python", PYTHON)
    assert python in (PYTHON, "/home/anaconda3/envs/lmy_kimi_a5/bin/python3")
    assert re.fullmatch(r"[0-9a-f]{40}", revision) and re.fullmatch(r"[0-9a-f]{40}", tree)
    mode = options.get("mode", "functional")
    configurations = {
        "functional": {"bs": [32], "warmup": 1, "samples": 1},
        "performance": {"bs": [64, 128], "warmup": 10, "samples": 10},
        "bs512": {"bs": [512], "warmup": 10, "samples": 10},
    }
    assert mode in configurations
    config = configurations[mode]
    expected = len(config["bs"]) * 2
    root = Path.cwd() / "urma-bench" / revision / ("pod-deep-tilexr-" + mode)
    root.mkdir(parents=True, exist_ok=True)
    assert not (root / "launch.json").exists(), "ALREADY_LAUNCHED_INSPECT_RECEIPT"
    build_root = root.with_name("pod-deep-tilexr-build")
    report = json.loads((build_root / "build-summary.json").read_text())
    assert report["status"] == "PASS" and report["revision"] == revision and report["tree"] == tree
    assert report.get("python", PYTHON) == python, "BUILD_PYTHON_MISMATCH"
    logging.disable(logging.CRITICAL)
    old = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(old / "urma-bench/ssh-deps"))
    connected = {}
    stage = "connect"
    try:
        clients = connect_hosts(connected)
        source = "/tmp/mega-moe-ceab9981-deep-tilexr-" + revision[:8]
        remote = "/tmp/mega-moe-ceab9981-deep-" + mode + "-" + revision[:8]
        stage = "package"
        with clients[4].open_sftp() as sftp:
            sftp.put(str(Path(__file__).with_name("remote_deep_tilexr_runtime.py")), source + "/runtime.py")
        packed = command(clients[4], [python, source + "/runtime.py", "pack", source, revision, tree], 120, python, root / "package")
        archive = root / "runtime.tar.gz"
        with clients[4].open_sftp() as sftp:
            sftp.get_channel().settimeout(60)
            sftp.get(source + "/runtime.tar.gz", str(archive))
        assert sha256(archive.read_bytes()).hexdigest() == packed["sha256"]
        stage = "deploy"
        with ThreadPoolExecutor(max_workers=8) as pool:
            deployments = list(pool.map(lambda p: deploy(p[1], remote, archive, packed["sha256"], revision, tree, python, root / f"deploy-node{p[0]}"), enumerate(clients)))
            assert all(row.get("status") == "PASS" and row.get("artifacts_match") and row.get("extension_import") for row in deployments)
            (root / "deploy.json").write_text(json.dumps(deployments))
            stage = "idle_before_launch"
            check_idle(clients, wait_seconds=0)
            with (root / "launch.json").open("x") as stream:
                json.dump({"revision": revision, "tree": tree, "cases": expected, "config": config,
                           "utc": datetime.now(timezone.utc).isoformat(), "sha256": packed["sha256"]}, stream)
            stage = "benchmark"
            emit({"stage": stage, "ranks": 64, "cases": expected, "config": config, "launches_per_node": 1, "revision": revision})
            bootstrap = credentials()[0][0]
            codes = list(pool.map(lambda p: execute(*p, remote, bootstrap, root, config, python), enumerate(clients)))
        (root / "node-exits.json").write_text(json.dumps(codes))
        assert codes == [0] * 8, "BENCHMARK_NODE_FAILED"
        stage = "collect"
        cases = collect(clients[0], remote, root, config)
        summary = {"revision": revision, "status": "PASS", "passed": len(cases), "cases": cases}
        (root / "summary.json").write_text(json.dumps(summary))
        emit(summary)
        return 0
    except Exception as error:
        failure = {"stage": stage, "error_type": type(error).__name__, "revision": revision}
        (root / "failure.json").write_text(json.dumps(failure))
        emit(failure)
        return 2
    finally:
        for client in connected.values():
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())

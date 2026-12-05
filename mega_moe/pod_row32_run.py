#!/usr/bin/env python3
"""部署固定构建，执行 WRITE CQ 诊断和进程内矩阵。"""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from itertools import product
import argparse
import json
import logging
from pathlib import Path
import shlex
import sys

import pod_hidden5120_merge as transport
from pod_common import credentials
from pod_ep64_mte_read import connect_hosts, read_json
from pod_ep64_read import check_idle
from pod_hccl_qualify import ENV

TIMEOUT = 14400
HIDDEN = (2048, 2560, 3584, 4096, 5120, 7168, 8192, 10240)


def emit(row):
    print(json.dumps(row, allow_nan=False), flush=True)


def command(client, argv, timeout):
    stdin, out, err = client.exec_command(shlex.join(argv), timeout=timeout)
    stdin.close()
    raw, errors = out.read(), err.read()
    code = out.channel.recv_exit_status()
    if code or errors:
        raise RuntimeError("REMOTE_COMMAND_FAILED")
    return raw


def execute(node, client, remote, bootstrap, root, diagnostic):
    label = "cq" if diagnostic else "matrix"
    argv = ["timeout", "-k", "10", str(TIMEOUT), "python3",
            remote + "/source/tools/urma_coalesce_bench/run_batch_matrix.py",
            "--build", remote + "/sgl-build", "--output", remote + "/results",
            "--node-index", str(node), "--comm-ip", bootstrap, "--port", "49600" if diagnostic else "49700",
            "--directions", "write", "--timeout", str(TIMEOUT - 30)]
    if diagnostic:
        argv.append("--cq-diagnostic")
    env = (ENV + f'export LD_LIBRARY_PATH="{remote}/install-off/lib:${{LD_LIBRARY_PATH:-}}"; '
           + "export TILEXR_UDMA_ATTACH_EXISTING_RA=1 TILEXR_CLOCK_TRANSPORT=mte; ")
    shell = env + "exec " + shlex.join(argv) + " 2>" + shlex.quote(remote + f"/{label}-node{node}.stderr")
    stdin, out, err = client.exec_command("bash -c " + shlex.quote(shell), timeout=TIMEOUT + 20)
    stdin.close()
    rows = {}
    with (root / f"{label}-node{node}.jsonl").open("w", encoding="utf-8") as log:
        for line in out:
            log.write(line)
            log.flush()
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("node") == node and "name" in row:
                rows[row["name"]] = row
    err.read()
    return out.channel.recv_exit_status(), rows


def collect(client, remote, root, nodes, diagnostic):
    specs = [(128, 5120, "mem", grouped) for grouped in (False, True)] if diagnostic else product(
        (64, 128, 32, 256, 512), HIDDEN, ("mem", "fullmesh"), (False, True))
    folder = "write_cq_timing" if diagnostic else "write"
    verified = []
    target = root / folder
    target.mkdir(exist_ok=True)
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(45)
        for index, (bs, hidden, backend, grouped) in enumerate(specs, 1):
            mode = "group" if grouped else "flat"
            name = f"bs{bs}-h{hidden}-write-{backend}-{mode}"
            assert all(rows.get(name, {}).get("passed") is True for _, rows in nodes), name
            with sftp.open(f"{remote}/results/{folder}/{name}/result.json", "rb") as stream:
                result = json.load(stream)
            assert result["world"] == 64 and result["warmup"] == 10 and result["samples"] == 25
            case = result["case"]
            assert (case["six"], case["two"], case["aiv_cores"], case["pack"]) == (24, 8, 32, 1)
            assert case["hidden"] == hidden and case["local_backend"] == backend
            assert case["rank_group_size"] == (32 if grouped else 64)
            assert result["alignment"] == "sleep_at_same_stream"
            assert result["payload_bytes"]["total"] == 63 * 6 * bs * hidden * 2
            (target / f"{index:03}.json").write_text(json.dumps(result), encoding="utf-8")
            row = [bs, hidden, backend, mode, result["bandwidth_gb_s_per_rank"]["total"]["mean"],
                   result["slowest_rank_us"]["mean"]]
            if diagnostic:
                timing = result["cq_timing"]
                row.extend([timing["cq_sum_us"], timing["phase_cq_us"]])
            verified.append(row)
    assert all(code == 0 for code, _ in nodes)
    return verified


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    options = read_json(parser.parse_args().args_file)
    revision = options["revision"]
    root = Path.cwd() / "urma-bench" / revision / "pod-row32-run"
    root.mkdir(parents=True, exist_ok=True)
    prior = root.with_name("pod-row32-build")
    report = read_json(prior / "host0-build.stdout.json")
    assert report["status"] == "PASS" and report["revision"] == revision and report["tree"] == options["tree"]
    logging.disable(logging.CRITICAL)
    previous = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(previous / "urma-bench" / "ssh-deps"))
    connected = {}
    stage = "connect"
    try:
        clients = connect_hosts(connected)
        check_idle(clients, wait_seconds=0)
        source = "/tmp/mega-moe-ceab9981-row32-build-" + revision[:8]
        remote = "/tmp/mega-moe-ceab9981-row32-run-" + revision[:8]
        stage = "package"
        pack = """import hashlib,json,pathlib,tarfile,sys
r=pathlib.Path(sys.argv[1])
summary=json.loads((r/'build-summary.json').read_text())
assert summary['status']=='PASS' and summary['revision']==sys.argv[2]
a=r/'row32-runtime.tar.gz'
with tarfile.open(a,'w:gz') as t:
 for p in ('install-off','sgl-build/urma_bench','sgl-build/urma_coalesce_kernel.o','source/tools/urma_coalesce_bench/run.py','source/tools/urma_coalesce_bench/run_batch_matrix.py'):
  t.add(r/p,arcname=p)
print(json.dumps({'sha256':hashlib.sha256(a.read_bytes()).hexdigest()}))
"""
        digest = json.loads(command(clients[0], ["python3", "-c", pack, source, revision], 120))["sha256"]
        archive = root / "row32-runtime.tar.gz"
        with clients[0].open_sftp() as sftp:
            sftp.get_channel().settimeout(60)
            sftp.get(source + "/" + archive.name, str(archive))
        assert sha256(archive.read_bytes()).hexdigest() == digest
        transport.REMOTE = remote
        stage = "deploy"
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda client: transport.deploy(client, archive, digest), clients))
            bootstrap = credentials()[0][0]
            summaries = {}
            for diagnostic in (True, False):
                label = "cq" if diagnostic else "matrix"
                stage = "idle_before_" + label
                check_idle(clients, wait_seconds=0)
                with (root / f"{label}-launch.json").open("x", encoding="utf-8") as stream:
                    json.dump({"revision": revision, "expected": 2 if diagnostic else 160,
                               "artifact_sha256": digest}, stream)
                stage = label
                emit({"stage": label, "revision": revision, "ranks": 64, "expected": 2 if diagnostic else 160})
                nodes = list(pool.map(lambda pair: execute(*pair, remote, bootstrap, root, diagnostic), enumerate(clients)))
                stage = "collect_" + label
                rows = collect(clients[0], remote, root, nodes, diagnostic)
                summaries[label] = rows
                (root / f"{label}-summary.json").write_text(json.dumps(rows), encoding="utf-8")
                emit({"stage": label, "passed": len(rows), "rows": rows})
        emit({"revision": revision, "status": "PASS", "passed": sum(map(len, summaries.values()))})
        return 0
    except Exception as error:
        (root / "failure.json").write_text(json.dumps({"stage": stage, "error_type": type(error).__name__}), encoding="utf-8")
        emit({"stage": stage, "error_type": type(error).__name__})
        return 2
    finally:
        for client in connected.values():
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())

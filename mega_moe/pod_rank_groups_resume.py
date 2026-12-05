#!/usr/bin/env python3
"""在原矩阵退出后，从同一套产物补跑缺失的用例。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from hashlib import sha256
import json
import logging
from pathlib import Path
import sys
import time

import pod_hidden5120_merge as bench
from pod_common import credentials
from pod_ep64_mte_read import connect_hosts, read_json
from pod_ep64_read import check_idle


def await_original(receipt):
    deadline = time.monotonic() + 4000
    while time.monotonic() < deadline:
        try:
            result = read_json(receipt)
        except (FileNotFoundError, ValueError):
            result = {}
        if result.get("status") == "EXITED":
            if result.get("exit_code") not in (0, 2):
                raise RuntimeError("原矩阵未正常退出")
            return
        if result.get("status") not in (None, "STARTING", "RUNNING"):
            raise RuntimeError("原矩阵终止状态不允许复用")
        time.sleep(5)
    raise TimeoutError("等待原矩阵退出超时")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    args = parser.parse_args()
    options = read_json(args.args_file)
    bench.configure_rank_groups(options["revision"], options["tree"])
    logging.disable(logging.CRITICAL)
    original_root = bench.ROOT
    original_cases = bench.CASES
    common_matrix = bench.MATRIX[:bench.MATRIX.index("--bs")]
    resume_root = original_root / "resume-2"
    state = Path("runs/pod-hidden5120-rank-groups-single-12/2/execution/execution.json")
    previous = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(previous / "urma-bench/ssh-deps"))
    connected = {}
    stage = "wait_for_original"
    try:
        await_original(state)
        original = read_json(original_root / "summary.json")
        plan = read_json(original_root / "launch.json")
        report = read_json(original_root / "host0-build.stdout.json")
        assert plan == {"revision": bench.REVISION, "cases": original_cases}
        assert original["summary"]["expected"] == len(original_cases)
        assert original["summary"]["revision"] == report["revision"] == bench.REVISION
        assert report["status"] == "PASS"
        results = {row[0]: row for row in original["cases"]}
        assert len(results) == original["summary"]["passed"] == len(original["cases"])
        assert all(1 <= index <= len(original_cases) for index in results)
        missing = [index for index in range(1, len(original_cases) + 1) if index not in results]
        resume_root.mkdir(exist_ok=False)
        bench.emit({"stage": "original_complete", "passed": sorted(results), "retry": missing})
        if missing:
            digest = sha256((original_root / "sgl-runtime.tar.gz").read_bytes()).hexdigest()
            assert digest == report["builds"][0]["archive_sha256"]
            stage = "connect"
            clients = connect_hosts(connected)
            bootstrap = credentials()[0][0]
            with ThreadPoolExecutor(max_workers=8) as pool:
                for index in missing:
                    name = original_cases[index - 1]
                    _, bs, direction, *_ = name.split("-")
                    sync = name.rsplit("-", 1)[-1]
                    bench.ROOT = resume_root / f"case-{index}"
                    bench.ROOT.mkdir()
                    bench.CASES = [name]
                    bench.PORT = 48800 + 4 * (index - 1)
                    bench.RUN_TIMEOUT = bench.CASE_TIMEOUT + 35
                    bench.MATRIX = [*common_matrix, "--bs", bs[2:], "--directions", direction,
                                    "--builders", "single", "--packs", "1", "--rank-sync", sync]
                    remote_results = f"resume-2-case-{index}"
                    stage = "wait_for_cards"
                    check_idle(clients, wait_seconds=120)
                    stage = "benchmark"
                    launch = partial(bench.run_node, bootstrap=bootstrap, results_dir=remote_results)
                    nodes = list(pool.map(lambda pair: launch(*pair), enumerate(clients)))
                    stage = "collect"
                    rows = bench.collect(clients[0], nodes, results_dir=remote_results)
                    if len(rows) == 1:
                        results[index] = [index, *rows[0][1:]]
                    (resume_root / "partial.json").write_text(
                        json.dumps(list(results.values())), encoding="utf-8")
        failed = [index for index in missing if index not in results]
        result = {"revision": bench.REVISION, "passed": len(results), "failed": failed,
                  "cases": [results[index] for index in sorted(results)]}
        (resume_root / "summary.json").write_text(json.dumps(result), encoding="utf-8")
        bench.emit(result)
        return 2 if failed else 0
    except Exception as error:
        bench.emit({"stage": stage, "error_type": type(error).__name__})
        return 2
    finally:
        for client in connected.values():
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())

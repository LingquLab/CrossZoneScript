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
from pod_common import connect, credentials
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


def node_summaries(root, cases):
    nodes = []
    for node in range(8):
        summaries = {}
        path = root / f"node{node}-stdout.jsonl"
        if path.is_file():
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if (isinstance(row, dict) and row.get("node") == node and row.get("name") in cases
                        and isinstance(row.get("passed"), bool)):
                    summaries[row["name"]] = row
        nodes.append((None, summaries))
    return nodes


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
    resume_root = original_root / "resume-4"
    state = Path("runs/pod-hidden5120-rank-groups-single-12/2/execution/execution.json")
    prior_retry = Path("runs/pod-hidden5120-rank-groups-single-resume/2/execution/execution.json")
    previous = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(previous / "urma-bench/ssh-deps"))
    connected = {}
    stage = "wait_for_original"
    try:
        await_original(state)
        await_original(prior_retry)
        plan = read_json(original_root / "launch.json")
        report = read_json(original_root / "host0-build.stdout.json")
        assert plan == {"revision": bench.REVISION, "cases": original_cases}
        assert report["status"] == "PASS" and report["revision"] == bench.REVISION
        stage = "read_original"
        original_summary = original_root / "summary.json"
        if original_summary.is_file():
            original = read_json(original_summary)
            assert original["summary"]["expected"] == len(original_cases)
            assert original["summary"]["revision"] == bench.REVISION
            original_rows = original["cases"]
            assert original["summary"]["passed"] == len(original_rows)
        else:
            stage = "recover_original"
            failure_path = original_root / "failure.json"
            if failure_path.is_file():
                failure = read_json(failure_path)
                bench.emit({"stage": "original_failure", "failed_stage": failure["stage"],
                            "error_type": failure["error_type"]})
            nodes = node_summaries(original_root, original_cases)
            assert all(set(summaries) == set(original_cases) for _, summaries in nodes)
            passed_at_all_nodes = {
                index for index, name in enumerate(original_cases, 1)
                if all(summaries[name]["passed"] for _, summaries in nodes)
            }
            connected[0] = connect(0)
            original_rows = bench.collect(connected[0], nodes, recover=True)
            assert {row[0] for row in original_rows} == passed_at_all_nodes, "原通过用例结果未完整读回"
        results = {row[0]: row for row in original_rows}
        assert len(results) == len(original_rows)
        for prior_root in (original_root / "resume-2", original_root / "resume-3"):
            prior_summary = prior_root / "summary.json"
            prior_partial = prior_root / "partial.json"
            if prior_summary.is_file():
                result = read_json(prior_summary)
                assert result["revision"] == bench.REVISION and result["passed"] == len(result["cases"])
                results.update((row[0], row) for row in result["cases"])
            elif prior_partial.is_file():
                results.update((row[0], row) for row in read_json(prior_partial))
        assert all(1 <= index <= len(original_cases) for index in results)
        missing = [index for index in range(1, len(original_cases) + 1) if index not in results]
        assert set(missing).issubset(options["retry_cases"]), "补跑范围包含未经确认的用例"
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
                    bench.PORT = 49000 + 4 * (index - 1)
                    bench.RUN_TIMEOUT = bench.CASE_TIMEOUT + 35
                    bench.MATRIX = [*common_matrix, "--bs", bs[2:], "--directions", direction,
                                    "--builders", "single", "--packs", "1", "--rank-sync", sync]
                    remote_results = f"resume-4-case-{index}"
                    stage = "wait_for_cards"
                    check_idle(clients, wait_seconds=120)
                    stage = "benchmark"
                    bench.emit({"stage": stage, "index": index})
                    launch = partial(bench.run_node, bootstrap=bootstrap, results_dir=remote_results)
                    nodes = list(pool.map(lambda pair: launch(*pair), enumerate(clients)))
                    stage = "collect"
                    rows = bench.collect(clients[0], nodes, results_dir=remote_results, recover=True)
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

"""Run EP32 sender-planning cases and compare stage timing for matching traces."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import time

import retest_two_groups
from rdma_send_comparison import sender_stats


def case_path(destination, bs, revision):
    return destination / f"replicate4-rdma-two-groups-bs{bs}-{revision[:7]}-83-86"


def summarize(pool, destination, args, bs, report):
    baseline = args["baseline_revision"]
    candidate = args["revision"]
    previous = json.loads((case_path(destination, bs, baseline) / "summary.json").read_text(encoding="utf-8"))
    route = report["route_sha256"]
    assert previous["route_sha256"] == route
    before = sender_stats(pool, baseline, bs, route, f"full-bs{bs}-f50-" + args["baseline_tag"])
    after = sender_stats(pool, candidate, bs, route, f"full-bs{bs}-f50-" + args["run_tag"])
    assert before["tokens_per_host"] == after["tokens_per_host"]
    result = dict(bs=bs, baseline=baseline, candidate=candidate, route_sha256=route,
                  before=before, after=after)
    path = case_path(destination, bs, candidate) / "sender-planning-comparison.json"
    path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    columns = ("planning", "wqe_metadata", "submit", "cq_wait", "rank_span")
    return [bs, before["tokens_per_host"],
            [[round(row[key]["round_max"]["mean_us"], 3) for key in columns] for row in (before, after)],
            [round(row["planning"]["all"]["mean_us"], 3) for row in (before, after)]]


def main(args):
    destination = Path(args["destination"])
    assert destination.is_absolute()
    destination.mkdir(parents=True, exist_ok=True)
    baseline = args.get("baseline_revision")
    if baseline:
        deadline = time.monotonic() + args.get("baseline_wait", 0)
        expected = [case_path(destination, bs, baseline) / "summary.json" for bs in args["batch_sizes"]]
        while not all(path.is_file() for path in expected):
            assert time.monotonic() < deadline, "Baseline artifacts did not arrive"
            time.sleep(10)
    results = []
    with ThreadPoolExecutor(2) as pool:
        for bs in args["batch_sizes"]:
            path = case_path(destination, bs, args["revision"]) / "summary.json"
            if args.get("stats_only") or (args.get("resume") and path.is_file()):
                report = json.loads(path.read_text(encoding="utf-8"))
            else:
                run = f"full-bs{bs}-f50-" + args["run_tag"]
                report = retest_two_groups.main(dict(
                    args, bs=bs, run_name=run, verify_trace_identity=False,
                    output_layout="receiver_global_expert_order_v1",
                ))
            if baseline:
                results.append(summarize(pool, destination, args, bs, report))
            else:
                results.append([bs, report["verified_ranks"], report["trace_count"],
                                round(report["core_mean_us"], 3), report["coordinator_port"]])
    print(json.dumps(results, separators=(",", ":")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    main(json.loads(parser.parse_args().args_file.read_text(encoding="utf-8")))

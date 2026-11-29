"""Compare the cleaned EP32 implementation against the saved register benchmark."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

import retest_two_groups
from sender_planning_bench import case_path
from rdma_send_comparison import sender_stats


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def main(args):
    destination = Path(args["destination"])
    reference = Path(args["baseline_destination"])
    assert destination.is_absolute() and reference.is_absolute()
    destination.mkdir(parents=True, exist_ok=True)
    baseline, candidate = args["baseline_revision"], args["revision"]
    results = []
    with ThreadPoolExecutor(2) as pool:
        for bs in args["batch_sizes"]:
            previous_dir = case_path(reference, bs, baseline)
            previous = read_json(previous_dir / "summary.json")
            comparison = read_json(previous_dir / "sender-planning-comparison.json")
            assert comparison["candidate"] == baseline
            before = comparison["after"]
            run = f"full-bs{bs}-f50-" + args["run_tag"]
            path = case_path(destination, bs, candidate) / "summary.json"
            if path.is_file():
                report = read_json(path)
            else:
                report = retest_two_groups.main(dict(
                    args, bs=bs, run_name=run, verify_trace_identity=False,
                    output_layout="receiver_global_expert_order_v1",
                ))
            for summary, revision in ((previous, baseline), (report, candidate)):
                assert summary["revision"] == revision and summary["passed"]
                assert summary["clock_aligned"] and summary["verified_ranks"] == 32
                assert (summary["warmup"], summary["measured"], summary["bs"]) == (10, 50, bs)
                assert summary["trace_count"] in (32, 33)
            for key in ("route_sha256", "runtime_revision", "hosts", "rdma_gid_indexes",
                        "output_layout", "payload_distribution", "profile_mode"):
                assert previous[key] == report[key], key
            route = report["route_sha256"]
            assert route == comparison["route_sha256"]
            after = sender_stats(pool, candidate, bs, route, run)
            assert before["tokens_per_host"] == after["tokens_per_host"]
            payload = dict(bs=bs, baseline=previous, candidate=report,
                           baseline_sender=before, candidate_sender=after)
            path.with_name("cleanup-performance.json").write_text(
                json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            row = {}
            for key in ("rank_span", "cq_wait", "doorbell_to_cq", "submit", "planning"):
                row[key] = [
                    [round(item[key][kind]["mean_us"], 3) for kind in ("all", "round_max")]
                    for item in (before, after)
                ]
            results.append(dict(bs=bs, ranks=report["verified_ranks"], traces=report["trace_count"],
                                tokens=after["tokens_per_host"],
                                core_mean_us=[round(item["core_mean_us"], 3) for item in (previous, report)],
                                rank_round_max_p95_us=[round(item["rank_span"]["round_max"]["p95_us"], 3)
                                                       for item in (before, after)], **row))
    print(json.dumps(dict(baseline=baseline, candidate=candidate,
                          green_results=str(destination), cases=results), separators=(",", ":")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    main(read_json(parser.parse_args().args_file))

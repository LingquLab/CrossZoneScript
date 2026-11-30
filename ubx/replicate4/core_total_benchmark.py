"""Run clock-aligned EP32 benchmarks with only per-AIV start and end timestamps."""
import argparse
import json
from pathlib import Path

import retest_two_groups


def main(args):
    destination = Path(args["destination"])
    assert destination.is_absolute()
    destination.mkdir(parents=True, exist_ok=True)
    revision = args["revision"]
    retest_two_groups.TOOLKIT = "/usr/local/Ascend/cann-9.3.0/set_env.sh"
    cases = {}
    for bs in args["batch_sizes"]:
        saved = destination / f"replicate4-rdma-two-groups-bs{bs}-{revision[:7]}-83-86" / "summary.json"
        run_name = f"full-bs{bs}-f50-{args['run_suffix']}"
        report = retest_two_groups.main(dict(
            args, bs=bs, run_name=run_name, profile_mode="core-total", route_mode="replicate4",
            route_blocks_per_round=1, saved_summary=saved if saved.is_file() else None,
        ))
        assert report["revision"] == revision and report["bs"] == bs
        assert report["passed"] and report["clock_aligned"] and report["shared_targets_verified"]
        assert report["verified_ranks"] == 32 and report["profile_mode"] == "core-total"
        assert not report["stage_details_enabled"]
        cases[bs] = dict(
            core_mean_us=round(report["group_stats"]["all"]["mean_us"], 3),
            rank_mean_us=round(report["rank_span"]["mean_us"], 3),
            rank_p95_us=round(report["rank_span"]["p95_us"], 3),
            round_rank_max_mean_us=round(report["round_rank_max"]["mean_us"], 3),
            round_rank_max_p95_us=round(report["round_rank_max"]["p95_us"], 3),
            round_rank_max_us=round(report["round_rank_max"]["max_us"], 3),
            traces=report["trace_count"], port=report["coordinator_port"],
        )
    print(json.dumps(dict(revision=revision, profile_mode="core-total", stage_details_enabled=False,
                          clock_aligned=True, ranks=32, warmup=10, measured=50, cases=cases,
                          green_results=str(destination)), separators=(",", ":")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    main(json.loads(parser.parse_args().args_file.read_text(encoding="utf-8")))

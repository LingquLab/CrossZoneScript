"""Compare complete instrumentation and core entry/exit timing on one EP32 commit."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile

import retest_two_groups


def main(args, *, emit=True):
    destination = Path(args["destination"])
    assert destination.is_absolute()
    revision = args["revision"]
    clock_aligned = args.get("clock_aligned", True)
    hosts = tuple(args.get("hosts", retest_two_groups.DEFAULT_HOSTS))
    retest_two_groups.TOOLKIT = args.get("toolkit", "/usr/local/Ascend/cann-9.3.0/set_env.sh")
    cases = {}
    columns = ("core_mean", "rank_mean", "rank_p95", "round_max_mean", "round_max_p95", "round_max", "traces")
    for bs in args["batch_sizes"]:
        modes = {}
        default_modes = ["core-total", "full"]
        requested_modes = args.get("modes_by_batch", {}).get(str(bs), default_modes)
        assert requested_modes and set(requested_modes) <= set(default_modes)
        assert clock_aligned or requested_modes == ["core-total"]
        suffix = args.get("suffix_by_batch", {}).get(str(bs), args["run_suffix"])
        for mode in requested_modes:
            folder = destination / mode
            folder.mkdir(parents=True, exist_ok=True)
            run_name = f"full-bs{bs}-f50-{suffix}-{mode}"
            saved = folder / retest_two_groups.result_label(bs, revision, hosts) / "summary.json"
            metrics_path = saved.with_name("profile-mode-metrics.json")
            if metrics_path.is_file():
                metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
            else:
                report = retest_two_groups.main(dict(
                    args, bs=bs, run_name=run_name, profile_mode=mode, route_mode="replicate4",
                    route_blocks_per_round=1, destination=str(folder),
                    saved_summary=saved if saved.is_file() else None,
                ))
                totals = report
                if mode == "full":
                    with tempfile.TemporaryDirectory(prefix=".aligned-totals-", dir=folder) as temp:
                        with ThreadPoolExecutor(2) as pool:
                            totals = retest_two_groups.collect_core_total(pool, Path(temp), bs, profile_mode=mode)
                    assert totals["route_sha256"] == report["route_sha256"]
                assert report["revision"] == totals["revision"] == revision
                assert report["bs"] == totals["bs"] == bs
                assert totals["passed"] and totals["clock_aligned"] == clock_aligned
                assert totals["shared_targets_verified"] == clock_aligned
                assert totals["verified_ranks"] == 32 and totals["warmup"] == 10 and totals["measured"] == 50
                assert totals["profile_mode"] == mode and totals["stage_details_enabled"] == (mode == "full")
                metrics = dict(
                    revision=revision, bs=bs, mode=mode, route_sha256=totals["route_sha256"],
                    clock_aligned=clock_aligned,
                    core_mean=round(totals["group_stats"]["all"]["mean_us"], 3),
                    rank_mean=round(totals["rank_span"]["mean_us"], 3),
                    rank_p95=round(totals["rank_span"]["p95_us"], 3),
                    round_max_mean=round(totals["round_rank_max"]["mean_us"], 3),
                    round_max_p95=round(totals["round_rank_max"]["p95_us"], 3),
                    round_max=round(totals["round_rank_max"]["max_us"], 3),
                    traces=report["trace_count"],
                )
                temporary_metrics = metrics_path.with_suffix(".tmp")
                temporary_metrics.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
                temporary_metrics.replace(metrics_path)
            assert (metrics["revision"], metrics["bs"], metrics["mode"]) == (revision, bs, mode)
            assert metrics.get("clock_aligned", True) == clock_aligned
            modes[mode] = metrics
        assert len({metrics["route_sha256"] for metrics in modes.values()}) == 1
        cases[bs] = {mode: [metrics[key] for key in columns] for mode, metrics in modes.items()}
    result = dict(revision=revision, hosts=hosts, clock_aligned=clock_aligned, ranks=32, warmup=10, measured=50,
                  columns=columns, cases=cases, green_results=str(destination))
    if emit:
        print(json.dumps(result, separators=(",", ":")))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    main(json.loads(parser.parse_args().args_file.read_text(encoding="utf-8")))

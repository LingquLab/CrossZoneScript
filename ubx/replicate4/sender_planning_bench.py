"""Run requested BS cases of an EP32 sender-planning revision."""
import argparse
import json
from pathlib import Path

import retest_two_groups


def main(args):
    destination = Path(args["destination"])
    assert destination.is_absolute()
    destination.mkdir(parents=True, exist_ok=True)
    results = []
    for bs in args["batch_sizes"]:
        run = f"full-bs{bs}-f50-" + args["run_tag"]
        report = retest_two_groups.main(dict(
            args, bs=bs, run_name=run, verify_trace_identity=False,
            output_layout="receiver_global_expert_order_v1",
        ))
        results.append([bs, report["verified_ranks"], report["trace_count"],
                        round(report["core_mean_us"], 3), report["coordinator_port"]])
    print(json.dumps(results, separators=(",", ":")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    main(json.loads(parser.parse_args().args_file.read_text(encoding="utf-8")))

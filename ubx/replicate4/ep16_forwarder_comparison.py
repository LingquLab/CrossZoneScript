"""Benchmark 16 EP16 forwarders and compare their transfer windows to 40."""
import argparse
import json
from pathlib import Path
import shlex

import benchmark
import ep16_performance


REFERENCE = "158e940951c4b57116bd0189dad30756a8aa587e"
REFERENCE_EVENTS = {32: 2262050, 64: 3720912, 128: 6553060, 256: 12198678}


def bandwidth(host, revision, forwarders, counts):
    payload = Path(__file__).with_name("ep16_transfer_bandwidth_remote.py").read_bytes()
    parameters = json.dumps(dict(revision=revision, forwarders=forwarders, counts=counts))
    command = shlex.join(["python3", "-", f"/root/ubx-ep16-full-{revision[:7]}", parameters])
    result = json.loads(benchmark.ssh(host, command, payload=payload, timeout=150, stage="EP16 transfer statistics"))
    assert result["revision"] == revision and result["samples"] == 800
    return result["cases"]


def run(args):
    report = ep16_performance.run(dict(args, profile_mode="full"))
    sizes = args["batch_sizes"]
    cases = report["cases"]
    current = bandwidth(report["host"], report["revision"], 16, {bs: cases[bs][4] for bs in sizes})
    reference = bandwidth(report["host"], REFERENCE, 40, {bs: REFERENCE_EVENTS[bs] for bs in sizes})
    comparison = {}
    for bs in sizes:
        active, prior = current[str(bs)], reference[str(bs)]
        assert (active["remote_rows"], active["all_rows"]) == (prior["remote_rows"], prior["all_rows"])
        comparison[bs] = dict(sender16=active["stages"][0], sender40=prior["stages"][0])
    result = dict(revisions=[report["revision"], REFERENCE], profile_mode="full",
                  latency_columns=report["columns"][:4], latency_us={bs: cases[bs][:4] for bs in sizes},
                  forwarding_columns=["window_mean_us", "remote_payload_GBps_per_rank"],
                  forwarding=comparison, directory=report["green_results"])
    (Path(args["destination"]) / "forwarder-comparison.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_bytes())
    print(json.dumps(run(args), separators=(",", ":")))

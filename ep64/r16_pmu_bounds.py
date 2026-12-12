"""Bound R16's BS64 median using every PMU sample, including ranks without a clock sidecar."""
import argparse
import csv
import hashlib
import json
import os
import shlex
import statistics
import sys
from pathlib import Path

SOURCE = {
    "tests/test_mega_moe.py": "303e3dc7f32d85b6dd937045bd648d307e51cdb95ea1c2a5123c4d27ede63930",
    "deep_gemm/mega/clock_align.py": "7356e9b21f6404629daef4549aed8061dc4933f118a48d268673f176907e3602",
    "deep_gemm/testing/bench.py": "2d465432793ff48a0a84ce0b7c72d269b0c5fbeb50d327244b823f6f04b973e7",
}


def read_node(output, checkout, node):
    for filename, digest in SOURCE.items():
        assert hashlib.sha256((checkout / filename).read_bytes().replace(b'\r\n', b'\n')).hexdigest() == digest
    case, = output.glob("case*_bs64_shared1")
    ranks = {}
    for rank in range(node * 8, node * 8 + 8):
        with (case / f"rank{rank:04d}_msprof.csv").open(newline="") as f:
            rows = list(csv.DictReader(f))
        assert [int(row["iteration"]) for row in rows] == list(range(1,31))
        assert len({row["task_id"] for row in rows}) == 30
        start = [int(row["start_ns"]) for row in rows]
        end = [int(row["end_ns"]) for row in rows]
        durations = [b-a for a,b in zip(start,end)]
        assert all(b <= a for b,a in zip(end,start[1:]))
        assert all(ns > 0 and float(row["duration_us"]) == ns/1000 for ns,row in zip(durations,rows))
        signature = None
        clocks = case / f"rank{rank:04d}_clock_samples.json"
        if clocks.is_file():
            saved = json.loads(clocks.read_text())
            assert saved["clock_align"] and saved["timer"] == 0 and saved["measured"] == 30
            samples = saved["samples"]
            sequence = [(s["reference_cycle"],s["release_skew_cycles"]) for s in samples]
            assert len(sequence) == 30 and all(a[0] < b[0] for a,b in zip(sequence,sequence[1:]))
            assert all(s["release_cycle"] >= s["reference_cycle"] and s["release_skew_cycles"] >= 0 for s in samples)
            signature = hashlib.sha256(json.dumps(sequence).encode()).hexdigest()
        ranks[rank] = [durations, signature]
    return ranks


def median_bounds(aligned, missing):
    # Every actual fleet maximum dominates the aligned ranks in its iteration.
    # Its 30 observations also select 30 distinct entries from this pooled multiset.
    known = [max(values) for values in zip(*aligned, strict=True)]
    count = len(known)
    lower = max(statistics.median(row) for row in [known, *missing])
    pooled = known + [ns for rank in missing for ns in rank]
    upper = statistics.median(sorted(pooled)[-count:])
    return lower, upper


def main(args_file):
    from native_screen_checkpoint import BASE, CANDIDATE, LABELS, RUN
    root = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    state = json.loads((root / RUN / "state.json").read_text(encoding="utf-8-sig"))
    assert (state["candidate"],state["base"],state["stage"]) == (CANDIDATE,BASE,"failed:comparison")
    assert "failed:latency-"+LABELS[0] in state["failures"]
    candidate = state["latency_us"][LABELS[1]]["64"]
    assert state["correctness"][LABELS[1]] == dict(reference="DeepEP + grouped GEMMs",ranks=64,bs=[64],routing="balanced")
    execution = args_file.parent.parents[2] / ("ep64-"+RUN) / "1" / "execution"
    manifest = execution / (RUN+".json")
    sys.argv = [sys.argv[0], "--args-file", str(manifest)]
    import resume
    assert (resume.cfg["run"], resume.candidate, resume.base) == (RUN,CANDIDATE,BASE)
    endpoint, = [case for case in resume.cfg["comparison"] if case["label"] == LABELS[0]]
    assert endpoint["kind"] == "latency" and endpoint["route"] == "native-mte"
    script = Path(__file__).read_text(encoding="utf-8")
    folder = resume.run_output+"/latency-"+LABELS[0]
    def fetch(i):
        command = shlex.join([resume.cfg["python"],"-c",script,"--node",folder,endpoint["checkout"],str(i)])
        rc, output = resume.run_node(i,resume.docker(command),80)
        if rc:
            raise RuntimeError(f"R16 PMU or clock evidence failed validation on node {i}, rc={rc}")
        rows = json.loads(output.strip().splitlines()[-1])
        assert set(map(int,rows)) == set(range(i*8,i*8+8))
        return rows
    resume.client = resume.connect()
    try:
        parts = resume.many(fetch)
    finally:
        resume.client.close()
    ranks = {int(rank):row for part in parts for rank,row in part.items()}
    assert set(ranks) == set(range(64))
    missing = sorted(i for i,(_,signature) in ranks.items() if signature is None)
    signatures = {signature for _,signature in ranks.values() if signature is not None}
    assert len(signatures) == 1
    lo,hi = median_bounds([values for values,sig in ranks.values() if sig], [ranks[i][0] for i in missing])
    candidate_ns = candidate["p50"] * 1000
    # The stored candidate median was rounded to 0.001 us. Allow half a nanosecond either way.
    gain_lo, gain_hi = (lo-candidate_ns-0.5)/1000, (hi-candidate_ns+0.5)/1000
    outcome = "inconclusive"
    if gain_hi < 2:
        outcome = "below_threshold"
    elif gain_lo >= 2:
        outcome = "at_least_threshold"
    print(json.dumps(dict(archive=RUN, candidate=CANDIDATE, bs=64, source_verified=True,
                          pmu_ranks=len(ranks), samples_per_rank=30, matching_collective_clock_files=len(ranks)-len(missing),
                          missing_clock_ranks=missing, candidate_bs64_us=candidate, baseline_p50_bounds_us=[lo/1000,hi/1000],
                          gain_p50_bounds_us=[round(gain_lo,4),round(gain_hi,4)], threshold_us=2, outcome=outcome)))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--node"]:
        print(json.dumps(read_node(Path(sys.argv[2]),Path(sys.argv[3]),int(sys.argv[4]))))
    else:
        parser = argparse.ArgumentParser()
        parser.add_argument("--args-file",required=True,type=Path)
        main(parser.parse_args().args_file)

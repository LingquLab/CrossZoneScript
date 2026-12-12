"""Recover an R16 baseline only from complete, clock-aligned BS64 rank files."""
import json
import shlex

from native_screen_checkpoint import BASE, CANDIDATE, LABELS, RUN

NATIVE = "03a7fc0635941c502278352ea5e519f19180b07b"
INVENTORY = """import json, re, sys
from pathlib import Path
root = Path(sys.argv[1])
ranks = range(int(sys.argv[2])*8, (int(sys.argv[2])+1)*8)
cases = list(root.glob('case*_bs64_shared1'))
log = root / 'worker.log'
head = ''
if log.is_file():
    with log.open('rb') as f:
        head = f.read(131072).decode(errors='replace')
passed = bool(re.search(r'\\bPASS\\s*$', head, re.M))
def present(suffix):
    if len(cases) != 1:
        return 0
    return sum((cases[0] / f'rank{r:04d}_{suffix}').is_file() for r in ranks)
print(json.dumps(dict(reference_passed=passed, cases=len(cases), csv=present('msprof.csv'), clocks=present('clock_samples.json'))))
"""


def recovered_baseline(run, snapshot, node_files, collect):
    assert snapshot["candidate"] == CANDIDATE and snapshot["base"] == BASE
    expected = {"reference_passed": True, "cases": 1, "csv": 8, "clocks": 8}
    assert len(node_files) == 8
    if not all(files == expected for files in node_files):
        return dict(archive=run, files=node_files)
    # The same collector used by the latency job checks iterations, durations and all 64 clock sequences.
    return dict(archive=run, files=node_files, baseline_bs64_us=collect())


def main():
    import resume as bench
    assert (bench.cfg["run"], bench.cfg["candidate"], bench.cfg["base"]) == (RUN, CANDIDATE, BASE)
    runs = bench.root
    state = json.loads((runs / RUN / "state.json").read_text(encoding="utf-8-sig"))
    assert state["stage"] == "failed:comparison" and "failed:latency-" + LABELS[0] in state["failures"]
    candidate = state["latency_us"][LABELS[1]]["64"]
    check = state["correctness"][LABELS[1]]
    assert check["ranks"] == 64 and check["bs"] == [64] and check["routing"] == "balanced"
    result = dict(candidate=CANDIDATE, historical=NATIVE, candidate_bs64_us=candidate, archives=[])
    bench.client = bench.connect()
    try:
        for name in (RUN, RUN + "-clock-retry"):
            state_file = runs / name / "state.json"
            if not state_file.exists():
                continue
            saved = json.loads(state_file.read_text(encoding="utf-8-sig"))
            assert saved["candidate"] == CANDIDATE and saved["base"] == BASE
            folder = "/tmp/dg-" + name + "/latency-" + LABELS[0]
            def read(node, script, args):
                cmd = shlex.join([bench.cfg["python"], "-c", script, *args])
                rc, output = bench.run_node(node, bench.docker(cmd), 60)
                if rc:
                    raise RuntimeError(f"archive read failed on node {node}, rc {rc}")
                return output.strip().splitlines()[-1]
            inventory = bench.many(lambda i: json.loads(read(i, INVENTORY, [folder, str(i)])))
            def collect():
                outputs = bench.many(lambda i: read(i, bench.COLLECT, [folder, "latency", str(i), "64"]))
                return bench.summarize("latency", [64], outputs)[64]
            archive = recovered_baseline(name, saved, inventory, collect)
            result["archives"].append(archive)
            if "baseline_bs64_us" in archive:
                result["paired_gain_us"] = {key: round(value-candidate[key], 3) for key, value in archive["baseline_bs64_us"].items()}
                break
    finally:
        bench.client.close()
    print(json.dumps(result))


if __name__ == "__main__":
    main()

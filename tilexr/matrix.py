"""Partition the pinned upstream matrices without changing case parameters."""
import itertools
import json
from pathlib import Path
import subprocess
import sys
import tempfile

SUITES = ("T1", "T2", "T3", "T4", "T5", "T6", "T7a", "T7b", "T8", "T9")
CLUSTER = {"T6", "T7b", "T8", "T9"}
DISTRIBUTED = CLUSTER | {"T4", "T5"}


def entry(src, suite):
    number = "T7" if suite in ("T7a", "T7b") else suite
    folder, = (src / "tests/moonep_combine_ht/perf_suite").glob(number + "_*")
    return folder / ("run_standalone.py" if suite == "T7a" else "run.py")


def options(suite, msprof=False):
    return ["--dispatch-ep", "64", "--skip-idle-check", "--verify", "first-last"] + (
        ["--msprof", "msprof"] if msprof else [] if suite in CLUSTER else ["--no-msprof"])


def enumerate_cases(src, suite, selectors=()):
    with tempfile.TemporaryDirectory() as temp:
        out = Path(temp) / "matrix"
        cmd = [sys.executable, str(entry(src, suite)), "--binary", sys.executable,
               "--dry-run", "--output", str(out), *options(suite), *selectors]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, check=True)
        name = "manifest.json" if suite in CLUSTER else "cases.json"
        return json.loads((out / name).read_text(encoding="utf-8"))["cases"]


def case_id(case):
    return case.get("case_id") or case["id"]


def make_plan(src, verify=False):
    result = []
    seen = set()
    for suite in SUITES:
        rows = enumerate_cases(src, suite)
        groups = {}
        for row in rows:
            if suite in CLUSTER:
                key = tuple(row["qp_counts"]), row["mode"]
            elif suite in ("T4","T5"):
                key = ("--config", row["config"])
            elif suite == "T3":
                key = ("--intra-cores", str(row["intra_cores"]), "--reducers", str(row["reducers"]), "--chunk", str(row["chunk"]))
            else:
                key = ("--chunks", str(row["chunk"]))
            groups.setdefault(key, []).append(case_id(row))
        for key, ids in groups.items():
            size = 6 if suite in CLUSTER else len(ids)
            for i in range(0, len(ids), size):
                cases = ids[i:i+size]
                selectors = list(itertools.chain.from_iterable(("--case", c) for c in cases)) if suite in CLUSTER else list(key)
                if verify and [case_id(c) for c in enumerate_cases(src, suite, selectors)] != cases:
                    raise ValueError(f"{suite} selector mismatch {selectors}")
                if seen.intersection(cases) or len(set(cases)) != len(cases):
                    raise ValueError("duplicate cases")
                seen.update(cases)
                result.append({"suite":suite, "cases":cases, "selectors":selectors, "number":len(result)+1})
    return result


if __name__ == "__main__":
    from collections import Counter
    plan = make_plan(Path(sys.argv[1]).resolve(), verify=True)
    print(json.dumps({"batches":len(plan), "cases":sum(len(b["cases"]) for b in plan),
                      "suites":dict(Counter(b["suite"] for b in plan for _ in b["cases"]))}))

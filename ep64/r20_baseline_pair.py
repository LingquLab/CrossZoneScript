"""Recover R20's historical BS64 sample or measure a fresh pair after the queued trials."""
import argparse
import json
import shlex
import sys
from pathlib import Path

from native_async_drain import RUN, compare_urma_and_skew, make_plan
from native_receive_owners import qualify, wait_for_previous
from native_saved_tail import BASE, read
from native_simd_ready import R18, R19, R20, R21, R22, R23, previous_winner
from r16_saved_samples import INVENTORY
from reduce_window import followup, gain
from simd_bs64 import run_phase

R24 = ("native-simd-ready-9e2ed69-r24", "9e2ed698ab34c900d7e9d74091b97c0afed0331e", "simd-ready-native-mte")
HISTORICAL = "historical-native-mte"
CANDIDATE = R20[2]
REFERENCE = dict(reference="DeepEP + grouped GEMMs", ranks=64, bs=[64], routing="balanced")


def archived_pair(bench, state):
    pair = {label: state["latency_us"][label]["64"] for label in (CANDIDATE, "upstream-v0")}
    assert all(state["correctness"][label] == REFERENCE for label in pair)
    archives = {}
    bench.client = bench.connect()
    try:
        for name in (RUN, RUN + "-clock-retry"):
            path = bench.root / name / "state.json"
            if not path.is_file():
                continue
            saved = read(path)
            assert (saved["candidate"], saved["base"]) == (R20[1], BASE)
            if HISTORICAL in saved["latency_us"]:
                assert saved["correctness"][HISTORICAL] == REFERENCE
                pair[HISTORICAL] = saved["latency_us"][HISTORICAL]["64"]
                break
            tag = "latency-" + HISTORICAL
            folder = "/tmp/dg-" + name + "/" + tag
            def fetch(node, program, args):
                cmd = shlex.join([bench.cfg["python"], "-c", program, *args])
                rc, output = bench.run_node(node, bench.docker(cmd), 90)
                if rc:
                    raise RuntimeError(f"R20 baseline archive read failed on node {node}, rc={rc}")
                return output.strip().splitlines()[-1]
            files = bench.many(lambda i: json.loads(fetch(i, INVENTORY, [folder, str(i)])))
            archive = archives[name] = dict(stage=saved["stage"], files=files)
            workers = saved.get("failures", {}).get("failed:" + tag, [])
            archive["worker_rc"] = [[item["node"], item["rc"]] for item in workers]
            signatures = ("clock calibration failed", "missed clock-align deadline", "msprof', '--export",
                          "507001", "507015", "507035", "No space left", "HcclAllreduce", "SIGTERM")
            errors = {}
            for item in workers:
                node = item["node"]
                log = path.parent / f"{tag}-{node}.log"
                if log.is_file():
                    text = log.read_text(encoding="utf-8", errors="replace")
                    for signature in signatures:
                        if signature in text:
                            errors.setdefault(signature, []).append(node)
            archive["worker_markers"] = errors
            complete = dict(reference_passed=True, cases=1, csv=8, clocks=8)
            if len(files) == 8 and all(row == complete for row in files):
                try:
                    rows = bench.many(lambda i: fetch(i, bench.COLLECT, [folder, "latency", str(i), "64"]))
                    pair[HISTORICAL] = bench.summarize("latency", [64], rows)[64]
                except (RuntimeError, AssertionError, ValueError, KeyError) as exc:
                    archive["sample_validation_error"] = type(exc).__name__
                    continue
                break
    finally:
        bench.client.close()
    return pair, archives


def main(args_file):
    directory = args_file.parent
    tasks = directory.parents[2]
    original = tasks / ("ep64-" + RUN) / "1" / "execution"
    assert read(original / "execution.json")["status"] == "EXITED"
    manifest = original / (RUN + ".json")
    sys.argv = [sys.argv[0], "--args-file", str(manifest)]
    import resume as bench
    assert (bench.cfg["run"], bench.candidate, bench.base) == (RUN, R20[1], BASE)
    state = read(bench.root / RUN / "state.json")
    assert (state["stage"], state["candidate"], state["base"]) == ("failed:comparison", R20[1], BASE)
    assert "failed:latency-" + HISTORICAL in state["failures"]
    pair, archives = archived_pair(bench, state)
    result = dict(candidate=R20[1], historical="03a7fc0635941c502278352ea5e519f19180b07b",
                  archived_bs64_us=pair, baseline_archives=archives)
    print(json.dumps(result), flush=True)
    if HISTORICAL in pair:
        first_gain = round(pair[HISTORICAL]["p50"] - pair[CANDIDATE]["p50"], 3)
        result["recovered_bs64_gain_us"] = first_gain
    wait_for_previous(directory, "ep64-" + R24[0])
    winner = previous_winner(bench.root, (R18, R19, R20, R21, R22, R23, R24))
    if winner:
        result["prior_winner"] = winner
        print(json.dumps(result))
        return
    screen, historical, candidate = make_plan(bench.cfg)
    ports = iter(range(38901,38910))
    def measure(name, cases):
        plan = followup(screen, name, cases, next(ports))
        plan.update(built_stage=state["stage"], after_terminal=[state["stage"]])
        return run_phase(plan, directory)
    if HISTORICAL not in pair:
        cases = [dict(c, kind="latency", bs=[64]) for c in (historical, candidate)]
        fresh = measure("repair-pair-bs64", cases)
        first_gain = gain(fresh, CANDIDATE)["64"]
        result.update(repeat_bs64_us=fresh["latency_us"], repeat_gain_us=first_gain,
                      repeat_correctness=fresh["correctness"])
    urma = screen["timer_routes"][-1]
    urma_gain = round(pair[urma["label"]]["p50"] - pair[CANDIDATE]["p50"], 3)
    result.update(baseline=urma["label"], baseline_revision=BASE, urma_bs64_gain_us=urma_gain)
    qualification = qualify(urma_gain, urma, candidate, measure)
    result.update(qualification)
    print(json.dumps(result), flush=True)
    if "skew_correctness" in qualification:
        compare_urma_and_skew(screen, historical, candidate, bench.root, directory)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    main(parser.parse_args().args_file)

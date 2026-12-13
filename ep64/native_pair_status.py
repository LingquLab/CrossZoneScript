"""Read saved EP64 paired samples and the stage of the three native-MTE trials."""
import argparse
import json
import math
import os
from pathlib import Path
import time

BASE = "d488218ad678a81497a6422849d03894a1886b1c"
TRIALS = (
    ("native-aiv0-a4046f5-r16", "a4046f56ed0f655555843d243a0d0634b031f1e4", "aiv0-native-mte"),
    ("native-full-route-06e781f-r17", "06e781f9849b04db13cb13a0935755d0f5f53b54", "full-route-native-mte"),
    ("native-return-dest-d806adc-r18", "d806adce94a38669486fb8f1a5ab38c7f14caab1", "cached-dest-native-mte"),
)


def snapshot(root, run, revision, candidate_label):
    labels = ("historical-native-mte", candidate_label)
    result = {"candidate": revision, "stages": {}, "bs64_us": {}}
    for suffix in ("", "-clock-retry", "-reverse", "-outer", "-skew", "-timers"):
        folder = root / (run + suffix)
        path = folder / "state.json"
        if not path.is_file():
            continue
        state = json.loads(path.read_text(encoding="utf-8-sig"))
        assert (state["candidate"], state["base"]) == (revision, BASE)
        order = suffix.lstrip("-") or "screen"
        stage = result["stages"][order] = {"stage": state["stage"]}
        if state["stage"] == "waiting-for-64-cards" and isinstance(state.get("detail"), dict):
            stage["waiting"] = state["detail"]
        if state.get("failures"):
            failures = stage["failed"] = {}
            for case, workers in state["failures"].items():
                failure = failures[case] = {"worker_rc": [[w["node"], w["rc"]] for w in workers]}
                counts = {}
                for w in workers:
                    log = folder / (case.removeprefix("failed:") + "-" + str(w["node"]) + ".log")
                    if not log.is_file():
                        continue
                    message = log.read_text(encoding="utf-8", errors="replace")
                    for marker in ("clock calibration failed", "507015", "HcclAllreduce", "out of bounds", "reference_passed"):
                        if marker in message:
                            counts[marker] = counts.get(marker, 0) + 1
                failure["nodes_with_marker"] = counts
        if suffix in ("", "-clock-retry"):
            for label, sizes in state["latency_us"].items():
                if label not in (*labels, "upstream-v0"):
                    continue
                assert set(sizes) == {"64"}
                check = state["correctness"][label]
                assert check["ranks"] == 64 and check["bs"] == [64] and check["routing"] == "balanced"
                sample = sizes["64"]
                assert 0 < sample["p50"] <= sample["p95"] and math.isfinite(sample["p95"])
                assert label not in result["bs64_us"]
                result["bs64_us"][label] = dict(**sample, source=order)
    values = result["bs64_us"]
    if all(label in values for label in labels):
        baseline, candidate = (values[label] for label in labels)
        result["saved_bs64_us"] = {key: round(baseline[key] - candidate[key], 3) for key in ("p50", "p95")}
    if "upstream-v0" in values and candidate_label in values:
        result["gain_vs_urma_us"] = {key: round(values["upstream-v0"][key] - values[candidate_label][key], 3)
                                     for key in ("p50", "p95")}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    parser.parse_args()
    runs = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    deadline = time.monotonic() + 300
    while True:
        results = {run: snapshot(runs, run, revision, label) for run, revision, label in TRIALS}
        if (any("saved_bs64_us" in r or any("failed" in phase for phase in r["stages"].values())
                for r in results.values()) or time.monotonic() >= deadline):
            print(json.dumps(results))
            break
        time.sleep(10)

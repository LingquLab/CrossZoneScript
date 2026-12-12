"""Watch the BS64 native MTE pair, including the isolated clock-calibration retry."""
import argparse
import json
import math
import os
import time
from pathlib import Path

RUN = "native-aiv0-a4046f5-r16"
BASE = "d488218ad678a81497a6422849d03894a1886b1c"
CANDIDATE = "a4046f56ed0f655555843d243a0d0634b031f1e4"
LABELS = ("historical-native-mte", "aiv0-native-mte")


def snapshot(runs):
    values = {}
    phases = {}
    failed = {}
    for suffix in ("", "-clock-retry"):
        run = RUN + suffix
        path = runs / run / "state.json"
        if not path.is_file():
            continue
        state = json.loads(path.read_text(encoding="utf-8-sig"))
        assert state["base"] == BASE and state["candidate"] == CANDIDATE
        phases[run] = state["stage"]
        failed[run] = sorted(state.get("failures", {}))
        for label, sizes in state["latency_us"].items():
            assert label in LABELS and label not in values
            check = state["correctness"][label]
            assert check["ranks"] == 64 and check["routing"] == "balanced" and check["bs"] == [64]
            p50, p95 = (sizes["64"][key] for key in ("p50", "p95"))
            assert 0 < p50 <= p95 and math.isfinite(p95)
            values[label] = dict(p50=p50, p95=p95, source=run)
    result = dict(candidate=CANDIDATE, native_parent="03a7fc0635941c502278352ea5e519f19180b07b",
                  stages=phases, bs64_us=values, failed_cases=failed)
    if all(label in values for label in LABELS):
        native, changed = (values[label] for label in LABELS)
        result["saved_us"] = {p: round(native[p] - changed[p], 3) for p in ("p50", "p95")}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    args = parser.parse_args()
    runs = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs"
    receipt = args.args_file.parent.parents[2] / "ep64-native-aiv0-a4046f5-r16" / "1" / "execution" / "execution.json"
    deadline = time.monotonic() + 1200
    while True:
        status = json.loads(receipt.read_text(encoding="utf-8-sig"))["status"]
        result = snapshot(runs)
        if "saved_us" in result or status not in {"STARTING", "RUNNING"} or time.monotonic() >= deadline:
            print(json.dumps(dict(result, execution_status=status)))
            break
        time.sleep(10)

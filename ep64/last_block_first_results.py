"""Read validated first-pass BS64/128 results without contending for the benchmark hosts."""
import argparse
import math
import os
import time
import json
from pathlib import Path

from last_block_transport import RUN, SHA, BASE, V0, ALL, SPLIT


def watch(root, execution, seconds=5400):
    deadline = time.monotonic() + seconds
    stage = "awaiting-benchmark-state"
    values = {}
    states = root / RUN / "state.json"
    while True:
        if states.is_file():
            state = json.loads(states.read_text(encoding="utf-8-sig"))
            assert (state["candidate"], state["base"]) == (SHA, BASE)
            stage = state["stage"]
            for tag in (V0, ALL, SPLIT):
                if tag in state["latency_us"]:
                    assert state["correctness"][tag] == dict(reference="DeepEP + grouped GEMMs", ranks=64,
                                                            routing="balanced", bs=[64, 128])
                    samples = state["latency_us"][tag]
                    assert set(samples) == {"64", "128"}
                    assert all(0 < v["p50"] <= v["p95"] and math.isfinite(v["p95"]) for v in samples.values())
                    values[tag] = samples
            if len(values) == 3 or state.get("failures") or stage.startswith("failed:"):
                break
        if execution.is_file():
            receipt = json.loads(execution.read_text(encoding="utf-8-sig"))
            if receipt["status"] not in ("RUNNING", "STARTING"):
                break
        if time.monotonic() >= deadline:
            break
        time.sleep(10)
    gains = {tag: {bs: round(values[V0][bs]["p50"] - values[tag][bs]["p50"], 3) for bs in values[tag]}
             for tag in (ALL, SPLIT) if V0 in values and tag in values}
    return dict(run=RUN, stage=stage, first_pass_us=values, gain_p50_vs_urma_us=gains)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    directory = parser.parse_args().args_file.parent
    receipt = directory.parents[2] / "ep64-last-block-mte-and-split-176b6c9" / "1" / "execution" / "execution.json"
    print(json.dumps(watch(Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs", receipt)))

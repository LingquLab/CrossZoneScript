"""Return the first validated URMA/R30 BS64 pair and the last-block benchmark stage."""
import json
import os
import time
from pathlib import Path

from native_pair_status import BASE, snapshot
from last_block_transport import R30, RUN, SHA


def watch(root, seconds=1800):
    deadline = time.monotonic() + seconds
    while True:
        screen = snapshot(root, R30, "ce6dcae472c5c31da96e90d69d3acf17c9e73ba3", "gmm2-wave-native-mte")
        if "gain_vs_urma_us" in screen or any("failed" in stage for stage in screen["stages"].values()) or time.monotonic() >= deadline:
            break
        time.sleep(10)
    stages = {phase: value["stage"] for phase, value in screen["stages"].items()}
    latest = {}
    for suffix in ("", "-reverse"):
        path = root / (RUN + suffix) / "state.json"
        if path.is_file():
            state = json.loads(path.read_text(encoding="utf-8-sig"))
            assert (state["candidate"], state["base"]) == (SHA, BASE)
            latest[suffix.lstrip("-") or "forward"] = state["stage"]
    return dict(r30_run=R30, stages=stages, bs64_us=screen["bs64_us"], gain_vs_urma_us=screen.get("gain_vs_urma_us"),
                last_block_run=RUN, last_block_stages=latest)


if __name__ == "__main__":
    print(json.dumps(watch(Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge" / "runs")))

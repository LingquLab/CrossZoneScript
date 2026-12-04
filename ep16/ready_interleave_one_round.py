"""Run one matched SleepAt round and observe the integration binary's actual exit."""
import read_progress

read_progress.DEPLOYMENT = "/var/tmp/tilexr-ep16-1fe52041/sleepat-0012a68-45a8894cba"
read_progress.PROBE = r"""
import collections
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import uuid

root = Path(sys.argv[1])
sys.path.insert(0, str(root))
from run_sleepat_bench import bootstrap_port
from run_suite import RANK0

original = root / "ep16-results-451f331bb6/EP16-chunk512-pipeline/performance"
config = json.loads((original / "meta.json").read_text())
expected_hashes = {
    config["binary"]: "051776f12089c67c50fe5ebbe9eb274ed4345f38d04f6fa122940ce44ed36727",
    config["routes"]: "414eba4db851719014a240a79c14764f533173ee1de3e2090c27e5f71e529ee0",
}
for filename, digest in expected_hashes.items():
    if hashlib.sha256(Path(filename).read_bytes()).hexdigest() != digest:
        sys.exit("saved fixture or binary hash mismatch")
if config["devices"] != list(range(8)) or config["clock_align"] is not True:
    sys.exit("unexpected saved launch configuration")

launcher = config["launcher"]
worker = launcher.index("--rank-worker")
idle_command = launcher[:worker]
idle_command[idle_command.index("--map-by") + 1] = "ppr:1:node"
idle_command[idle_command.index("-np") + 1] = "2"
idle_command += ["--idle-worker", *map(str, config["devices"])]
probe = subprocess.run(idle_command, capture_output=True, text=True, timeout=35)
states = [line.split()[1:] for line in probe.stdout.splitlines() if line.startswith("EP16_NPU ")]
if probe.returncode or sorted(states) != [["B01-CPU1"], ["B01-CPU2"]]:
    sys.exit(json.dumps({"stage": "idle", "exit": probe.returncode, "states": states}))

out = root / ("ep16-one-round-" + uuid.uuid4().hex[:10])
out.mkdir()
meta = out / "meta.json"
config.update(iterations=1, msprof=None, comm_id=f"{RANK0}:{bootstrap_port()}", cluster_idle_checked=True)
meta.write_text(json.dumps(config))
command = launcher[:worker] + ["--rank-worker", str(meta)]
with (out / "launcher.log").open("wb") as log:
    try:
        status = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=180).returncode
    except subprocess.TimeoutExpired:
        status = 124

def inspect(directory):
    outcomes = collections.Counter()
    for rank in range(16):
        path = directory / f"rank-{rank}/stdout.log"
        if not path.is_file():
            outcomes["missing stdout"] += 1
            continue
        lines = path.read_text(errors="replace").splitlines()
        if any("correctness=pass" in line for line in lines):
            outcomes["correctness=pass"] += 1
            continue
        lines = [
            re.sub(r"[\x00-\x1f\x7f]", " ", line).strip()[:170] for line in lines
            if line.strip() and "[info]" not in line.lower() and "[INFO]" not in line
        ]
        text = " | ".join(lines[:3]) if lines else "no application diagnostic"
        outcomes[text] += 1
    return outcomes.most_common(5)

report = {"output": str(out), "launcher_status": status, "direct": inspect(out),
          "saved_msprof": inspect(original)}
print(json.dumps(report, separators=(",", ":")))
"""
if __name__ == "__main__":
    raise SystemExit(read_progress.main(timeout=240))

"""Read the latest 4d23834 deployment and rank-zero benchmark progress."""

from deploy import REMOTE_ROOT
import read_progress

read_progress.DEPLOYMENT = REMOTE_ROOT
read_progress.PROBE = r"""
import json
from pathlib import Path
import subprocess
import sys

root = Path(sys.argv[1])
deployments = sorted(root.glob("legacy-4d23834-*"), key=lambda path: path.stat().st_mtime)
if not deployments:
    print(json.dumps({"stage": "waiting_for_rank0_deployment"}))
    sys.exit(0)
deployment = deployments[-1]
result = {"deployment": str(deployment)}
binary = deployment / "build/src/moonep/combine_ht/tilexr_combine_ht_test"
result["rank0_binary_exists"] = binary.is_file()
result["rank0_input_ready"] = (deployment / "routes.u8").is_file()
probe = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                        "-o", "ConnectTimeout=4", "141.62.19.63", "test", "-x", str(binary)],
                       capture_output=True, timeout=6)
result["rank8_binary_exists"] = {0: True, 1: False}.get(probe.returncode)
logs = sorted(deployment.glob("ep16-results-*.log"), key=lambda path: path.stat().st_mtime)
if logs:
    log = logs[-1]
    output = log.with_suffix("")
    result["output"] = str(output)
    result["cases"] = {}
    for case in sorted(output.glob("EP16-*")):
        perf = case / "performance"
        result["cases"][case.name] = {
            "complete": (case / "summary.json").is_file(),
            "rank0_rounds": len(list((perf / "rank-0").glob("*.records"))),
            "profile_complete": (case / "profile_typical/phase_metrics.json").is_file(),
        }
    with log.open("rb") as stream:
        stream.seek(max(0, log.stat().st_size - 4800))
        result["tail"] = [line[:240] for line in stream.read().decode(errors="replace").splitlines()[-6:]]
print(json.dumps(result))
"""

if __name__ == "__main__":
    raise SystemExit(read_progress.main())

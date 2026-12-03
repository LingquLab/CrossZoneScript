"""Replay the EP16 routes through T3 on the two original eight-card nodes."""

from concurrent.futures import ThreadPoolExecutor
import json
import logging
import os
from pathlib import Path
import shlex
import sys
import uuid

import paramiko

from deploy import connect, run
from dpapi import dpapi_transform
from launch_bench import DEPLOYMENT, SSH_OPTIONS
from resume_deploy import FIRST, SECOND

EP16_RESULT = "ep16-results-78d93d6cde"
REMOTE = r"""
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

root, source_run, output_name, server = sys.argv[1:]
root = Path(root)
source_run = root / source_run
output = root / (output_name + "-server" + server)
log_path = output.with_suffix(".log")
manifest_path = source_run / "manifest.json"
if server == "0":
    manifest = json.loads(manifest_path.read_text())
else:
    remote_manifest = "cat -- " + str(manifest_path)
    manifest = json.loads(subprocess.check_output([
        "ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
        "-o", "ConnectTimeout=6", "141.62.19.18", remote_manifest,
    ], timeout=15))
binary = root / "build/src/moonep/combine_ht/tilexr_combine_ht_test"
routes = source_run / "routes.u8"
for file, field in ((binary, "binary_sha256"), (routes, "routes_sha256")):
    if hashlib.sha256(file.read_bytes()).hexdigest() != manifest[field]:
        raise ValueError(f"{field} differs from the EP16 run")
command = [
    sys.executable, str(root / "source/tests/moonep_combine_ht/perf_suite/T3_intra_policy/run.py"),
    "--binary", str(binary), "--output", str(output), "--routes", str(routes),
    "--dispatch-ep", "16", "--server", server, "--intra-cores", "4", "--reducers", "24",
    "--chunk", "512", "2048", "4096", "--splits", "1", "--wait", "0", "--warmup", "5", "--rounds", "20",
    "--idle-timeout", "1800", "--case-timeout", "720",
    "--msprof", "/usr/local/Ascend/cann-9.2.0/bin/msprof",
]
env = {**os.environ, "TILEXR_UDMA_ROOTINFO_PATH": str(root / "udma-rootinfo-clos.json")}
with log_path.open("wb") as log:
    result = subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT)
if result.returncode:
    messages = []
    candidates = [log_path, *sorted(output.glob("T3-*/server-*/rank-*.log"))[:3]]
    for path in candidates:
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 24000))
            lines = stream.read().decode(errors="replace").splitlines()
        hits = [line[:220] for line in lines if re.search(r"error|failed|expected |507035|not found", line, re.I)]
        messages.extend(hits[:2])
    print(json.dumps({"output": str(output), "exit": result.returncode, "evidence": messages}))
    sys.exit(result.returncode)

report = json.loads((output / "report.json").read_text())
cases = {}
for case in report["cases"]:
    case_dir = output / case["case_id"]
    with (case_dir / "rounds.csv").open(newline="") as stream:
        rounds = list(csv.DictReader(stream))
    if len(rounds) != 20:
        raise ValueError("incomplete T3 measurement")
    cases[case["chunk"]] = {
        "msprof_us": case["summary"]["kernel_us"]["max"],
        "acl_us": case["summary"]["acl_us"]["max"],
        "msprof_slowest_rank_us_by_round": [float(row["kernel_us_max"]) for row in rounds],
    }
if set(cases) != {512, 2048, 4096}:
    raise ValueError("incorrect T3 configuration")
summary = {"server": int(server), "revision": manifest["commit"], "routes_sha256": manifest["routes_sha256"],
           "output": str(output), "cases": cases}
if server == "0":
    phases = {}
    for case in manifest["representative_cases"].values():
        path = source_run / case / "profile_typical/phase_metrics.json"
        ranks = json.loads(path.read_text())["ranks"]
        aivs = [(rank["rank"], info) for rank in ranks for info in rank["inter_aivs"]]
        if not aivs:
            continue
        rank, critical = max(aivs, key=lambda item: item[1]["inter_send_us"])
        phases[case] = {"rank": rank, "aiv": critical["aiv"], **{
            key: critical.get(key) for key in ("inter_send_us", "inter_gateway_wait_us", "inter_sq_wait_us",
                                               "inter_so_us", "inter_drain_us", "inter_doorbell_to_cqe_us")
        }}
    summary["ep16_profile_longest_inter_send_aiv"] = phases
print(json.dumps(summary))
"""


def execute(client, entry, host, server, output_name):
    inner = ["timeout", "-k", "15s", "4480s", "python3", "-c", REMOTE,
             DEPLOYMENT, EP16_RESULT, output_name, str(server)]
    init = 'source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null 2>&1 && exec "$@"'
    command = shlex.join(["bash", "-c", init, "--", *inner])
    if host != entry:
        command = shlex.join(["ssh", *SSH_OPTIONS, host, command])
    try:
        status, output = run(client, command, 4520)
        lines = [line for line in output.splitlines() if line.startswith("{")]
        evidence = json.loads(lines[-1]) if lines else output[-300:].strip()
        return {"host": host, "exit": status, "evidence": evidence}
    except (OSError, ValueError, paramiko.SSHException) as error:
        return {"host": host, "exit": 1, "error": type(error).__name__}


def main():
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    path = Path(os.environ["LOCALAPPDATA"]) / "GreenSSH" / "credentials.dpapi"
    credentials = json.loads(dpapi_transform(path.read_bytes(), encrypt=False))
    failures = []
    for entry in (FIRST, SECOND):
        try:
            client = connect(entry, credentials[entry])
            break
        except (OSError, paramiko.SSHException) as error:
            failures.append({"host": entry, "error": type(error).__name__})
    else:
        print(json.dumps(failures), file=sys.stderr)
        return 1
    output_name = f"t3-ep16-{uuid.uuid4().hex[:10]}"
    with client, ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(execute, client, entry, host, server, output_name)
                for server, host in enumerate((FIRST, SECOND))]
        results = [job.result() for job in jobs]
    failed = any(row["exit"] for row in results)
    print(json.dumps(results), file=sys.stderr if failed else sys.stdout)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())

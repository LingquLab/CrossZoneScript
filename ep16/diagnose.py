"""Read the first EP16 failure and check device-library resolution on both hosts."""

from concurrent.futures import ThreadPoolExecutor
import json
import logging
import os
from pathlib import Path
import shlex
import sys

import paramiko

from deploy import connect, run
from dpapi import dpapi_transform
from launch_bench import DEPLOYMENT
from resume_deploy import FIRST, SECOND

PROBE = r"""
cd "$1" || exit 1
rank="$2"
case_dir=ep16-results-b1554ffb02/EP16-chunk512-pipeline/performance
log="$case_dir/rank-$rank/stdout.log"
printf 'rank=%s\n' "$rank"
grep -Ei '\[(error|warning|warn)\]|^world=' "$log" |
    cut -c1-340 | head -n10 || true
python3 prepare_rootinfo.py
python3 - <<'PY'
from collections import Counter
import json
from pathlib import Path

def scan(obj):
    if isinstance(obj, dict):
        if "addr" in obj and isinstance(obj.get("ports"), list):
            counts[len(obj["ports"])] += 1
        for value in obj.values():
            scan(value)
    elif isinstance(obj, list):
        for value in obj:
            scan(value)

counts = Counter()
scan(json.loads(Path("udma-rootinfo.json").read_text()))
print("eid_ports=" + json.dumps(counts, sort_keys=True))
PY
printf 'baseline_candidates\n'
find /var/tmp /root /opt -maxdepth 4 -type f \( -iname '*16p*all_reduce*' -o -iname '*hccl*baseline*' -o -iname '*hccl*qualif*' \) -print 2>/dev/null |
    head -n12
"""


def probe(host, rank, credential):
    try:
        with connect(host, credential) as client:
            command = shlex.join(["timeout", "35", "bash", "-c", PROBE, "--", DEPLOYMENT, str(rank)])
            status, output = run(client, command, 40)
        return {"host": host, "exit": status, "evidence": output.splitlines()[:46]}
    except (OSError, KeyError, paramiko.SSHException) as error:
        return {"host": host, "exit": 1, "error": type(error).__name__}


def main():
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    path = Path(os.environ["LOCALAPPDATA"]) / "GreenSSH" / "credentials.dpapi"
    credentials = json.loads(dpapi_transform(path.read_bytes(), encrypt=False))
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(probe, host, rank, credentials[host]) for host, rank in ((FIRST, 0), (SECOND, 8))]
        reports = [job.result() for job in jobs]
    failed = any(report["exit"] for report in reports)
    print(json.dumps(reports), file=sys.stderr if failed else sys.stdout)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())

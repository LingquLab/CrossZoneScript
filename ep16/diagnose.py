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
from resume_deploy import DEPLOYMENT, FIRST, SECOND

PROBE = r"""
cd "$1" || exit 1
rank="$2"
case_dir=ep16-results-736a5aad13/EP16-chunk512-pipeline/performance
log="$case_dir/rank-$rank/stdout.log"
printf 'rank=%s\n' "$rank"
grep -Ei 'TileXR.*(failed to open|failed to load symbol|RootInfo|Eid|route|RA|Fullmesh|UDMA init failed)|HCCL.*(error|failed)|tilexr init failed' "$log" |
    cut -c1-340 | head -n14 || true
if [[ "$rank" == 0 ]]; then
    tail -n6 "$case_dir/launcher.log" | cut -c1-260
fi
source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null 2>&1 || exit 2
for mode in cann driver; do
    if [[ "$mode" == driver ]]; then
        export LD_LIBRARY_PATH=/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:/usr/local/Ascend/driver/lib64:$LD_LIBRARY_PATH
    fi
    printf 'loader=%s\n' "$mode"
    python3 - <<'PY'
import ctypes
for name, symbols in (("libra.so", ("RaInit", "RaCtxQpCreate")), ("libtsdclient.so", ("TsdProcessOpen",))):
    try:
        lib = ctypes.CDLL(name)
        print(name, "loaded", all(hasattr(lib, api) for api in symbols))
    except OSError as exc:
        print(name, str(exc)[:230])
PY
done
printf 'baseline_candidates\n'
find /var/tmp /root /opt -maxdepth 4 -type f \( -iname '*hccl*qualif*' -o -iname '*hccl*baseline*' -o -iname '*all_reduce*aiv*' \) -print 2>/dev/null |
    head -n10
printf 'hccl_binary\n'
find "$ASCEND_HOME_PATH" -maxdepth 6 -name all_reduce_test -type f -print 2>/dev/null | head -n5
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

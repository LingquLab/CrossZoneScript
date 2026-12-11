"""Read deployment markers and process state after an ambiguous staging run."""
import concurrent.futures
import json
import subprocess

from common import report

HOSTS = ("ma-0", "ma-1", "ma-2")
REMOTE = r'''set -u
root=/home/c00996840/ai/ArcVexa
echo "host=$(hostname)"
if [ -f "$root/.arcvexa/deployed-commit" ]; then echo "marker=$(cat "$root/.arcvexa/deployed-commit")"; else echo "marker=MISSING"; fi
if [ -f "$root/REVISION" ]; then echo "revision=$(head -1 "$root/REVISION")"; else echo "revision=MISSING"; fi
if [ -f "$root/arcvexa" ]; then echo "launcher=present"; else echo "launcher=MISSING"; fi
if [ -d "$root/src/arcvexa" ]; then echo "source=present"; else echo "source=MISSING"; fi
if [ -f /tmp/arcvexa-1003a6212d0445.tar.gz ]; then echo "staged_archive=present"; else echo "staged_archive=missing"; fi
printf '%s\n' 'processes:'
ps -eo pid=,comm=,args= | awk '/arcvexa|torchrun|mc2|operator_runner/ && !/awk/ {print}' | head -40
'''

def inspect(host):
    p = subprocess.run(["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", host, "bash -s"],
                       input=REMOTE.encode(), capture_output=True, timeout=90)
    return {"host": host, "exit_code": p.returncode,
            "stdout": p.stdout.decode("utf-8", "replace")[-5000:],
            "stderr": p.stderr.decode("utf-8", "replace")[-1000:]}

with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
    results = list(pool.map(inspect, HOSTS))
result = {"read_only": True, "workloads_launched": False, "processes_signalled": False,
          "hosts": results}
assert len(json.dumps(result).encode()) < 24000
report("arcvexa-deploy-effects", result)
if any(x["exit_code"] != 0 for x in results):
    raise SystemExit(1)

"""Collect bounded environment evidence from the two authorized EP32 servers."""
import concurrent.futures
import json
import pathlib
import subprocess

HOSTS = ["90.90.93.86", "90.90.93.83"]
REMOTE = pathlib.Path(__file__).with_name("ep32_remote_environment.py").read_text()


def inspect(host):
    p = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "root@" + host,
        "python3", "-"], input=REMOTE, text=True, capture_output=True, timeout=100)
    assert p.returncode == 0, "environment SSH failed for " + host + ": " + p.stderr[:300]
    return {"host": host, "evidence": json.loads(p.stdout)}


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    results = list(pool.map(inspect, HOSTS))
assert len(results) == 2
print(json.dumps({"purpose": "read-only environment inventory; inspect per-device states before any launch",
    "results": results}, ensure_ascii=False))

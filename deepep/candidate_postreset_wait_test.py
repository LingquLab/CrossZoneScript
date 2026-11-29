"""Wait for both hosts to become idle, then run the authorized EP32 attempt once."""
import concurrent.futures
import json
import shlex
import subprocess
import time

from common import HOSTS, SSH_OPTIONS, emit

PROBE = """import json,re,subprocess
r=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=25)
idle=sorted({int(x) for x in re.findall(r'No running processes found in NPU\\s+(\\d+)',r.stdout)})
print(json.dumps({'query_exit':r.returncode,'idle_npu_ids':idle}))
"""


def inspect(host):
    try:
        result = subprocess.run(
            ["ssh", *SSH_OPTIONS, "root@" + host, "/usr/bin/python3 -c " + shlex.quote(PROBE)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=40,
        )
        value = json.loads(result.stdout.strip())
        return {"host": host, "ssh_exit": result.returncode, **value}
    except (subprocess.TimeoutExpired, ValueError):
        return {"host": host, "query_failed": True}


def main():
    deadline = time.monotonic() + 420
    stable = 0
    while time.monotonic() < deadline:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            reports = list(pool.map(inspect, HOSTS))
        idle = all(
            report.get("ssh_exit") == 0 and report.get("query_exit") == 0
            and report.get("idle_npu_ids") == list(range(16)) for report in reports
        )
        stable = stable + 1 if idle else 0
        if stable >= 3:
            emit({"phase": "wait-for-devices", "status": "BOTH_HOSTS_IDLE", "consecutive_checks": stable, "hosts": reports})
            # The existing launcher rechecks occupancy, source identity and no prior receipt.
            from candidate_postreset_test import main as launch
            launch()
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(15, remaining))
    emit({"phase": "wait-for-devices", "status": "STILL_OCCUPIED_OR_UNAVAILABLE", "test_started": False, "hosts": reports})
    raise RuntimeError("devices did not remain idle within the bounded wait; no test was launched")


if __name__ == "__main__":
    main()

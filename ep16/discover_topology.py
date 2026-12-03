"""Discover a measured 6-port/2-port RootInfo source without changing system configuration."""

import json
import logging
import os
from pathlib import Path
import shlex
import sys

import paramiko

from deploy import connect, run
from dpapi import dpapi_transform
from launch_bench import DEPLOYMENT, SSH_OPTIONS
from resume_deploy import FIRST, SECOND

PROBE = r"""
cd "$1" || exit 1
umask 077
source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null 2>&1 || exit 2
tool=$(command -v mindcluster-tools || true)
printf 'mindcluster_tools=%s\n' "$tool"
probe_dir=$(mktemp -d "$PWD/topology-probe.XXXXXXXX")
if [[ -n "$tool" ]]; then
    timeout 45 "$tool" rootinfo --output "$probe_dir/generated-rootinfo.json" >"$probe_dir/generate.log" 2>&1
    printf 'generated_rootinfo_exit=%s\n' "$?"
fi
timeout 8 npu-smi info -t board -i 0 2>/dev/null |
    grep -E 'Name|Model|Firmware Version|Chip Version' | cut -c1-140 | head -n6 || true
printf 'hccn_tool=%s\n' "$(command -v hccn_tool || true)"
if command -v hccn_tool >/dev/null 2>&1; then
    timeout 8 hccn_tool -help 2>&1 | grep -iE 'eid|topo|port.?type|port.?mode|ub.?link' | cut -c1-150 | head -n10
fi
find /etc /root /var/tmp /opt /usr/local/Ascend -maxdepth 5 -type f -iname '*rootinfo*.json' -size -4M -print 2>/dev/null |
    head -n35 >"$probe_dir/candidates"
python3 - "$probe_dir/candidates" "$probe_dir/generated-rootinfo.json" <<'PY'
from collections import Counter
import json
from pathlib import Path
import re
import sys

def find_devices(obj, devices):
    if isinstance(obj, dict):
        if "device_id" in obj:
            devices.append(obj)
        else:
            for child in obj.values():
                find_devices(child, devices)
    elif isinstance(obj, list):
        for child in obj:
            find_devices(child, devices)

def port_counts(obj):
    if isinstance(obj, dict):
        addr = obj.get("addr")
        ports = obj.get("ports")
        if isinstance(addr, str) and re.fullmatch("[0-9a-fA-F]{32}", addr) and isinstance(ports, list):
            yield len(ports)
        for child in obj.values():
            yield from port_counts(child)
    elif isinstance(obj, list):
        for child in obj:
            yield from port_counts(child)

paths = dict.fromkeys(["/etc/hccl_rootinfo.json", sys.argv[2], *Path(sys.argv[1]).read_text().splitlines()])
for name in paths:
    path = Path(name)
    if not path.is_file() or path.stat().st_size > 4 * 1024 * 1024:
        continue
    try:
        devices = []
        find_devices(json.loads(path.read_bytes()), devices)
        types = Counter(tuple(sorted(port_counts(device))) for device in devices)
        print("rootinfo=" + json.dumps({"path": name, "device_ports": list(types.items()),
              "all_have_6_and_2": len(devices) >= 8 and all(2 in kind and 6 in kind for kind in types)}))
    except (OSError, RecursionError, ValueError):
        continue
PY
hccl_bin="$ASCEND_HOME_PATH/tools/hccl_test/bin/all_reduce_test"
timeout 8 "$hccl_bin" --help >"$probe_dir/hccl-help.log" 2>&1
grep -Ei -- 'host|ranktable|aiv_only|aiv|[-]p,' "$probe_dir/hccl-help.log" | cut -c1-180 | head -n9 || true
"""


def main():
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    store = Path(os.environ["LOCALAPPDATA"]) / "GreenSSH" / "credentials.dpapi"
    credentials = json.loads(dpapi_transform(store.read_bytes(), encrypt=False))
    failures = []
    for host, peer in ((FIRST, SECOND), (SECOND, FIRST)):
        try:
            client = connect(host, credentials[host])
            break
        except (OSError, paramiko.SSHException) as error:
            failures.append({"host": host, "error": type(error).__name__})
    else:
        print(json.dumps(failures), file=sys.stderr)
        return 1
    command = shlex.join(["timeout", "105", "bash", "-c", PROBE, "--", DEPLOYMENT])
    with client:
        results = []
        for target, argv in ((host, command), (peer, shlex.join(["ssh", *SSH_OPTIONS, peer, command]))):
            status, output = run(client, argv, 110)
            results.append({"host": target, "exit": status, "evidence": output.splitlines()[:45]})
    failed = any(row["exit"] for row in results)
    print(json.dumps(results), file=sys.stderr if failed else sys.stdout)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())

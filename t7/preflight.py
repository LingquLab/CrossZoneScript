import argparse
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Address
import json
import logging
from pathlib import Path
import shlex
import subprocess
import sys
import warnings

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    import paramiko

CHECK = r"""
export LC_ALL=C
for gpu in 0 1 2 3 4 5 6 7; do
    state=unknown
    if raw=$(timeout 5 npu-smi info -t proc-mem -i "$gpu" 2>/dev/null); then
        if printf '%s\n' "$raw" | grep -Eiq 'Process id[[:space:]]*:'; then state=busy
        elif printf '%s\n' "$raw" | grep -Eq "NPU ID[[:space:]]*:[[:space:]]*$gpu([[:space:]]|$)"; then state=idle
        fi
    fi
    printf 'T7 device %s %s\n' "$gpu" "$state"
done
for tool in mpirun msprof cmake python3 git docker; do
    p=$(command -v "$tool") && printf 'T7 tool %s %s\n' "$tool" "$p"
done
for f in /usr/local/Ascend/*/set_env.sh /usr/local/Ascend/set_env.sh /usr/local/Ascend/driver/version.info; do
    test ! -f "$f" || printf 'T7 install %s\n' "$f"
done
findmnt -rn -t nfs,nfs4,lustre,ceph,beegfs -o TARGET 2>/dev/null | head -12 | sed 's/^/T7 share /'
if command -v docker >/dev/null; then
    timeout 5 docker ps --format '{{.Names}}' 2>/dev/null | grep -Ei 'tilexr|cann|ascend|deepep|ep64|npu|urma|megamoe' | head -12 | sed 's/^/T7 container /'
fi
for p in /root/[Tt]ile[Xx][Rr]* /workspace/[Tt]ile[Xx][Rr]* /opt/[Tt]ile[Xx][Rr]* /data/[Tt]ile[Xx][Rr]*; do
    test ! -e "$p/.git" || printf 'T7 checkout %s\n' "$p"
done
printf 'T7 end\n'
"""
parser = argparse.ArgumentParser()
parser.add_argument("--args-file", type=Path, required=True)
args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
host = str(IPv4Address(args["jump"]))
port = int(args["port"])
nodes = [str(IPv4Address(value)) for value in args["nodes"]]
if len(nodes) != 8 or len(set(nodes)) != 8:
    sys.exit("Expected eight different EP64 nodes.")
opts = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "UpdateHostKeys=no", "-o", "ConnectTimeout=8"]
read_credential = r"""
$ErrorActionPreference='Stop'
$cred=Import-Clixml -LiteralPath (Join-Path $env:LOCALAPPDATA ('GreenSSH\ep64-' + $env:T7_JUMP + '-' + $env:T7_PORT + '.ssh.xml'))
if ($cred.UserName -ne 'root' -or !$cred.Password.Length) {exit 2}
$bytes=[Text.Encoding]::UTF8.GetBytes($cred.GetNetworkCredential().Password)
[Console]::OpenStandardOutput().Write($bytes,0,$bytes.Length)
"""
import os
logging.disable(logging.CRITICAL)
secret = subprocess.check_output(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", read_credential], env=dict(os.environ, T7_JUMP=host, T7_PORT=str(port)), stderr=subprocess.DEVNULL, timeout=10).decode("utf-8")
with paramiko.SSHClient() as jump:
    jump.load_system_host_keys()
    jump.connect(host, port=port, username="root", password=secret, look_for_keys=False,
                 allow_agent=False, timeout=8, auth_timeout=8, banner_timeout=8)
    del secret

    def probe(node):
        stdin, stdout, stderr = jump.exec_command(shlex.join(opts + ["root@" + node, "bash -s"]), timeout=75)
        stdin.write(CHECK)
        stdin.flush()
        stdin.channel.shutdown_write()
        data = stdout.read(16000).decode("utf-8", "replace").splitlines()
        rc = stdout.channel.recv_exit_status()
        lines = [v[3:] for v in data if v.startswith("T7 ")]
        if rc or not lines or lines[-1] != "end":
            raise RuntimeError(f"{node}: inventory incomplete (SSH exit {rc})")
        return node, lines[:-1]

    with ThreadPoolExecutor(max_workers=4) as pool:
        report = dict(pool.map(probe, nodes))
for node, items in report.items():
    if len([v for v in items if v.startswith("device ")]) != 8:
        sys.exit(f"{node}: incomplete device census")
print(json.dumps(report, separators=(",", ":")))
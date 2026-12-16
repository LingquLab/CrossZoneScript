import os
import subprocess
import sys
import tempfile
import warnings

warnings.filterwarnings("ignore")

REMOTE_BASH = r"""#!/usr/bin/env bash
set -u
export LC_ALL=C

echo "=== JUMP PROCS ==="
ps -ef | grep -E 'mte_order|mte_incast|mte32' | grep -v grep || echo "NONE"

echo "=== SHARE RESULTS ==="
ssh -n -o BatchMode=yes -o ConnectTimeout=8 -o StrictHostKeyChecking=no -p 22 root@7.248.102.68 bash -lc '
  ls -la /share/mte-order-32p-crosspod/results_* 2>/dev/null || echo "NO_RESULTS_DIR"
' </dev/null 2>&1

echo "=== NODE NPU STATUS ==="
for spec in "pod1:7.248.102.53:2222" "pod1:7.248.102.54:22" "pod1:7.248.102.55:22" "pod1:7.248.102.56:22" "pod2:7.248.102.65:22" "pod2:7.248.102.66:22" "pod2:7.248.102.67:22" "pod2:7.248.102.68:22"; do
  IFS=: read -r pod ip port <<< "$spec"
  line=$(ssh -n -o BatchMode=yes -o ConnectTimeout=6 -o StrictHostKeyChecking=no -p "$port" "root@$ip" bash -lc '
    npu-smi info 2>&1 | awk "
      /Process id/ { in_proc=1; next }
      in_proc && /^\|[[:space:]]*[0-9]+[[:space:]]+[0-9]+/ {
        gsub(/\|/, \" \")
        if (\$3 ~ /^[0-9]+$/) { seen[\$1]=1; procs[\$4]++ }
      }
      END {
        c=0; for (k in seen) c++
        pl=\"\"; for (p in procs) pl=(pl==\"\"?p\"(\"procs[p]\")\":pl\",\"p\"(\"procs[p]\")\")
        printf \"free=%d/8 procs=[%s]\", 8-c, pl
      }"
  ' </dev/null 2>/dev/null | tr '\n' ' ')
  echo "$pod $ip:$port $line"
done
exit 0
"""


def main():
    xml_path = os.path.expandvars(r"%LOCALAPPDATA%\GreenSSH\ep64-7.221.134.132-8120.ssh.xml")
    ps_cmd = f"$c = Import-Clixml '{xml_path}'; $c.GetNetworkCredential().Password"
    r_pw = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd], capture_output=True, text=True, timeout=15)
    if r_pw.returncode != 0 or not r_pw.stdout.strip():
        sys.stderr.write(f"PW_ERR rc={r_pw.returncode} {r_pw.stderr.strip()}\n")
        sys.exit(1)
    pw = r_pw.stdout.strip()
    with tempfile.TemporaryDirectory() as td:
        askpass = os.path.join(td, "askpass.cmd")
        with open(askpass, "w", encoding="ascii") as f:
            f.write("@echo off\r\necho %GREEN_SSH_PW%\r\n")
        env = os.environ.copy()
        env.update({"SSH_ASKPASS": askpass, "SSH_ASKPASS_REQUIRE": "force", "DISPLAY": "1", "GREEN_SSH_PW": pw})
        res = subprocess.run(
            ["ssh", "-p", "8120", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
             "-o", "ConnectTimeout=15", "-o", "ServerAliveInterval=15", "-o", "LogLevel=ERROR",
             "root@7.221.134.132", "bash", "-s"],
            input=REMOTE_BASH.replace("\r\n", "\n").encode("utf-8"),
            capture_output=True, env=env, timeout=45
        )
        out = (res.stdout or b"").decode("utf-8", "replace")
        err = (res.stderr or b"").decode("utf-8", "replace")
        if err:
            out += "\n[SSH_STDERR]\n" + err
        out = "".join(ch for ch in out if ch in ("\n", "\t") or ord(ch) >= 32)
        if res.returncode != 0:
            sys.stderr.write(out[-2500:] + "\n")
            sys.exit(res.returncode)
        print(out.strip())


if __name__ == "__main__":
    main()

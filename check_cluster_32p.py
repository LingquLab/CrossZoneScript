import os
import subprocess
import sys
import tempfile
import warnings

warnings.filterwarnings("ignore")

REMOTE_BASH = r"""#!/usr/bin/env bash
set -u
export LC_ALL=C
nodes=(
  "pod1:7.248.102.53:2222"
  "pod1:7.248.102.54:22"
  "pod1:7.248.102.55:22"
  "pod1:7.248.102.56:22"
  "pod2:7.248.102.65:22"
  "pod2:7.248.102.66:22"
  "pod2:7.248.102.67:22"
  "pod2:7.248.102.68:22"
)
tmpdir=$(mktemp -d)
trap 'rm -rf "$tmpdir"' EXIT

check_node() {
  local idx="$1" spec="$2"
  IFS=: read -r pod ip port <<< "$spec"
  local out="$tmpdir/$idx.out"
  ssh -o BatchMode=yes -o ConnectTimeout=8 -o StrictHostKeyChecking=no -p "$port" "root@$ip" bash -s <<'NODE_EOF' >"$out" 2>&1
set -u
npu_out=$(npu-smi info 2>&1 || true)
busy_npus=$(printf "%s\n" "$npu_out" | awk '
  /Process id/ { in_proc=1; next }
  in_proc && /^\|[[:space:]]*[0-9]+[[:space:]]+[0-9]+/ {
    gsub(/\|/, " ")
    npu=$1; pid=$3; name=$4
    if (pid ~ /^[0-9]+$/) { seen[npu]=1; procs[name]++ }
  }
  END {
    c=0; list=""
    for (k in seen) { c++; list = (list=="" ? k : list","k) }
    plist=""
    for (p in procs) { plist = (plist=="" ? p"("procs[p]")" : plist","p"("procs[p]")") }
    printf "busy=%d free=%d busy_ids=[%s] procs=[%s]", c, 8-c, list, plist
  }
')
ctr=$(docker ps --filter "name=^/megamoe_hzy_p257$" --format "{{.Status}}" 2>/dev/null | head -n 1 || true)
shm=$(df -h /dev/shm 2>/dev/null | awk 'NR==2{print $4"/"$2"("$5")"}')
root_df=$(df -h / 2>/dev/null | awk 'NR==2{print $5}')
printf "ctr=[%s] %s shm=%s root=%s\n" "${ctr:-MISSING}" "$busy_npus" "${shm:-?}" "${root_df:-?}"
NODE_EOF
  rc=$?
  printf "%s %s:%s rc=%d %s\n" "$pod" "$ip" "$port" "$rc" "$(tr '\n' ' ' < "$out" | cut -c1-240)" > "$tmpdir/$idx.line"
}

for i in "${!nodes[@]}"; do
  check_node "$i" "${nodes[$i]}" &
done
wait

echo "=== CLUSTER STATUS ==="
for i in "${!nodes[@]}"; do
  cat "$tmpdir/$i.line"
done

echo "=== SHARE & NET INSPECT (7.248.102.65) ==="
ssh -o BatchMode=yes -o ConnectTimeout=8 -o StrictHostKeyChecking=no -p 22 root@7.248.102.65 bash -s <<'INSPECT_EOF' 2>&1
set -u
ls -la /share/mte-order-32p-crosspod /share/mte-order-32p-crosspod/bin_order /share/mte-order-32p-crosspod/bin_incast /share/mte-order-32p-crosspod/tests 2>&1 | head -n 45
echo "--- container net & python ---"
docker exec -i megamoe_hzy_p257 /usr/local/python3.12.13/bin/python3 - <<'PY_IN_CTR' 2>&1
import fcntl, os, socket, struct, sys
print("PY:", sys.version.split()[0])
def get_ip(ifname):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        return socket.inet_ntoa(fcntl.ioctl(s.fileno(), 0x8915, struct.pack("256s", ifname[:15].encode()))[20:24])
    except Exception:
        return None
for name in sorted(os.listdir("/sys/class/net")):
    ip = get_ip(name)
    if ip:
        print(f"  {name} -> {ip}")
PY_IN_CTR
INSPECT_EOF
exit 0
"""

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
        capture_output=True, env=env, timeout=60
    )
    out = (res.stdout or b"").decode("utf-8", "replace")
    err = (res.stderr or b"").decode("utf-8", "replace")
    if err:
        out += "\n[SSH_STDERR]\n" + err
    if res.returncode != 0:
        sys.stderr.write(out[-2500:] + "\n")
        sys.exit(res.returncode)
    print(out.strip())

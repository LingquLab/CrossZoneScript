#!/usr/bin/env python3
import base64
import os
import subprocess
import sys
import tempfile
import warnings

warnings.filterwarnings("ignore")

PROBE_TAR_B64 = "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"

def get_jump_password():
    localapp = os.environ.get("LOCALAPPDATA", "")
    cred_path = os.path.join(localapp, "GreenSSH", "ep64-7.221.134.132-8120.ssh.xml")
    if not os.path.exists(cred_path):
        raise RuntimeError(f"Missing credential file: {cred_path}")
    ps_cmd = (
        f"$c = Import-Clixml -Path '{cred_path}'; "
        "if ($c -is [System.Management.Automation.PSCredential]) { $c.GetNetworkCredential().Password } "
        "elseif ($c -is [System.Security.SecureString]) { [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($c)) } "
        "else { Write-Output $c }"
    )
    res = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise RuntimeError("PowerShell credential read failed: " + res.stderr[:500])
    return res.stdout.rstrip("\r\n")

def run_on_jump(pw, remote_sh, timeout=700):
    with tempfile.TemporaryDirectory() as td:
        bat = os.path.join(td, "askpass.cmd")
        py_exe = sys.executable
        with open(bat, "w", encoding="ascii") as f:
            f.write(
                f'@echo off\r\n"{py_exe}" -c "import os,sys; sys.stdout.write(os.environ[\'GREEN_SSH_PW\'])"\r\n'
            )
        env = os.environ.copy()
        env["GREEN_SSH_PW"] = pw
        env["SSH_ASKPASS"] = bat
        env["SSH_ASKPASS_REQUIRE"] = "force"
        env["DISPLAY"] = "1"
        res = subprocess.run(
            [
                "ssh",
                "-o", "StrictHostKeyChecking=no",
                "-o", "ConnectTimeout=10",
                "-o", "PreferredAuthentications=password,keyboard-interactive,publickey",
                "-p", "8120",
                "root@7.221.134.132",
                "bash -s",
            ],
            input=remote_sh.replace("\r\n", "\n").encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
            timeout=timeout,
        )
        out = (res.stdout or b"").decode("utf-8", "replace")
        out = "".join(ch for ch in out.replace("\r", "") if ch in ("\n", "\t") or ord(ch) >= 32)
        return res.returncode, out

def main():
    pw = get_jump_password()
    remote_sh = r"""set -euo pipefail
WORK="/share/odd-even-drain-c79c700"
PREFIX="$WORK/prefix/install"
SRC="$WORK/src"
BUILD="$WORK/build"
CONTAINER="megamoe_hzy_p257"

echo "=== STEP 1: PREPARE & BUILD ==="
mkdir -p "$WORK/prefix" "$SRC"
if [ ! -f "$PREFIX/lib/libtile-comm.so" ] && [ ! -f "$PREFIX/lib64/libtile-comm.so" ]; then
  tar -xzf /share/tilexr-t4-bd222c03/deployment.tar.gz -C "$WORK/prefix"
fi
cat <<'B64EOF' | base64 -d | tar -xzf - -C "$SRC"
""" + PROBE_TAR_B64 + r"""
B64EOF

if [ ! -e "$SRC/include" ] && [ -d "$PREFIX/include" ]; then
  ln -s "$PREFIX/include" "$SRC/include"
fi

BUILD_NODE="7.248.102.56"
echo "Building on $BUILD_NODE inside $CONTAINER..."
ssh -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=10 -p 22 root@"$BUILD_NODE" \
  "docker exec $CONTAINER bash -c '
    set -euo pipefail
    source /usr/local/Ascend/cann-9.3.0.P257/set_env.sh
    rm -rf $BUILD
    /usr/local/python3.12.13/bin/cmake -S $SRC/tests/memory/odd_even_drain_probe -B $BUILD \
      -DTILEXR_PREFIX=$PREFIX -DCMAKE_INSTALL_PREFIX=$PREFIX
    /usr/local/python3.12.13/bin/cmake --build $BUILD -j8
    /usr/local/python3.12.13/bin/cmake --install $BUILD
    ls -la $PREFIX/bin/tilexr_odd_even_drain_host $PREFIX/lib*/libtilexr-odd-even-drain.so $PREFIX/lib*/tilexr/kernels/tilexr_odd_even_drain.o 2>&1 || true
  '"

echo "=== STEP 2: MONITOR FOR 2 IDLE CROSS-POD CARDS ==="
POD1_LIST="7.248.102.56:22 7.248.102.55:22 7.248.102.54:22 7.248.102.53:2222"
POD2_LIST="7.248.102.68:22 7.248.102.67:22 7.248.102.66:22 7.248.102.65:22"

find_idle_card() {
  local list="$1"
  for item in $list; do
    local ip="${item%%:*}"
    local port="${item##*:}"
    local dev
    dev=$(ssh -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=5 -p "$port" root@"$ip" \
      "npu-smi info 2>/dev/null | sed -n 's/.*No running processes found in NPU \\([0-7]\\).*/\\1/p' | head -n 1" 2>/dev/null || true)
    if [ -n "$dev" ]; then
      echo "$ip:$port:$dev"
      return 0
    fi
  done
  return 1
}

PICK1=""
PICK2=""
for attempt in $(seq 1 100); do
  PICK1=$(find_idle_card "$POD1_LIST" || true)
  PICK2=$(find_idle_card "$POD2_LIST" || true)
  if [ -n "$PICK1" ] && [ -n "$PICK2" ]; then
    echo "FOUND IDLE CROSS-POD PAIR on attempt $attempt: POD1=$PICK1 POD2=$PICK2"
    break
  fi
  echo "Attempt $attempt: waiting for idle cross-pod pair (POD1=${PICK1:-none}, POD2=${PICK2:-none})..."
  sleep 5
done

if [ -z "$PICK1" ] || [ -z "$PICK2" ]; then
  echo "TIMEOUT waiting for idle cross-pod cards"
  exit 1
fi

IFS=: read -r IP1 PORT1 DEV1 <<< "$PICK1"
IFS=: read -r IP2 PORT2 DEV2 <<< "$PICK2"

echo "=== STEP 3: RUN ODD_EVEN_DRAIN_PROBE (POD1 $IP1 dev$DEV1 <-> POD2 $IP2 dev$DEV2) ==="
RUN_ID="odd_even_$(date +%s)"
run_direction() {
  local sender="$1"
  local peer="$2"
  local cport="$3"
  local comm_port="$4"
  local tag="s${sender}_p${peer}"
  echo "--- Running direction sender=$sender -> peer=$peer (control=$IP1:$cport, comm=$IP1:$comm_port) ---"

  ssh -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=10 -p "$PORT1" root@"$IP1" \
    "docker exec $CONTAINER bash -c '
      set -euo pipefail
      source /usr/local/Ascend/cann-9.3.0.P257/set_env.sh
      mkdir -p /dev/shm/$RUN_ID/plog
      export TMPDIR=/dev/shm/$RUN_ID
      export ASCEND_PROCESS_LOG_PATH=/dev/shm/$RUN_ID/plog
      export LD_LIBRARY_PATH=$PREFIX/lib:$PREFIX/lib64:\${LD_LIBRARY_PATH:-}
      export TILEXR_COMM_ID=$IP1:$comm_port
      export ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7
      timeout 120 $PREFIX/bin/tilexr_odd_even_drain_host 2 0 $DEV1 $IP1 $cport 100 $sender $peer
    '" > "/tmp/${RUN_ID}_${tag}_r0.log" 2>&1 &
  local pid0=$!

  ssh -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=10 -p "$PORT2" root@"$IP2" \
    "docker exec $CONTAINER bash -c '
      set -euo pipefail
      source /usr/local/Ascend/cann-9.3.0.P257/set_env.sh
      mkdir -p /dev/shm/$RUN_ID/plog
      export TMPDIR=/dev/shm/$RUN_ID
      export ASCEND_PROCESS_LOG_PATH=/dev/shm/$RUN_ID/plog
      export LD_LIBRARY_PATH=$PREFIX/lib:$PREFIX/lib64:\${LD_LIBRARY_PATH:-}
      export TILEXR_COMM_ID=$IP1:$comm_port
      export ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7
      timeout 120 $PREFIX/bin/tilexr_odd_even_drain_host 2 1 $DEV2 $IP1 $cport 100 $sender $peer
    '" > "/tmp/${RUN_ID}_${tag}_r1.log" 2>&1 &
  local pid1=$!

  local rc0=0 rc1=0
  wait $pid0 || rc0=$?
  wait $pid1 || rc1=$?
  echo "[rank0 ($IP1 dev$DEV1) rc=$rc0]"
  cat "/tmp/${RUN_ID}_${tag}_r0.log"
  echo "[rank1 ($IP2 dev$DEV2) rc=$rc1]"
  cat "/tmp/${RUN_ID}_${tag}_r1.log"
  rm -f "/tmp/${RUN_ID}_${tag}_r0.log" "/tmp/${RUN_ID}_${tag}_r1.log"
  ssh -o BatchMode=yes -o StrictHostKeyChecking=no -p "$PORT1" root@"$IP1" "rm -rf /dev/shm/$RUN_ID" 2>/dev/null || true
  ssh -o BatchMode=yes -o StrictHostKeyChecking=no -p "$PORT2" root@"$IP2" "rm -rf /dev/shm/$RUN_ID" 2>/dev/null || true
  if [ "$rc0" -ne 0 ] || [ "$rc1" -ne 0 ]; then
    return 1
  fi
}

run_direction 0 1 29611 29710
run_direction 1 0 29621 29720
echo "=== DONE ==="
"""
    rc, out = run_on_jump(pw, remote_sh, timeout=680)
    if rc != 0:
        sys.stderr.write(f"JUMP_RC={rc}\n" + out[-3500:])
        sys.exit(rc)
    sys.stdout.write(out[:60000])

if __name__ == "__main__":
    main()

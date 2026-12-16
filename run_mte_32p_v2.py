#!/usr/bin/env python3
import os
import subprocess
import sys
import tempfile
import warnings

warnings.filterwarnings("ignore")

def get_jump_password():
    localapp = os.environ.get("LOCALAPPDATA", "")
    cred_path = os.path.join(localapp, "GreenSSH", "ep64-7.221.134.132-8120.ssh.xml")
    ps_cmd = (
        f"$c = Import-Clixml -Path '{cred_path}'; "
        "if ($c -is [System.Management.Automation.PSCredential]) { $c.GetNetworkCredential().Password } "
        "elseif ($c -is [System.Security.SecureString]) { [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($c)) } "
        "else { Write-Output $c }"
    )
    res = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd], capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError("PW_ERR: " + res.stderr[:500])
    return res.stdout.rstrip("\r\n")

def run_on_jump(pw, remote_sh, timeout=680):
    with tempfile.TemporaryDirectory() as td:
        bat = os.path.join(td, "askpass.cmd")
        py_exe = sys.executable
        with open(bat, "w", encoding="ascii") as f:
            f.write(f'@echo off\r\n"{py_exe}" -c "import os,sys; sys.stdout.write(os.environ[\'GREEN_SSH_PW\'])"\r\n')
        env = os.environ.copy()
        env["GREEN_SSH_PW"] = pw
        env["SSH_ASKPASS"] = bat
        env["SSH_ASKPASS_REQUIRE"] = "force"
        env["DISPLAY"] = "1"
        res = subprocess.run(
            ["ssh", "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=10",
             "-o", "PreferredAuthentications=password,keyboard-interactive,publickey",
             "-p", "8120", "root@7.221.134.132", "bash -s"],
            input=remote_sh.replace("\r\n", "\n").encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
            timeout=timeout,
        )
        out = (res.stdout or b"").decode("utf-8", "replace")
        out = "".join(ch for ch in out.replace("\r", "") if ch in ("\n", "\t") or ord(ch) >= 32)
        return res.returncode, out

REMOTE_SH = r"""set -euo pipefail
WORK="/share/mte-order-32p-crosspod"
CONTAINER="megamoe_hzy_p257"
POD1_CANDS=(7.248.102.55 7.248.102.56 7.248.102.54 7.248.102.53)
POD2_CANDS=(7.248.102.66 7.248.102.68 7.248.102.67 7.248.102.65)
ssh_port() { [ "$1" = "7.248.102.53" ] && echo 2222 || echo 22; }

echo "=== STEP 1: FIND 2+2 IDLE CROSS-POD NODES ==="
NODES=()
for attempt in $(seq 1 60); do
  p1=()
  for ip in "${POD1_CANDS[@]}"; do
    port=$(ssh_port "$ip")
    cnt=$(ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=5 -p "$port" root@"$ip" \
      "npu-smi info 2>/dev/null | grep -c 'No running processes found in NPU' || true" 2>/dev/null || echo 0)
    if [ "$cnt" = "8" ]; then p1+=("$ip"); fi
    [ "${#p1[@]}" -ge 2 ] && break
  done
  p2=()
  for ip in "${POD2_CANDS[@]}"; do
    port=$(ssh_port "$ip")
    cnt=$(ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=5 -p "$port" root@"$ip" \
      "npu-smi info 2>/dev/null | grep -c 'No running processes found in NPU' || true" 2>/dev/null || echo 0)
    if [ "$cnt" = "8" ]; then p2+=("$ip"); fi
    [ "${#p2[@]}" -ge 2 ] && break
  done
  if [ "${#p1[@]}" -ge 2 ] && [ "${#p2[@]}" -ge 2 ]; then
    NODES=("${p1[0]}" "${p1[1]}" "${p2[0]}" "${p2[1]}")
    echo "FOUND 2+2 IDLE CROSS-POD NODES on attempt $attempt: ${NODES[*]}"
    break
  fi
  echo "Attempt $attempt: POD1_idle=(${p1[*]:-none}) POD2_idle=(${p2[*]:-none})"
  sleep 5
done

if [ "${#NODES[@]}" -ne 4 ]; then
  echo "TIMEOUT waiting for 2+2 idle cross-pod nodes"
  exit 1
fi

MASTER_ADDR="${NODES[0]}"
IFACE=$(ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -p "$(ssh_port "$MASTER_ADDR")" root@"$MASTER_ADDR" \
  "ip -o -4 addr show | awk '/7\.248\.102\./ {print \$2; exit}' | sed 's/@.*//'" 2>/dev/null || true)
IFACE=${IFACE:-bod0.700}
echo "HOST_DETECTED_IFACE=$IFACE"

cat > "$WORK/hccl_check.py" <<'PYEOF'
import os, torch, torch_npu, torch.distributed as dist
torch.npu.set_device(0)
dist.init_process_group(backend="hccl")
x = torch.ones(1, device="npu")
dist.all_reduce(x)
torch.npu.synchronize()
print("HCCL_CHECK_OK:", x.item(), flush=True)
dist.destroy_process_group()
PYEOF

echo "=== STEP 2: VERIFY HCCL INIT ON $MASTER_ADDR (IFACE=$IFACE) ==="
HCCL_OK=0
ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -p "$(ssh_port "$MASTER_ADDR")" root@"$MASTER_ADDR" \
  "docker exec $CONTAINER bash -c '
    source /usr/local/Ascend/cann-9.3.0.P257/set_env.sh
    export PATH=/usr/local/python3.12.13/bin:\$PATH
    rm -rf /dev/shm/hccl_chk && mkdir -p /dev/shm/hccl_chk/log
    export TMPDIR=/dev/shm/hccl_chk ASCEND_PROCESS_LOG_PATH=/dev/shm/hccl_chk/log
    export HCCL_IF_IP=$MASTER_ADDR HCCL_SOCKET_IFNAME=$IFACE GLOO_SOCKET_IFNAME=$IFACE
    export HCCL_HOST_SOCKET_PORT_RANGE=auto
    export MASTER_ADDR=$MASTER_ADDR MASTER_PORT=29598 RANK=0 WORLD_SIZE=1 LOCAL_RANK=0
    python3 $WORK/hccl_check.py 2>&1 || {
      echo \"--- PLOG ---\"
      grep -rnE \"ERROR|GetRootInfo|ifname|socket|IF_IP|port\" /dev/shm/hccl_chk/log 2>/dev/null | head -n 25 || true
      rm -rf /dev/shm/hccl_chk
      exit 1
    }
    rm -rf /dev/shm/hccl_chk
  '" && HCCL_OK=1 || HCCL_OK=0

if [ "$HCCL_OK" -ne 1 ]; then
  echo "HCCL_CHECK_FAILED"
  exit 0
fi

cat > "$WORK/node_launch.sh" <<'SHEOF'
#!/usr/bin/env bash
set -euo pipefail
idx="$1"; local_ip="$2"; iface="$3"; label="$4"; bin_path="$5"; master_addr="$6"; mport="$7"; run_tag="$8"; shift 8
source /usr/local/Ascend/cann-9.3.0.P257/set_env.sh
export PATH=/usr/local/python3.12.13/bin:$PATH
cd /share/mte-order-32p-crosspod/tests
export PYTHONPATH="/share/mte-order-32p-crosspod:${PYTHONPATH:-}" PYTHONDONTWRITEBYTECODE=1
work="/dev/shm/${run_tag}_${label}_n${idx}"
mkdir -p "$work/log" "$work/cache"
export TMPDIR="$work" ASCEND_PROCESS_LOG_PATH="$work/log" DG_JIT_CACHE_DIR="$work/cache"
export HCCL_IF_IP="$local_ip"
export HCCL_SOCKET_IFNAME="$iface"
export HCCL_HOST_SOCKET_PORT_RANGE=auto
export GLOO_SOCKET_IFNAME="$iface"
export ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7 OMP_NUM_THREADS=1
export MTE_BINARY="$bin_path"
timeout -k 12 200 python3 -m torch.distributed.run --nnodes 4 --nproc-per-node 8 \
  --node-rank "$idx" --master-addr "$master_addr" --master-port "$mport" "$@"
SHEOF
chmod +x "$WORK/node_launch.sh"

RUN_TAG="mte32_$(date +%s)"

run_32p() {
  local label="$1" bin_path="$2" mport="$3"; shift 3
  echo "============================================================"
  echo "=== RUN $label (NODES=${NODES[*]}, MASTER=$MASTER_ADDR:$mport) ==="
  echo "============================================================"
  local pids=()
  for idx in 0 1 2 3; do
    local ip="${NODES[$idx]}" port nif
    port=$(ssh_port "$ip")
    nif=$(ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -p "$port" root@"$ip" \
      "ip -o -4 addr show | awk '/7\.248\.102\./ {print \$2; exit}' | sed 's/@.*//'" 2>/dev/null || true)
    nif=${nif:-$IFACE}
    ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -p "$port" root@"$ip" \
      "docker exec $CONTAINER bash $WORK/node_launch.sh $idx $ip $nif $label $bin_path $MASTER_ADDR $mport $RUN_TAG $*" \
      > "/tmp/${RUN_TAG}_${label}_n${idx}.log" 2>&1 &
    pids+=($!)
  done
  local any_fail=0
  for idx in 0 1 2 3; do
    local rc=0
    wait "${pids[$idx]}" || rc=$?
    echo "--- $label node$idx (${NODES[$idx]}) rc=$rc ---"
    if [ "$rc" -ne 0 ]; then
      any_fail=1
      grep -E 'MTE UBMEM|pair=|incomplete|bad_rows|FAIL|ERROR|Exception|Traceback|RuntimeError' "/tmp/${RUN_TAG}_${label}_n${idx}.log" | head -n 80 || tail -n 40 "/tmp/${RUN_TAG}_${label}_n${idx}.log"
    else
      grep -E 'MTE UBMEM|pair=|incomplete|bad_rows|FAIL|ERROR' "/tmp/${RUN_TAG}_${label}_n${idx}.log" || tail -n 30 "/tmp/${RUN_TAG}_${label}_n${idx}.log"
    fi
    rm -f "/tmp/${RUN_TAG}_${label}_n${idx}.log"
    local port
    port=$(ssh_port "${NODES[$idx]}")
    ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -p "$port" root@"${NODES[$idx]}" "rm -rf /dev/shm/${RUN_TAG}_${label}_n${idx}" 2>/dev/null || true
  done
  echo "=== END $label (any_fail=$any_fail) ==="
  return $any_fail
}

FAIL_ORDER=0; FAIL_BASE=0; FAIL_INCAST=0
run_32p "mte_order_shared" "$WORK/bin_order/probe.o" 29541 mte_order.py --lanes 16 --rounds 512 --modes C1 FAN1 FAN8 FAN16 || FAIL_ORDER=$?
run_32p "mte_order_base" "$WORK/bin_order/probe.o" 29542 mte_order.py --lanes 16 --rounds 512 --modes A2 A3 A4 B2 || FAIL_BASE=$?
run_32p "mte_incast" "$WORK/bin_incast/probe.o" 29543 mte_incast.py || FAIL_INCAST=$?
echo "=== SUMMARY: FAIL_ORDER=$FAIL_ORDER FAIL_BASE=$FAIL_BASE FAIL_INCAST=$FAIL_INCAST ==="
"""

def main():
    pw = get_jump_password()
    rc, out = run_on_jump(pw, REMOTE_SH, timeout=680)
    if rc != 0:
        sys.stderr.write(f"JUMP_RC={rc}\n" + out[-3500:])
        sys.exit(rc)
    sys.stdout.write(out[:62000])

if __name__ == "__main__":
    main()

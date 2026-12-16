import os
import subprocess
import sys
import tempfile
import warnings

warnings.filterwarnings("ignore")

REMOTE_BASH = r"""#!/usr/bin/env bash
set -u
export LC_ALL=C

TS=$(date +%Y%m%d_%H%M%S)
RES_DIR="/share/mte-order-32p-crosspod/results_${TS}"
ssh -n -o BatchMode=yes -o ConnectTimeout=8 -o StrictHostKeyChecking=no -p 22 root@7.248.102.68 "mkdir -p '$RES_DIR'" </dev/null 2>/dev/null || true

run_4node_test() {
  local name="$1"
  local master_port="$2"
  local mte_bin="$3"
  local py_cmd="$4"
  shift 4
  local nodes=("$@")
  local master_ip="${nodes[0]}"
  local shm_dir="/dev/shm/mte32_${TS}_${name}"

  echo "============================================================"
  echo "TEST: $name | nodes=(${nodes[*]}) | master=${master_ip}:${master_port}"
  echo "============================================================"

  local pids=()
  local rcs=()
  local tmpd
  tmpd=$(mktemp -d)

  for rank in 0 1 2 3; do
    local ip="${nodes[$rank]}"
    (
      ssh -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=no -p 22 "root@$ip" bash -s \
        "$rank" "$master_ip" "$master_port" "$mte_bin" "$shm_dir" "$py_cmd" <<'NODE_EOF' >"$tmpd/node${rank}.out" 2>&1
set -u
NODE_RANK="$1"
MASTER_ADDR="$2"
MASTER_PORT="$3"
MTE_BIN="$4"
SHM_DIR="$5"
PY_CMD="$6"

docker exec -i megamoe_hzy_p257 bash -s "$NODE_RANK" "$MASTER_ADDR" "$MASTER_PORT" "$MTE_BIN" "$SHM_DIR" "$PY_CMD" <<'CTR_EOF'
set -e
NODE_RANK="$1"
MASTER_ADDR="$2"
MASTER_PORT="$3"
MTE_BIN="$4"
SHM_DIR="$5"
PY_CMD="$6"

source /usr/local/Ascend/cann-9.3.0/set_env.sh
export PATH=/usr/local/python3.12.13/bin:$PATH
cd /share/mte-order-32p-crosspod/tests
export PYTHONPATH="/share/mte-order-32p-crosspod:${PYTHONPATH:-}"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$SHM_DIR"
export TMPDIR="$SHM_DIR"
export ASCEND_PROCESS_LOG_PATH="$SHM_DIR/log"
export DG_JIT_CACHE_DIR="$SHM_DIR/cache"
export HCCL_SOCKET_IFNAME="=bond0.700"
export HCCL_HOST_SOCKET_PORT_RANGE=auto
export GLOO_SOCKET_IFNAME="bond0.700"
export ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7
export OMP_NUM_THREADS=1
export MTE_BINARY="$MTE_BIN"

set +e
timeout -k 12 150 python3 -m torch.distributed.run \
  --nnodes 4 --nproc-per-node 8 \
  --node-rank "$NODE_RANK" \
  --master-addr "$MASTER_ADDR" \
  --master-port "$MASTER_PORT" \
  $PY_CMD >"$SHM_DIR/run.log" 2>&1
RC=$?
echo "NODE_RANK=${NODE_RANK} HOST=$(hostname) RC=${RC}"
cat "$SHM_DIR/run.log"
rm -rf "$SHM_DIR"
exit $RC
CTR_EOF
NODE_EOF
      echo $? > "$tmpd/node${rank}.rc"
    ) &
    pids+=($!)
  done

  for p in "${pids[@]}"; do
    wait "$p" || true
  done

  local overall=0
  for rank in 0 1 2 3; do
    local rc
    rc=$(cat "$tmpd/node${rank}.rc" 2>/dev/null || echo 99)
    echo "--- node${rank} (${nodes[$rank]}) rc=${rc} ---"
    if [ "$rc" -ne 0 ]; then
      overall=1
    fi
    # Save full log to /share
    ssh -o BatchMode=yes -o ConnectTimeout=8 -o StrictHostKeyChecking=no -p 22 root@7.248.102.68 \
      "cat > '$RES_DIR/${name}_node${rank}.log'" < "$tmpd/node${rank}.out" 2>/dev/null || true
    # Print compact relevant lines
    grep -E 'NODE_RANK=|MTE UBMEM|pair=|incomplete|bad_rows=|Error|Exception|RuntimeError|hccl|FAIL|Traceback' "$tmpd/node${rank}.out" | head -n 60 || true
    if [ "$rc" -ne 0 ]; then
      echo "[tail node${rank}]"
      tail -n 20 "$tmpd/node${rank}.out" || true
    fi
  done
  rm -rf "$tmpd"
  echo "TEST_DONE: $name overall_rc=$overall"
}

# 1. mte_order.py (2+2 cross-pod: Pod1 55,56 -> Pod2 67,68) - exact run_mte_order_32p.sh modes
run_4node_test "mte_order_cfan" "29531" "/share/mte-order-32p-crosspod/bin_order/probe.o" \
  "mte_order.py --lanes 16 --rounds 512 --modes C1 FAN1 FAN8 FAN16" \
  7.248.102.55 7.248.102.56 7.248.102.67 7.248.102.68

# 2. mte_order.py (2+2 cross-pod: Pod1 55,56 -> Pod2 67,68) - base modes A2 A3 A4 B2
run_4node_test "mte_order_base" "29532" "/share/mte-order-32p-crosspod/bin_order/probe.o" \
  "mte_order.py --lanes 16 --rounds 512 --modes A2 A3 A4 B2" \
  7.248.102.55 7.248.102.56 7.248.102.67 7.248.102.68

# 3. mte_incast.py (3+1 cross-pod: Pod1 54,55,56 -> Pod2 68, all 3 senders cross-pod!)
run_4node_test "mte_incast_3p1" "29533" "/share/mte-order-32p-crosspod/bin_incast/probe.o" \
  "mte_incast.py" \
  7.248.102.54 7.248.102.55 7.248.102.56 7.248.102.68

echo "ALL_RESULTS_SAVED: $RES_DIR"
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
            capture_output=True, env=env, timeout=510
        )
        out = (res.stdout or b"").decode("utf-8", "replace")
        err = (res.stderr or b"").decode("utf-8", "replace")
        if err:
            out += "\n[SSH_STDERR]\n" + err
        # Strip any non-printable control chars except \n and \t
        out = "".join(ch for ch in out if ch in ("\n", "\t") or ord(ch) >= 32)
        # Keep within 60000 UTF-8 bytes
        if len(out.encode("utf-8")) > 58000:
            out = out[:25000] + "\n...[TRUNCATED]...\n" + out[-25000:]
        if res.returncode != 0:
            sys.stderr.write(out[-2500:] + "\n")
            sys.exit(res.returncode)
        if not out.strip():
            sys.stderr.write("EMPTY_REMOTE_STDOUT\n")
            sys.exit(1)
        print(out.strip())


if __name__ == "__main__":
    main()

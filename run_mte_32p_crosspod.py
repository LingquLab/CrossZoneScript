#!/usr/bin/env python3
import os
import subprocess
import sys
import tempfile
import warnings

warnings.filterwarnings("ignore")

TESTS_TAR_B64 = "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"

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
NODES=(7.248.102.55 7.248.102.56 7.248.102.67 7.248.102.68)
MASTER_ADDR="${NODES[0]}"

echo "=== STEP 1: CHECK 4 CROSS-POD NODES IDLE ==="
for ip in "${NODES[@]}"; do
  cnt=$(ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=5 -p 22 root@"$ip" \
    "npu-smi info 2>/dev/null | grep -c 'No running processes found in NPU' || true")
  echo "NODE $ip idle_npus=$cnt"
  if [ "$cnt" != "8" ]; then
    echo "ERROR: NODE $ip is not fully idle ($cnt/8)"
    exit 1
  fi
done

echo "=== STEP 2: STAGE TESTS & FIND DEEP_GEMM ==="
mkdir -p "$WORK/tests"
cat <<'B64EOF' | base64 -d | tar -xzf - -C "$WORK/tests"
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
B64EOF

DG_ROOT=$(ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -p 22 root@"${NODES[0]}" \
  "docker exec $CONTAINER bash -c '
    export PATH=/usr/local/python3.12.13/bin:\$PATH
    for cand in /share/deepgemm-pod-fd271e9-release-hCPMoU /share/deepgemm-pod-fd271e9-release-hCPMoU/DeepGEMM-Ascend /share/deepep-test-r207-fydzY3or/workspace/*; do
      if [ -d \"\$cand/deep_gemm/include\" ] && ls \"\$cand\"/deep_gemm/_C*.so >/dev/null 2>&1; then
        echo \"\$cand\"
        exit 0
      fi
    done
    p=\$(python3 -c \"import deep_gemm, pathlib; p=pathlib.Path(deep_gemm.__file__).resolve().parent; print(p.parent if (p/'include').is_dir() else '')\" 2>/dev/null || true)
    if [ -n \"\$p\" ]; then echo \"\$p\"; exit 0; fi
    find /share/deepgemm-pod-fd271e9-release-hCPMoU /share/deepep-test-r207-fydzY3or -maxdepth 4 -name \"_C*.so\" 2>/dev/null | head -n 1 | xargs -r dirname | xargs -r dirname
  '" 2>/dev/null | tail -n 1)

echo "DETECTED DG_ROOT=$DG_ROOT"
if [ -z "$DG_ROOT" ]; then
  echo "ERROR: cannot locate deep_gemm with _C.so and include/"
  ls -la /share/deepgemm-pod-fd271e9-release-hCPMoU 2>&1 || true
  exit 1
fi

rm -f "$WORK/deep_gemm"
ln -s "$DG_ROOT/deep_gemm" "$WORK/deep_gemm"

cat > "$WORK/build_kernels.py" <<'PYEOF'
import pathlib, sys
sys.path.insert(0, "/share/mte-order-32p-crosspod/tests")
sys.path.insert(0, "/share/mte-order-32p-crosspod")
import mte_order as m
for name, src in [("bin_order", "mte_order.asc"), ("bin_incast", "mte_incast.asc")]:
    d = pathlib.Path("/share/mte-order-32p-crosspod") / name
    d.mkdir(parents=True, exist_ok=True)
    out = m.build(d, "/share/mte-order-32p-crosspod/tests/" + src)
    print("BUILT:", out, out.stat().st_size)
PYEOF

cat > "$WORK/node_launch.sh" <<'SHEOF'
#!/usr/bin/env bash
set -euo pipefail
idx="$1"
label="$2"
bin_path="$3"
master_addr="$4"
mport="$5"
run_tag="$6"
shift 6
source /usr/local/Ascend/cann-9.3.0.P257/set_env.sh
export PATH=/usr/local/python3.12.13/bin:$PATH
cd /share/mte-order-32p-crosspod/tests
export PYTHONPATH="/share/mte-order-32p-crosspod:${PYTHONPATH:-}" PYTHONDONTWRITEBYTECODE=1
work="/dev/shm/${run_tag}_${label}_n${idx}"
mkdir -p "$work/log" "$work/cache"
export TMPDIR="$work" ASCEND_PROCESS_LOG_PATH="$work/log" DG_JIT_CACHE_DIR="$work/cache"
IFACE=$(ip -o -4 addr show | awk '/7\.248\.102\./ {print $2; exit}' | sed 's/@.*//')
echo "[node${idx}] IFACE=${IFACE}"
export HCCL_SOCKET_IFNAME="=${IFACE}" HCCL_HOST_SOCKET_PORT_RANGE=auto GLOO_SOCKET_IFNAME="${IFACE}"
export ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7 OMP_NUM_THREADS=1
export MTE_BINARY="$bin_path"
timeout -k 12 200 python3 -m torch.distributed.run --nnodes 4 --nproc-per-node 8 \
  --node-rank "$idx" --master-addr "$master_addr" --master-port "$mport" "$@"
SHEOF
chmod +x "$WORK/node_launch.sh"

echo "=== STEP 3: PRE-BUILD BOTH KERNELS ON ${NODES[0]} ==="
ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -p 22 root@"${NODES[0]}" \
  "docker exec $CONTAINER bash -c 'source /usr/local/Ascend/cann-9.3.0.P257/set_env.sh && export PATH=/usr/local/python3.12.13/bin:\$PATH && python3 $WORK/build_kernels.py'"

RUN_TAG="mte32_$(date +%s)"

run_32p() {
  local label="$1"
  local bin_path="$2"
  local mport="$3"
  shift 3
  echo "============================================================"
  echo "=== RUN $label (NODES=${NODES[*]}, MASTER=$MASTER_ADDR:$mport) ==="
  echo "============================================================"
  local pids=()
  for idx in 0 1 2 3; do
    local ip="${NODES[$idx]}"
    ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -p 22 root@"$ip" \
      "docker exec $CONTAINER bash $WORK/node_launch.sh $idx $label $bin_path $MASTER_ADDR $mport $RUN_TAG $*" \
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
      grep -E 'IFACE=|MTE UBMEM|pair=|incomplete|bad_rows|FAIL|ERROR|Exception|Traceback|RuntimeError' "/tmp/${RUN_TAG}_${label}_n${idx}.log" | head -n 80 || tail -n 50 "/tmp/${RUN_TAG}_${label}_n${idx}.log"
    else
      grep -E 'IFACE=|MTE UBMEM|pair=|incomplete|bad_rows|FAIL|ERROR' "/tmp/${RUN_TAG}_${label}_n${idx}.log" || tail -n 30 "/tmp/${RUN_TAG}_${label}_n${idx}.log"
    fi
    rm -f "/tmp/${RUN_TAG}_${label}_n${idx}.log"
    ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no -p 22 root@"${NODES[$idx]}" "rm -rf /dev/shm/${RUN_TAG}_${label}_n${idx}" 2>/dev/null || true
  done
  echo "=== END $label (any_fail=$any_fail) ==="
  return $any_fail
}

FAIL_ORDER=0
FAIL_INCAST=0
run_32p "mte_order" "$WORK/bin_order/probe.o" 29531 mte_order.py --lanes 16 --rounds 512 --modes C1 FAN1 FAN8 FAN16 || FAIL_ORDER=$?
run_32p "mte_incast" "$WORK/bin_incast/probe.o" 29532 mte_incast.py || FAIL_INCAST=$?
echo "=== SUMMARY: FAIL_ORDER=$FAIL_ORDER FAIL_INCAST=$FAIL_INCAST ==="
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

#!/usr/bin/env python3
"""Green-zone 16P CCU baseline verification runner (strictly matches blue-zone 55e2758e source)."""
import argparse, glob, json, os, pathlib, subprocess, sys, time

HOSTS = ("141.62.19.18", "141.62.19.63")
CONTAINER = "tilexr-pr229-c00996840"
EXP = "/home/c00996840/ai/ccu_green_baseline_20261223"
BASE_REPO = "/home/c00996840/ai/TileXR-pr229"
BUNDLE_PATH = pathlib.Path(__file__).resolve().parent / "bundle.tar.gz"


def find_key():
    cands = [
        os.path.expanduser("~/.ssh/npass_id_rsa"),
        os.path.expanduser("~/npass_id_rsa"),
        "npass_id_rsa",
    ] + glob.glob("C:/Users/*/.ssh/npass_id_rsa")
    key = next((p for p in cands if os.path.isfile(p)), None)
    if not key:
        print("ERROR: npass_id_rsa not found", file=sys.stderr)
        sys.exit(1)
    return key


def ssh_cmd(key, ip, cmd, input_bytes=None, timeout=180):
    return subprocess.run(
        ["ssh", "-i", key, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
         "-o", "ConnectTimeout=10", f"root@{ip}", cmd],
        input=input_bytes, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
    )


def get_idle_npus(key, ip):
    r = ssh_cmd(key, ip, "npu-smi info", timeout=20)
    if r.returncode != 0:
        return []
    txt = r.stdout.decode("utf-8", "replace")
    return [d for d in range(8) if f"No running processes found in NPU {d}" in txt]


def setup_and_build_variant(key, ips, variant, bin_name, first_init=False):
    bundle_bytes = BUNDLE_PATH.read_bytes() if first_init else None

    def make_build_sh():
        init_part = ""
        if first_init:
            init_part = f"""
rm -rf "{EXP}"
mkdir -p "{EXP}/src" "{EXP}/variants" "{EXP}/bld" "{EXP}/logs"
cp -a "{BASE_REPO}/." "{EXP}/src/"
rm -rf "{EXP}/src/build" "{EXP}/src/results" "{EXP}/src/install"
tar -xzf - -C "{EXP}"
cp -a "{EXP}/base/." "{EXP}/src/"
rm -rf "{EXP}/base"
"""
        return f"""set -euo pipefail
{init_part}
cp -f "{EXP}/variants/{variant}/rt.cpp" "{EXP}/src/src/comm/ccu/host/tilexr_ccu_direct_runtime.cpp"
cp -f "{EXP}/variants/{variant}/bench.cpp" "{EXP}/src/tests/ccu/ccu_2p_pingpong_ms_bench.cpp"
cp -f "{EXP}/variants/{variant}/kern.cpp" "{EXP}/src/tests/ccu/ccu_2p_pingpong_ms_kernel.cpp"

docker exec {CONTAINER} bash -lc '
set -euo pipefail
CANN="/usr/local/Ascend/cann-9.2.0"
set +u; source "$CANN/set_env.sh" </dev/null >/dev/null 2>&1 || source /usr/local/Ascend/ascend-toolkit/set_env.sh </dev/null >/dev/null 2>&1; set -u
EXP="{EXP}"
if [ ! -f "$EXP/bld/Makefile" ]; then
    cmake -S "$EXP/src" -B "$EXP/bld" -DCMAKE_BUILD_TYPE=Release -DTILEXR_ENABLE_TESTS=OFF -DTILEXR_ENABLE_PYTHON=OFF >/dev/null
fi
cmake --build "$EXP/bld" --target tile-comm -j16 >/dev/null

CCE_FLAGS=(
    --cce-aicore-arch=dav-c310 -x cce -O2 -std=c++17
    -I"$EXP/src/include" -I"$EXP/src/src/comm" -I"$EXP/src/src/common"
    -I"$CANN/aarch64-linux/include" -I"$CANN/aarch64-linux/pkg_inc"
    -I"$CANN/aarch64-linux/pkg_inc/runtime"
    -I"$CANN/aarch64-linux/tikcpp/tikcfw" -I"$CANN/aarch64-linux/tikcpp/tikcfw/impl"
    -I"$CANN/aarch64-linux/tikcpp/tikcfw/interface"
    --cce-auto-sync=on -mllvm -cce-aicore-stack-size=0x8000
    -mllvm -cce-aicore-function-stack-size=0x8000
    -mllvm -cce-aicore-record-overflow=true
    -mllvm -cce-aicore-addr-transform -mllvm -cce-aicore-dcci-insert-for-scalar=false
)
bisheng "${{CCE_FLAGS[@]}}" -c "$EXP/src/tests/ccu/ccu_2p_pingpong_ms_kernel.cpp" -o "$EXP/bld/k2p_rel.o"
ld.lld -m aicorelinux -Ttext=0 "$EXP/bld/k2p_rel.o" --static --allow-multiple-definition -o "$EXP/bld/k2p_{variant}.o"

if [ ! -f "$EXP/bld/clk.o" ]; then
cat > "$EXP/bld/clk_kernel.cpp" << "EOF"
#include "kernel_operator.h"
extern "C" __global__ __aicore__ void ccu_sys_cnt_clock_kernel(GM_ADDR outGm, uint64_t waitTicks) {{
    if (g_coreType != AscendC::AIV || AscendC::GetBlockIdx() != 0) return;
    __gm__ uint64_t* out = reinterpret_cast<__gm__ uint64_t*>(outGm);
    const uint64_t t0 = static_cast<uint64_t>(AscendC::GetSystemCycle());
    uint64_t t1 = t0;
    while (t1 - t0 < waitTicks) t1 = static_cast<uint64_t>(AscendC::GetSystemCycle());
    AscendC::WriteGmBypassDCache<uint64_t>(out, t0);
    AscendC::WriteGmBypassDCache<uint64_t>(out + 1, t1);
    AscendC::DataSyncBarrier<AscendC::MemDsbT::ALL>();
}}
EOF
bisheng "${{CCE_FLAGS[@]}}" -c "$EXP/bld/clk_kernel.cpp" -o "$EXP/bld/clk_rel.o"
ld.lld -m aicorelinux -Ttext=0 "$EXP/bld/clk_rel.o" --static --allow-multiple-definition -o "$EXP/bld/clk.o"
fi

g++ -O2 -std=c++17 -DTILEXR_CCU_TESTING=1 \
    -I"$EXP/src/include" -I"$EXP/src/src/comm" -I"$EXP/src/src/common" \
    -I"$EXP/bld/src/comm/include" -I"$EXP/src/3rdparty" -I"$EXP/src/3rdparty/spdlog/include" \
    -I"$CANN/aarch64-linux/include" -I"$CANN/aarch64-linux/pkg_inc" -I"$CANN/aarch64-linux/pkg_inc/runtime" \
    -I/usr/local/Ascend/driver/include -I/usr/local/Ascend/driver/kernel/inc \
    "$EXP/src/tests/ccu/ccu_2p_pingpong_ms_bench.cpp" \
    -L"$EXP/bld/src/comm" -L"$CANN/aarch64-linux/lib64" -L/usr/local/Ascend/driver/lib64/driver \
    -Wl,-rpath,"$EXP/bld/src/comm:$CANN/aarch64-linux/lib64:/usr/local/Ascend/driver/lib64/driver" \
    -ltile-comm -lascendcl -lruntime -lascend_hal -ldl -lpthread \
    -o "$EXP/bld/{bin_name}"
cp -f "$EXP/bld/src/comm/libtile-comm.so" "$EXP/bld/libtile-comm-{variant}.so"
echo "BUILT {variant} -> {bin_name}"
'
"""

    sh = make_build_sh()
    procs = []
    for ip in ips:
        p = subprocess.Popen(
            ["ssh", "-i", key, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
             "-o", "ConnectTimeout=10", f"root@{ip}", sh],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        procs.append((ip, p))
    for ip, p in procs:
        out, err = p.communicate(input=bundle_bytes, timeout=240)
        if p.returncode != 0:
            print(f"BUILD_FAIL {variant} on {ip}: {out.decode('utf-8','replace')[-600:]} | {err.decode('utf-8','replace')[-600:]}", file=sys.stderr)
            sys.exit(1)
        print(f"[BUILD OK] {variant} on {ip}", flush=True)


def run_2p(key, h0, d0, h1, d1, variant, bin_name, extra_args, port, tag):
    comm_ip = "127.0.0.1" if h0 == h1 else h0
    def mk_cmd(rank, dev):
        outf = f"{EXP}/logs/{tag}_r{rank}.out"
        errf = f"{EXP}/logs/{tag}_r{rank}.err"
        return (
            f"docker exec {CONTAINER} bash -lc '"
            f"set -euo pipefail; CANN=/usr/local/Ascend/cann-9.2.0; "
            f"set +u; source \"$CANN/set_env.sh\" </dev/null >/dev/null 2>&1 || source /usr/local/Ascend/ascend-toolkit/set_env.sh </dev/null >/dev/null 2>&1; set -u; "
            f"cp -f {EXP}/bld/libtile-comm-{variant}.so {EXP}/bld/src/comm/libtile-comm.so; "
            f"timeout --signal=TERM 180s {EXP}/bld/{bin_name} "
            f"--rank {rank} --device {dev} --comm-id {comm_ip}:{port} {extra_args} "
            f"--trigger-kernel {EXP}/bld/k2p_{variant}.o --clock-kernel {EXP}/bld/clk.o "
            f"> {outf} 2> {errf}'"
        )
    p1 = subprocess.Popen(["ssh", "-i", key, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", f"root@{h1}", mk_cmd(1, d1)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    p0 = subprocess.Popen(["ssh", "-i", key, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", f"root@{h0}", mk_cmd(0, d0)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    o0, e0 = p0.communicate(timeout=200)
    o1, e1 = p1.communicate(timeout=200)
    if p0.returncode != 0 or p1.returncode != 0:
        er0 = ssh_cmd(key, h0, f"tail -n 20 {EXP}/logs/{tag}_r0.err 2>&1 || true").stdout.decode("utf-8", "replace")
        er1 = ssh_cmd(key, h1, f"tail -n 20 {EXP}/logs/{tag}_r1.err 2>&1 || true").stdout.decode("utf-8", "replace")
        print(f"RUN_FAIL {tag} r0={p0.returncode} r1={p1.returncode}\nR0:{er0}\nR1:{er1}", file=sys.stderr)
        sys.exit(1)
    rd = ssh_cmd(key, h0, f"grep -E '^\\{{\"type\":' {EXP}/logs/{tag}_r0.out || true")
    rows = [json.loads(l.strip()) for l in rd.stdout.decode("utf-8", "replace").splitlines() if l.strip().startswith("{")]
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", choices=["1", "2", "cleanup"], default="1")
    args = ap.parse_args()
    key = find_key()

    if args.phase == "cleanup":
        for ip in HOSTS:
            r = ssh_cmd(key, ip, f"du -sh {EXP} 2>&1 || true; rm -rf {EXP}; ls -ld {EXP} 2>&1 || true; df -h /home | tail -n 1")
            print(f"=== CLEANUP {ip} ===\n{r.stdout.decode('utf-8','replace').strip()}")
        return

    # Pre-check idle NPUs
    idle18 = get_idle_npus(key, HOSTS[0])
    idle63 = get_idle_npus(key, HOSTS[1])
    print(f"[IDLE-PRE] 18={idle18} 63={idle63}", flush=True)

    if args.phase == "1":
        if not ({0, 1, 4}.issubset(set(idle18)) and {0, 4}.issubset(set(idle63))):
            print(f"ERROR: required NPUs busy (18={idle18}, 63={idle63})", file=sys.stderr)
            sys.exit(1)

        # Build RTT, fiveports, dualdie in parallel on both hosts
        setup_and_build_variant(key, HOSTS, "rtt",       "moonep_rtt_matrix", first_init=True)
        setup_and_build_variant(key, HOSTS, "fiveports", "moonep_5p_mpps",    first_init=False)
        setup_and_build_variant(key, [HOSTS[0]], "dualdie", "moonep_dualdie", first_init=False)

        port = 47200
        # --- Suite A: Dual-Die 2x2 RTT (10,000 rounds/pt) ---
        print("\n=== SUITE_A_RTT_10K ===", flush=True)
        rtt_pairs = [
            ("intra_0_1", HOSTS[0], 0, HOSTS[0], 1, "--suite full_rtt_matrix --rounds 1000 --batches 10 --samecard"),
            ("intra_0_4", HOSTS[0], 0, HOSTS[0], 4, "--suite full_rtt_matrix --rounds 1000 --batches 10"),
            ("inter_0_0", HOSTS[0], 0, HOSTS[1], 0, "--suite full_rtt_matrix --rounds 1000 --batches 10"),
            ("inter_0_4", HOSTS[0], 0, HOSTS[1], 4, "--suite full_rtt_matrix --rounds 1000 --batches 10"),
        ]
        for tag, h0, d0, h1, d1, ex in rtt_pairs:
            port += 1
            rows = run_2p(key, h0, d0, h1, d1, "rtt", "moonep_rtt_matrix", f"{ex} --tag {tag}", port, f"rtt_{tag}")
            for r in rows:
                if r.get("type") == "samecard_rtt_row":
                    print(f"SC {tag} dev={r['device']} {r['case']} {r['primitive']}: mean={r['mean_us']:.3f}us 1way={r['one_way_mean_us']:.3f}us jit={r.get('jitter_us',0):.3f}")
                elif r.get("type") == "full_rtt_row" and int(r.get("init_rank", 0)) == 0:
                    if r["primitive"] in ("SyncCke", "SyncXn", "MS_to_MS", "HBM_to_HBM", "HBM_to_MS_to_HBM"):
                        print(f"RTT {tag} {r['channel']} {r['primitive']} D{r['r0_die']}D{r['r1_die']}: mean={r['mean_us']:.3f}us 1way={r['one_way_mean_us']:.3f}us jit={r.get('jitter_us',0):.3f}")

        # --- Suite B: 5-Ports 256B~64K (1J vs 4J/2J last-pkt-CKE, Intra + Inter) ---
        print("\n=== SUITE_B_5PORTS_BW_MPPS ===", flush=True)
        b_runs = [
            ("intra_1j", HOSTS[0], 0, HOSTS[0], 1, "--suite p10_c6_35buf_probe --c6-jettys 1 --c6-sq-depth 64 --last-pkt-cke 1"),
            ("intra_4j", HOSTS[0], 0, HOSTS[0], 1, "--suite p10_c6_35buf_probe --c6-jettys 4 --c6-sq-depth 64 --last-pkt-cke 1"),
            ("inter_1j", HOSTS[0], 0, HOSTS[1], 0, "--suite p10_c6_35buf_probe --c6-jettys 1 --c6-sq-depth 128 --last-pkt-cke 1"),
            ("inter_2j", HOSTS[0], 0, HOSTS[1], 0, "--suite p10_c6_35buf_probe --c6-jettys 2 --c6-sq-depth 128 --last-pkt-cke 1"),
        ]
        for tag, h0, d0, h1, d1, ex in b_runs:
            port += 1
            rows = run_2p(key, h0, d0, h1, d1, "fiveports", "moonep_5p_mpps", ex, port, f"fp_{tag}")
            for r in rows:
                blk = int(r["block_bytes"])
                bw = float(r["bw_median_gbps"])
                mpps = bw * 1e9 / blk / 1e6
                print(f"FP {tag} {r['channel']} B={blk} J={r.get('c6_jettys')} sqD={r.get('c6_sq_depth')} L={r.get('hw_loops')} Bufs={r.get('num_banks')} BW={bw:.2f}G Mpps={mpps:.2f} v={r.get('verified')}")

        # --- Suite C: Dual-Die (D0+D1) Concurrent Mpps Ceiling ---
        print("\n=== SUITE_C_DUALDIE_MPPS ===", flush=True)
        port += 1
        rows = run_2p(key, HOSTS[0], 0, HOSTS[0], 1, "dualdie", "moonep_dualdie", "--suite dual_die_mpps", port, "dd_0_1")
        for r in rows:
            blk = int(r["block_bytes"])
            bw = float(r["bw_median_gbps"])
            mpps = bw * 1e9 / blk / 1e6
            print(f"DD {r.get('case')} B={blk} BW={bw:.2f}G Mpps={mpps:.2f} v={r.get('verified')}")

    elif args.phase == "2":
        if len(idle18) < 8:
            print(f"ERROR: 18 needs 8 idle NPUs, got {idle18}", file=sys.stderr)
            sys.exit(1)
        setup_and_build_variant(key, [HOSTS[0]], "eightp15p", "moonep_8p15p", first_init=False)
        print("\n=== SUITE_D_8P_15PORT_DUALDIE ===", flush=True)
        sh_8p = f"""docker exec {CONTAINER} bash -lc '
set -euo pipefail
CANN=/usr/local/Ascend/cann-9.2.0
set +u; source "$CANN/set_env.sh" </dev/null >/dev/null 2>&1 || source /usr/local/Ascend/ascend-toolkit/set_env.sh </dev/null >/dev/null 2>&1; set -u
EXP="{EXP}"
cp -f "$EXP/bld/libtile-comm-eightp15p.so" "$EXP/bld/src/comm/libtile-comm.so"
PIDS=()
for r in 7 6 5 4 3 2 1 0; do
    timeout --signal=TERM 120s "$EXP/bld/moonep_8p15p" \
        --rank "$r" --device "$r" --comm-id "127.0.0.1:47290" \
        --suite dual_8p_15port \
        --trigger-kernel "$EXP/bld/k2p_eightp15p.o" --clock-kernel "$EXP/bld/clk.o" \
        > "$EXP/logs/8p15p_r${{r}}.out" 2> "$EXP/logs/8p15p_r${{r}}.err" &
    PIDS+=("$!")
done
rc=0
for pid in "${{PIDS[@]}}"; do wait "$pid" || rc=1; done
if [ "$rc" -ne 0 ]; then
    tail -n 20 "$EXP/logs/8p15p_r0.err" >&2 || true
    exit 1
fi
grep -E "^\\{{\"type\":" "$EXP/logs/8p15p_r0.out"
'"""
        rr = ssh_cmd(key, HOSTS[0], sh_8p, timeout=180)
        if rr.returncode != 0:
            print(f"8P15P_FAIL: {rr.stderr.decode('utf-8','replace')[-600:]}", file=sys.stderr)
            sys.exit(1)
        for ln in rr.stdout.decode("utf-8", "replace").splitlines():
            if ln.strip().startswith("{"):
                r = json.loads(ln.strip())
                blk = int(r["block_bytes"])
                bw = float(r["bw_median_gbps"])
                mpps = bw * 1e9 / blk / 1e6
                print(f"8P15P {r.get('case')} B={blk} BW={bw:.2f}G Mpps={mpps:.2f} v={r.get('verified')}")

    print(f"\n[IDLE-POST] 18={get_idle_npus(key, HOSTS[0])} 63={get_idle_npus(key, HOSTS[1])}", flush=True)


if __name__ == "__main__":
    main()

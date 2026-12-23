#!/usr/bin/env python3
"""Prepare green 16P environment on 141.62.19.18 & 141.62.19.63 and install run_16p_one.py."""
import json
import os
import subprocess
import sys

KEY = os.path.expanduser("~/.ssh/npass_id_rsa")
H18 = "141.62.19.18"
H63 = "141.62.19.63"
BASE = "/home/c00996840/ai/TileXR-combine-ccu"
SSH = [
    "ssh", "-i", KEY,
    "-o", "BatchMode=yes",
    "-o", "StrictHostKeyChecking=no",
    "-o", "ConnectTimeout=8",
]

RUN_RANK_CTR = r"""#!/usr/bin/env bash
set -euo pipefail
B=/home/c00996840/ai/TileXR-combine-ccu
for f in /usr/local/Ascend/cann-9.2.0/set_env.sh /usr/local/Ascend/ascend-toolkit/set_env.sh; do
  [ -f "$f" ] && { source "$f"; break; }
done
export LD_LIBRARY_PATH="$B/install/lib64:${LD_LIBRARY_PATH:-}"
export TILEXR_UDMA_ROOTINFO_PATH="$B/hccl_rootinfo_sp1.json"
export TILEXR_ENABLE_UDMA=1
export TILEXR_UDMA_SHARED_QP_COUNT=24
export TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT=16
exec "$@"
"""

RUN_16P_ONE = r'''#!/usr/bin/env python3
import argparse, json, shlex, statistics, subprocess, sys, time
from pathlib import Path

B = Path("/home/c00996840/ai/TileXR-combine-ccu")
C = "tilexr-pr229-c00996840"
H18 = "141.62.19.18"
H63 = "141.62.19.63"

for p in ("src/tests/moonep_combine_ht", "src/tests/moonep_combine_ht/perf_suite/common"):
    sys.path.insert(0, str(B / p))
from profile_trace import timing_cycles


def get_idle():
    a = subprocess.check_output(
        'npu-smi info | grep -c "No running processes found in NPU" || true',
        shell=True, text=True,
    ).strip()
    b = subprocess.check_output(
        f'ssh -n -o BatchMode=yes root@{H63} "npu-smi info | grep -c \'No running processes found in NPU\' || true"',
        shell=True, text=True,
    ).strip()
    return [int(a), int(b)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    ap.add_argument("--ccu", type=int, default=0)
    ap.add_argument("--opt", type=int, default=8)
    ap.add_argument("--d1", type=int, default=0)
    ap.add_argument("--pct", type=int, default=40)
    ap.add_argument("--port", type=int, default=42200)
    ap.add_argument("--warmup", type=int, default=2)
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--chunk", type=int, default=1024)
    ap.add_argument("--intra-cores", type=int, default=8)
    ap.add_argument("--inter-cores", type=int, default=8)
    ap.add_argument("--reducers", type=int, default=24)
    ap.add_argument("--final-pipeline", type=int, default=1)
    ap.add_argument("--final-blocks", type=int, default=24)
    ap.add_argument("--verify", default="first-last")
    ap.add_argument("--ccu-prof", type=int, default=0)
    ap.add_argument("--cycles-per-us", type=float, default=1000.0)
    ap.add_argument("--timeout", type=int, default=240)
    args = ap.parse_args()

    st0 = get_idle()
    if st0 != [8, 8]:
        print(json.dumps({"tag": args.tag, "ok": False, "reason": "npu_busy", "idle_before": st0}, indent=2))
        sys.exit(2)

    out = B / "results" / args.tag
    subprocess.run(f"rm -rf {shlex.quote(str(out))} && mkdir -p {shlex.quote(str(out))}", shell=True, check=True)
    subprocess.run(
        f'ssh -n -o BatchMode=yes root@{H63} "rm -rf {shlex.quote(str(out))} && mkdir -p {shlex.quote(str(out))}"',
        shell=True, check=True,
    )

    it = args.warmup + args.rounds
    launch_blocks = args.intra_cores + args.inter_cores + args.reducers + (args.final_pipeline * args.final_blocks)
    procs = []
    t0 = time.time()
    rcs = {}
    timed_out = False
    try:
        for r in range(16):
            rd = out / f"rank-{r}"
            if r < 8:
                rd.mkdir(parents=True, exist_ok=True)
            else:
                subprocess.run(f'ssh -n -o BatchMode=yes root@{H63} "mkdir -p {shlex.quote(str(rd))}"', shell=True, check=True)
            a = [
                str(B / "install/bin/deepep_combine"),
                "--mode", "pipeline", "--world", "16", "--rank", str(r), "--device", str(r % 8),
                "--domain", "209", "--tokens", "8192", "--hidden", "7168", "--topk", "6", "--experts", "256",
                "--routes", str(B / "routes_ep16.u8"),
                "--iterations", str(it), "--verify", args.verify,
                "--intra-cores", str(args.intra_cores), "--inter-cores", str(args.inter_cores),
                "--reducers", str(args.reducers),
                "--port0-jetties", "2", "--port1-jetties", "1",
                "--peer-slots", "1", "--batch-rounds", "1", "--wait", "0",
                "--visit-policy", "0", "--rotate-start-by-chunk", "0",
                "--chunk", str(args.chunk), "--splits", "1",
                "--final-reduce-pipeline", str(args.final_pipeline), "--final-blocks", str(args.final_blocks),
                "--input-staging", "registered", "--actual-input-rows", "0",
                "--dedup", "server", "--ep-group-size", "0",
                "--intra-clos-percent", "0", "--inter-gather-cores", "0", "--gather-visit-policy", "0",
                "--intra-direct", str(args.d1), "--gather-lead", "1",
                "--profile", str(rd / "capture"), "--timing-only", "1", "--clock-align", "1",
            ]
            if args.ccu:
                a += [
                    "--ccu-offload", "1",
                    "--ccu-opt-level", str(args.opt),
                    "--ccu-intra-clos-percent", str(args.pct),
                ]
                if args.ccu_prof:
                    a += ["--profile-breakdown-dir", str(rd / "ccu_prof"), "--cycles-per-us", str(args.cycles_per_us)]
            inn = f"TILEXR_COMM_ID={H18}:{args.port} {B}/run_rank_ctr.sh " + " ".join(shlex.quote(x) for x in a) + f" > {shlex.quote(str(rd / 'stdout.log'))} 2>&1"
            if r < 8:
                cmd = ["docker", "exec", C, "bash", "-lc", inn]
            else:
                cmd = ["ssh", "-n", "-o", "BatchMode=yes", f"root@{H63}", f"docker exec {C} bash -lc " + shlex.quote(inn)]
            procs.append((r, subprocess.Popen(cmd)))

        dl = time.time() + args.timeout
        while len(rcs) < 16 and time.time() < dl:
            for r, p in procs:
                if r not in rcs and p.poll() is not None:
                    rcs[r] = p.poll()
            if any(v != 0 for v in rcs.values()):
                break
            time.sleep(0.2)
        if len(rcs) < 16 and time.time() >= dl:
            timed_out = True
        for r, p in procs:
            if p.poll() is None:
                p.terminate()
        for r, p in procs:
            try:
                rcs[r] = p.wait(timeout=15)
            except Exception:
                p.kill()
                rcs[r] = -9
    finally:
        for _, p in procs:
            if p.poll() is None:
                p.kill()

    wall = round(time.time() - t0, 2)
    subprocess.run(f"scp -q -r -o BatchMode=yes root@{H63}:{shlex.quote(str(out))}/rank-* {shlex.quote(str(out))}/", shell=True)

    clean = 0
    pass_cnt = 0
    prep = []
    errs = []
    by_op = {}
    by_acl = {}
    parse_errs = []

    for r in range(16):
        f = out / f"rank-{r}/stdout.log"
        so = f.read_text(errors="replace") if f.exists() else ""
        if "combine_ht_ccu_cleanup" in so and "ret=0" in so:
            clean += 1
        for line in so.splitlines():
            if ("dual-die prepared" in line or "prepared " in line) and r in (0, 4, 8) and len(prep) < 8:
                prep.append(f"r{r}: {line}")
            if line.startswith(f"world=16 rank={r} mode=pipeline "):
                kv = dict(x.split("=", 1) for x in line.split() if "=" in x)
                if kv.get("correctness") == "pass":
                    rd_idx = int(kv["round"])
                    if rd_idx >= args.warmup:
                        pass_cnt += 1
                        by_acl.setdefault(rd_idx, []).append(float(kv["acl_us"]))
                        rec = out / f"rank-{r}/capture.rank{r}.round{rd_idx}.records"
                        if rec.exists():
                            try:
                                by_op.setdefault(rd_idx, []).append(timing_cycles(rec, r, launch_blocks) / args.cycles_per_us)
                            except Exception as exc:
                                if len(parse_errs) < 4:
                                    parse_errs.append(f"r{r} rd{rd_idx}: {exc}")
            if any(k in line.lower() for k in ("error", "fail", "mismatch", "prepare:", "abort", "exception")) and "WARN" not in line and len(errs) < 10:
                errs.append(f"r{r}: {line}")

    op_samples = [round(max(v), 2) for _, v in sorted(by_op.items()) if len(v) == 16]
    acl_samples = [round(max(v), 2) for _, v in sorted(by_acl.items()) if len(v) == 16]
    time.sleep(1)
    st1 = get_idle()
    op_med = round(statistics.median(op_samples), 2) if op_samples else None
    acl_med = round(statistics.median(acl_samples), 2) if acl_samples else None
    bw = round(704.643072 / (op_med / 1000.0), 2) if op_med else None

    res = {
        "tag": args.tag,
        "ok": all(v == 0 for v in rcs.values()) and (not timed_out) and pass_cnt == 16 * args.rounds,
        "timed_out": timed_out,
        "wall_s": wall,
        "launch_blocks": launch_blocks,
        "bad_rcs": {str(k): v for k, v in rcs.items() if v != 0},
        "ccu_cleanup_ok": clean,
        "measured_pass": f"{pass_cnt}/{16 * args.rounds}",
        "op_med_us": op_med,
        "op_min_max_us": [min(op_samples), max(op_samples)] if op_samples else None,
        "op_samples": op_samples,
        "acl_med_us": acl_med,
        "acl_min_max_us": [min(acl_samples), max(acl_samples)] if acl_samples else None,
        "algbw_gbs": bw,
        "prep": prep,
        "parse_errs": parse_errs,
        "errs": errs,
        "idle_before": st0,
        "idle_after": st1,
    }
    (out / "summary.json").write_text(json.dumps(res, indent=2) + "\n")
    print(json.dumps(res, indent=2))
    if not res["ok"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
'''


def run_ssh(host, cmd, stdin_bytes=None, timeout=60):
    p = subprocess.run(
        SSH + [f"root@{host}", cmd],
        input=stdin_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=timeout,
    )
    return p.returncode, p.stdout.decode("utf-8", "replace")


def main():
    # 1. Write run_rank_ctr.sh and run_16p_one.py to 18, sync run_rank_ctr.sh to 63
    rc, out = run_ssh(H18, f"cat > {BASE}/run_rank_ctr.sh && chmod +x {BASE}/run_rank_ctr.sh", RUN_RANK_CTR.encode("utf-8"))
    if rc != 0:
        raise RuntimeError(f"write run_rank_ctr.sh failed: {out}")
    rc, out = run_ssh(H18, f"cat > {BASE}/run_16p_one.py && chmod +x {BASE}/run_16p_one.py", RUN_16P_ONE.encode("utf-8"))
    if rc != 0:
        raise RuntimeError(f"write run_16p_one.py failed: {out}")

    prep_sh = r"""set -euo pipefail
B=/home/c00996840/ai/TileXR-combine-ccu
H63=141.62.19.63
mkdir -p "$B/results"
if [ ! -f "$B/routes_ep16.u8" ]; then
  python3 -c "import sys;sys.path.insert(0,'$B/src/tests/moonep_combine_ht');from pathlib import Path;from perf_suite.common.benchmark import generate_routes;generate_routes(Path('$B/routes_ep16.u8'),16,8192,6,256)"
fi
scp -q -o BatchMode=yes "$B/routes_ep16.u8" root@$H63:"$B/routes_ep16.u8"
scp -q -o BatchMode=yes "$B/run_rank_ctr.sh" root@$H63:"$B/run_rank_ctr.sh"
python3 - <<'PY'
import hashlib, json, subprocess
B = "/home/c00996840/ai/TileXR-combine-ccu"
def chk(path):
    d = json.load(open(path))
    ranks = d.get("rank_list") or d.get("ranks") or []
    r0 = ranks[0] if ranks else {}
    lv = [(x.get("layer"), x.get("inst_id") or x.get("instance_id"), x.get("net_type")) for x in (r0.get("levels") or r0.get("level_list") or [])]
    return {"n": len(ranks), "lv0": lv, "topo": d.get("topo_file_path") or d.get("topo_path")}
out = {
    "routes_sha": hashlib.sha256(open(f"{B}/routes_ep16.u8", "rb").read()).hexdigest()[:16],
    "routes_bytes": len(open(f"{B}/routes_ep16.u8", "rb").read()),
    "r18": chk(f"{B}/hccl_rootinfo_sp1.json"),
    "idle18": int(subprocess.check_output('npu-smi info|grep -c "No running processes found in NPU"||true', shell=True, text=True).strip()),
    "disk18": subprocess.check_output("df -h /home | tail -n 1", shell=True, text=True).strip(),
}
print("===JSON===")
print(json.dumps(out))
PY
"""
    rc, out = run_ssh(H18, "tr -d '\\r' | bash -s", prep_sh.encode("utf-8"), timeout=45)
    if rc != 0 or "===JSON===" not in out:
        raise RuntimeError(f"prep18 rc={rc}:\n{out[-1200:]}")
    res = json.loads(out.split("===JSON===", 1)[1].strip())

    chk63 = r"""python3 - <<'PY'
import hashlib, json, subprocess
B = "/home/c00996840/ai/TileXR-combine-ccu"
d = json.load(open(f"{B}/hccl_rootinfo_sp1.json"))
ranks = d.get("rank_list") or d.get("ranks") or []
r0 = ranks[0] if ranks else {}
lv = [(x.get("layer"), x.get("inst_id") or x.get("instance_id"), x.get("net_type")) for x in (r0.get("levels") or r0.get("level_list") or [])]
print("===JSON===")
print(json.dumps({
    "routes_sha": hashlib.sha256(open(f"{B}/routes_ep16.u8", "rb").read()).hexdigest()[:16],
    "r63": {"n": len(ranks), "lv0": lv, "topo": d.get("topo_file_path") or d.get("topo_path")},
    "idle63": int(subprocess.check_output('npu-smi info|grep -c "No running processes found in NPU"||true', shell=True, text=True).strip()),
    "disk63": subprocess.check_output("df -h /home | tail -n 1", shell=True, text=True).strip(),
}))
PY
"""
    rc63, out63 = run_ssh(H63, "tr -d '\\r' | bash -s", chk63.encode("utf-8"), timeout=30)
    if rc63 != 0 or "===JSON===" not in out63:
        raise RuntimeError(f"chk63 rc={rc63}:\n{out63[-1200:]}")
    res.update(json.loads(out63.split("===JSON===", 1)[1].strip()))
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()

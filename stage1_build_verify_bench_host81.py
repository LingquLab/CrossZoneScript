"""Green launcher: build 487bff9, run full functional verify, and run official clock-align D0 vs D1 on .81."""

import contextlib
import io
import json
import pathlib
import subprocess
import sys

import build_combine_host81 as bld
import verify_combine_host81 as ver

HOST = "90.90.93.81"
REMOTE_ROOT = "/root/deepep-build-validation/ubx-ep16-combine-8806974-host81-v1"

REMOTE_CLOCK = r'''
import concurrent.futures, json, pathlib, re, subprocess, sys, time
ROOT = pathlib.Path(sys.argv[1])
SRC = ROOT / "source"
PY = ROOT / "runtime/bin/python"
CANN = pathlib.Path("/usr/local/Ascend/cann-9.3.0")
SHMEM_ROOT = pathlib.Path("/root/deepep-build-validation/polish-host81-frozenA-env-v1/sdk")
JIT_CACHE = ROOT / "jit-cache"
LOGS = ROOT / "clock-d0d1-logs"
LOGS.mkdir(parents=True, exist_ok=True)

def check_idle():
    smi = subprocess.run(["npu-smi", "info", "-m"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=15)
    maps = [(int(a[0]), int(a[2])) for ln in smi.stdout.splitlines() for a in [ln.split()] if len(a) >= 5 and all(x.isdigit() for x in a[:4])]
    def probe(mc):
        b, c = mc
        ha = ["npu-smi", "info", "-t", "health", "-i", str(b)] + (["-c", str(c)] if c else [])
        pa = ["npu-smi", "info", "-t", "proc-mem", "-i", str(b)] + (["-c", str(c)] if c else [])
        h = subprocess.run(ha, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10)
        p = subprocess.run(pa, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10)
        ok = h.returncode == 0 and any("health status" in l.lower() and "ok" in l.lower() for l in h.stdout.splitlines())
        pids = re.findall(r"Process id\s*:\s*(\d+)", p.stdout, re.I)
        return (ok, p.returncode == 0 and not pids)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        cards = list(pool.map(probe, maps))
    return {"ok": sum(1 for x in cards if x[0]), "idle16": len(cards) == 16 and all(x[0] and x[1] for x in cards)}

raw = subprocess.check_output(["bash", "--noprofile", "--norc", "-c", f"source {CANN}/set_env.sh >/dev/null 2>&1; env -0"]).decode("utf-8", errors="surrogateescape")
env = dict(x.split("=", 1) for x in raw.split("\0") if "=" in x)
env["SHMEM_ROOT"] = str(SHMEM_ROOT)
env["LD_LIBRARY_PATH"] = str(SHMEM_ROOT / "lib") + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
env["EP_JIT_CACHE_DIR"] = str(JIT_CACHE)
env["DEEP_JIT_CACHE_DIR"] = str(JIT_CACHE)
env["XDG_CACHE_HOME"] = str(JIT_CACHE)
env["DEEPEP_LL_BACKEND"] = "rdma"

ts = int(time.time())
out = {}
for meta_en, label, port_base in [("0", "d0", 29711), ("1", "d1", 29721)]:
    oj = ROOT / f"clock-{label}-{ts}.json"
    rd = ROOT / f"clock-{label}-runs-{ts}"
    cmd = [
        str(PY), str(SRC / "tests/elastic/test_ep_low_latency.py"),
        "--backend", "rdma", "--num-processes", "16", "--num-nodes", "1",
        "--num-tokens", "32", "64", "128", "--hidden", "3584", "--num-topk", "8", "--num-experts", "384",
        "--dtype", "fp8", "--fp8-scale-dtype", "int32", "--do-cpu-sync", "0", "--dispatch-only",
        "--clock-align", "--clock-align-mode", "graph", "--clock-align-replays", "1",
        "--clock-align-lead-us", "1000000", "--clock-align-interval-us", "1000",
        "--clock-align-calibration-windows", "3", "--clock-align-calibration-gap-secs", "1.0",
        "--warmup", "4", "--num-iters", "50", "--perf-tail", "50",
        "--correctness-repeats", "1", "--seed", "1", "--route", "normal",
        "--master-addr", "127.0.0.1", "--master-port", str(port_base),
        "--shmem-ip-port", f"tcp://127.0.0.1:{port_base + 1}",
        "--output-dir", str(rd), "--run-name", label, "--output", str(oj),
    ]
    log = LOGS / f"{label}.log"
    with log.open("w", encoding="utf-8") as fh:
        p = subprocess.run(cmd, env=dict(env, DEEPEP_UBX_EP16_COMBINE_META=meta_en), cwd=str(ROOT), stdout=fh, stderr=subprocess.STDOUT, timeout=600)
    if p.returncode == 0 and oj.is_file():
        data = json.loads(oj.read_text(encoding="utf-8"))
        per_bs = {}
        for r in data.get("results", []):
            b = r["config"]["B"]
            d = r.get("dispatch", {})
            ranks = d.get("ranks", [])
            means = [x["mean_us"] for x in ranks if isinstance(x, dict) and "mean_us" in x]
            p50s = [x["p50_us"] for x in ranks if isinstance(x, dict) and "p50_us" in x]
            p99s = [x["p99_us"] for x in ranks if isinstance(x, dict) and "p99_us" in x]
            per_bs[f"bs{b}"] = {
                "slow": round(d.get("slowest_rank_mean_us", max(means)), 2),
                "med": round(sorted(means)[len(means) // 2], 2),
                "p99": round(max(p99s), 2),
            }
        out[label] = per_bs
    else:
        out[f"{label}_err"] = log.read_text(encoding="utf-8", errors="replace")[-350:]

time.sleep(2)
out["post"] = check_idle()
print(json.dumps(out, ensure_ascii=True, separators=(",", ":")))
'''


def run_capture(fn):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn()
    lines = [l for l in buf.getvalue().splitlines() if l.strip()]
    return json.loads(lines[-1]) if lines else {"status": "EMPTY"}


def main():
    b_res = run_capture(bld.main)
    if b_res.get("status") != "BUILD_AND_CPU_IMPORT_PASS":
        sys.stdout.write(json.dumps({"build": b_res}, ensure_ascii=True, separators=(",", ":")) + "\n")
        return

    v_res = run_capture(ver.main)
    v_compact = {
        "status": v_res.get("status"),
        "d0_st": v_res.get("d0_st", {}).get("pass"),
        "d1_st": v_res.get("d1_st", {}).get("pass"),
        "worker": v_res.get("worker", {}).get("pass"),
        "m1_ok": v_res.get("summary", {}).get("m1_ok"),
        "m23_ok": all(x.get("ok") for x in v_res.get("summary", {}).get("m23", {}).values()) if v_res.get("summary") else False,
        "edges_ok": all(v_res.get("summary", {}).get("edges", {}).values()) if v_res.get("summary") else False,
    }
    if v_res.get("status") != "PASS":
        for k in ("d0_err", "d1_err", "worker_err"):
            if k in v_res:
                v_compact[k] = str(v_res[k])[:300]
        sys.stdout.write(json.dumps({"build": {"wheel_sha256": b_res["wheel_sha256"]}, "verify": v_compact}, ensure_ascii=True, separators=(",", ":")) + "\n")
        return

    pref = ver.find_ssh(HOST)
    cp = subprocess.run([*pref, f"python3 - {REMOTE_ROOT}"], input=REMOTE_CLOCK, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=1200)
    clock = json.loads(cp.stdout.strip().splitlines()[-1]) if cp.returncode == 0 and cp.stdout.strip() else {"rc": cp.returncode, "err": cp.stderr[-400:]}

    out = {
        "build": {"root": b_res["root"], "wheel_sha256": b_res["wheel_sha256"], "wheel_s": b_res.get("timings", {}).get("wheel_s")},
        "verify": v_compact,
        "clock_disp": clock,
    }
    line = json.dumps(out, ensure_ascii=True, separators=(",", ":"))
    assert len(line.encode("utf-8")) < 3200
    sys.stdout.write(line + "\n")


if __name__ == "__main__":
    main()

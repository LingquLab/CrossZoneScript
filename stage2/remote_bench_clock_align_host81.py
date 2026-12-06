"""Remote orchestrator on .81: official graph clock-align Dispatch D0/D1 + matching Combine V0/V1/V2."""

import concurrent.futures
import json
import os
import pathlib
import re
import subprocess
import sys
import time

ROOT = pathlib.Path("/root/deepep-build-validation/ubx-ep16-combine-stage2-c8fa5f5-host81-v1")
SRC = ROOT / "source"
PY = ROOT / "runtime/bin/python"
CANN = pathlib.Path("/usr/local/Ascend/cann-9.3.0")
SHMEM_ROOT = pathlib.Path("/root/deepep-build-validation/polish-host81-frozenA-env-v1/sdk")
JIT_CACHE = ROOT / "jit-cache"
LOGS = ROOT / "bench-clock-logs"


def check_cards_idle():
    smi_m = subprocess.run(["npu-smi", "info", "-m"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=15)
    maps = []
    for ln in smi_m.stdout.splitlines():
        a = ln.split()
        if len(a) >= 5 and all(x.isdigit() for x in a[:4]):
            maps.append((int(a[0]), int(a[2])))

    def probe(mc):
        b, c = mc
        ha = ["npu-smi", "info", "-t", "health", "-i", str(b)] + (["-c", str(c)] if c else [])
        pa = ["npu-smi", "info", "-t", "proc-mem", "-i", str(b)] + (["-c", str(c)] if c else [])
        h = subprocess.run(ha, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10)
        p = subprocess.run(pa, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10)
        ok = h.returncode == 0 and any("health status" in l.lower() and "ok" in l.lower() for l in h.stdout.splitlines())
        pids = re.findall(r"Process id\s*:\s*(\d+)", p.stdout, re.I)
        return (b, ok, p.returncode == 0 and not pids)

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        cards = list(pool.map(probe, maps))
    ok_cards = sum(1 for x in cards if x[1])
    busy = [x[0] for x in cards if not x[2]]
    return {"ok": ok_cards, "busy": len(busy), "idle16": len(cards) == 16 and ok_cards == 16 and not busy}


def build_env():
    raw = subprocess.check_output(
        ["bash", "--noprofile", "--norc", "-c", f"source {CANN}/set_env.sh >/dev/null 2>&1; env -0"]
    ).decode("utf-8", errors="surrogateescape")
    env = dict(x.split("=", 1) for x in raw.split("\0") if "=" in x)
    shmem_lib = str(SHMEM_ROOT / "lib")
    env["SHMEM_ROOT"] = str(SHMEM_ROOT)
    env["LD_LIBRARY_PATH"] = shmem_lib + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    env["EP_JIT_CACHE_DIR"] = str(JIT_CACHE)
    env["DEEP_JIT_CACHE_DIR"] = str(JIT_CACHE)
    env["XDG_CACHE_HOME"] = str(JIT_CACHE)
    env["DEEPEP_LL_BACKEND"] = "rdma"
    env["DEEPEP_UBX_EP16_COMBINE_OPT_MASK"] = os.environ.get("DEEPEP_UBX_EP16_COMBINE_OPT_MASK", "15")
    return env


def run_logged(name, cmd, env, timeout=600):
    log = LOGS / f"{name}.log"
    t0 = time.monotonic()
    with log.open("w", encoding="utf-8") as fh:
        p = subprocess.run([str(x) for x in cmd], env=env, cwd=str(ROOT), stdout=fh, stderr=subprocess.STDOUT, timeout=timeout)
    dt = round(time.monotonic() - t0, 1)
    tail = log.read_text(encoding="utf-8", errors="replace")[-600:] if p.returncode != 0 else ""
    return {"rc": p.returncode, "s": dt, "tail": tail}


def parse_st_dispatch(report_path):
    data = json.loads(report_path.read_text(encoding="utf-8"))
    out = {}
    for r in data.get("results", []):
        b = r["config"]["B"]
        d = r.get("dispatch", {})
        ranks = d.get("ranks", [])
        means = [x.get("mean_us") for x in ranks if isinstance(x, dict) and x.get("mean_us") is not None]
        p50s = [x.get("p50_us") for x in ranks if isinstance(x, dict) and x.get("p50_us") is not None]
        p99s = [x.get("p99_us") for x in ranks if isinstance(x, dict) and x.get("p99_us") is not None]
        out[f"bs{b}"] = {
            "slow_mean": round(d.get("slowest_rank_mean_us", max(means) if means else -1), 2),
            "med_mean": round(sorted(means)[len(means) // 2], 2) if means else -1,
            "slow_p50": round(max(p50s), 2) if p50s else -1,
            "slow_p99": round(max(p99s), 2) if p99s else -1,
        }
    return out


def main():
    LOGS.mkdir(parents=True, exist_ok=True)
    env = build_env()
    ts = int(time.time())
    report = {"status": "STARTING", "pre": check_cards_idle()}
    if not report["pre"]["idle16"]:
        report["status"] = "PREFLIGHT_BLOCKED"
        sys.stdout.write(json.dumps(report, ensure_ascii=True, separators=(",", ":")) + "\n")
        return

    # Dispatch D0/D1 already measured in iteration 2; run matching clock-align graph + profiler for Combine V0/V1/V2.
    if "--with-dispatch" in sys.argv:
        for meta_en, label, port_base in [("0", "d0", 29611), ("1", "d1", 29621)]:
            out_json = ROOT / f"bench-clock-{label}-{ts}.json"
            run_dir = ROOT / f"bench-clock-{label}-runs-{ts}"
            cmd = [
                PY, SRC / "tests/elastic/test_ep_low_latency.py",
                "--backend", "rdma",
                "--num-processes", "16", "--num-nodes", "1",
                "--num-tokens", "32", "64", "128",
                "--hidden", "3584", "--num-topk", "8", "--num-experts", "384",
                "--dtype", "fp8", "--fp8-scale-dtype", "int32",
                "--do-cpu-sync", "0", "--dispatch-only",
                "--clock-align", "--clock-align-mode", "graph",
                "--clock-align-replays", "1",
                "--clock-align-lead-us", "1000000",
                "--clock-align-interval-us", "1000",
                "--clock-align-calibration-windows", "3",
                "--clock-align-calibration-gap-secs", "1.0",
                "--warmup", "4", "--num-iters", "50", "--perf-tail", "50",
                "--correctness-repeats", "1", "--seed", "1", "--route", "normal",
                "--master-addr", "127.0.0.1", "--master-port", str(port_base),
                "--shmem-ip-port", f"tcp://127.0.0.1:{port_base + 1}",
                "--output-dir", run_dir, "--run-name", label,
                "--output", out_json,
            ]
            res = run_logged(f"clock_disp_{label}", cmd, dict(env, DEEPEP_UBX_EP16_COMBINE_META=meta_en), timeout=600)
            if res["rc"] == 0 and out_json.is_file():
                report[f"disp_{label}"] = parse_st_dispatch(out_json)
                report[f"disp_{label}_s"] = res["s"]
            else:
                report[f"disp_{label}_err"] = {"rc": res["rc"], "s": res["s"], "tail": res["tail"][-350:]}

    # 2. Matching clock-align graph + profiler kernel_details.csv for Combine V0, V1, V2 (BS=32, 64, 128).
    comb_json = ROOT / f"bench-clock-combine-{ts}.json"
    comb_cmd = [
        PY, ROOT / "bench-scripts/npu_bench_combine_clock_align.py",
        "--st-path", SRC / "tests/elastic/test_ep_low_latency.py",
        "--work-dir", ROOT / f"bench-clock-combine-runs-{ts}",
        "--out", comb_json,
        "--master-addr", "127.0.0.1", "--master-port", "29631",
        "--shmem-endpoint", "tcp://127.0.0.1:29632",
    ]
    cres = run_logged("clock_combine", comb_cmd, dict(env, DEEPEP_UBX_EP16_COMBINE_META="1"), timeout=600)
    if cres["rc"] == 0 and comb_json.is_file():
        report["combine"] = json.loads(comb_json.read_text(encoding="utf-8"))
        report["combine_s"] = cres["s"]
    else:
        report["combine_err"] = {"rc": cres["rc"], "s": cres["s"], "tail": cres["tail"][-450:]}

    time.sleep(2)
    report["post"] = check_cards_idle()
    ok = ("combine" in report and report["post"]["idle16"])
    report["status"] = "PASS" if ok else "PARTIAL_OR_FAIL"
    (ROOT / f"bench-clock-summary-{ts}.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    line = json.dumps(report, ensure_ascii=True, separators=(",", ":"))
    if len(line.encode("utf-8")) > 3200:
        for k in ("disp_d0_err", "disp_d1_err", "combine_err"):
            if k in report and isinstance(report[k], dict) and "tail" in report[k]:
                report[k]["tail"] = report[k]["tail"][-200:]
        line = json.dumps(report, ensure_ascii=True, separators=(",", ":"))
    sys.stdout.write(line + "\n")


if __name__ == "__main__":
    main()

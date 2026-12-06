"""Remote orchestrator on .81: official graph clock-align Dispatch D0/D1 + matching Combine V0/V1/V2."""

import concurrent.futures
import json
import os
import pathlib
import re
import subprocess
import sys
import time

ROOT = pathlib.Path("/root/deepep-build-validation/ubx-ep16-combine-profile-a844da6-host188-v1")
SRC = ROOT / "source"
PY = ROOT / "runtime/bin/python"
CANN = pathlib.Path("/usr/local/Ascend/cann-9.2.T101")
SHMEM_ROOT = pathlib.Path("/root/deepep-build-validation/frozen-A-sdk-host188-v1/shmem")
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


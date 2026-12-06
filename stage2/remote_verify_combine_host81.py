"""Remote orchestrator on 90.90.93.81: preflight -> D0 ST -> M1/M2/M3 NPU verify -> post-idle."""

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
LOGS = ROOT / "verify-logs"
JIT_CACHE = ROOT / "jit-cache"


def check_cards_idle():
    import concurrent.futures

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
        return (b, ok, p.returncode == 0 and not pids, pids)

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        cards = list(pool.map(probe, maps))
    ok_cards = sum(1 for x in cards if x[1])
    busy = [{"npu": x[0], "pids": x[3]} for x in cards if not x[2]]
    return {"rc": smi_m.returncode, "ok_cards": ok_cards, "busy": busy, "idle16": len(cards) == 16 and ok_cards == 16 and not busy}


def check_vec56(env):
    code = (
        "import ctypes, json; "
        f"l=ctypes.CDLL('{CANN}/lib64/libascendcl.so'); "
        "c=ctypes.c_int32(-1); l.aclrtGetDeviceCount.argtypes=[ctypes.POINTER(ctypes.c_int32)]; "
        "rc=l.aclrtGetDeviceCount(ctypes.byref(c)); "
        "l.aclInit.argtypes=[ctypes.c_char_p]; irc=l.aclInit(None); "
        "l.aclrtGetDeviceInfo.argtypes=[ctypes.c_uint32,ctypes.c_int,ctypes.POINTER(ctypes.c_int64)]; "
        "vs=[int((v:=ctypes.c_int64(-1), l.aclrtGetDeviceInfo(i,201,ctypes.byref(v)), v.value)[2]) for i in range(max(0,min(16,c.value)))]; "
        "irc==0 and l.aclFinalize(); "
        "print(json.dumps([int(rc), int(c.value), vs==[56]*16]))"
    )
    p = subprocess.run([str(PY), "-c", code], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30)
    if p.returncode != 0 or not p.stdout.strip():
        return {"ok": False, "rc": p.returncode, "err": p.stderr[-200:]}
    rc, cnt, v56 = json.loads(p.stdout.splitlines()[-1])
    return {"ok": rc == 0 and cnt == 16 and v56, "cnt": cnt, "v56": v56}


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


def extract_err(log_path):
    lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    hits = [f"{i+1}:{l[:180]}" for i, l in enumerate(lines)
            if re.search(r"error:|fatal error:|AssertionError|RuntimeError|ValueError|Compile failed", l, re.I)]
    if hits:
        return " | ".join(hits[:6])[:700]
    return "\n".join(lines[-8:])[-700:]


def run_step(name, cmd, env, timeout=600):
    log = LOGS / f"{name}.log"
    t0 = time.monotonic()
    with log.open("w", encoding="utf-8") as fh:
        p = subprocess.run([str(x) for x in cmd], env=env, cwd=str(ROOT), stdout=fh, stderr=subprocess.STDOUT, timeout=timeout)
    dt = round(time.monotonic() - t0, 1)
    return {"rc": p.returncode, "s": dt, "err": extract_err(log) if p.returncode != 0 else "", "log": str(log)}


def main():
    LOGS.mkdir(parents=True, exist_ok=True)
    JIT_CACHE.mkdir(parents=True, exist_ok=True)
    env = build_env()
    report = {"status": "STARTING", "root": str(ROOT)}

    pre = check_cards_idle()
    v56 = check_vec56(env)
    report["pre"] = {"idle16": pre["idle16"], "ok": pre["ok_cards"], "busy": len(pre["busy"]), "v56": v56["ok"]}
    if not (pre["idle16"] and v56["ok"]):
        report["status"] = "PREFLIGHT_BLOCKED"
        report["pre_detail"] = {"smi": pre, "vec": v56}
        (ROOT / "verify-combine-result.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        sys.stdout.write(json.dumps(report, ensure_ascii=True, separators=(",", ":")) + "\n")
        return

    # Step 1: Official ST D0 baseline check (DEEPEP_UBX_EP16_COMBINE_META=0, dispatch-only).
    env_d0 = dict(env, DEEPEP_UBX_EP16_COMBINE_META="0")
    d0_dir = ROOT / f"runs-d0-{int(time.time())}"
    d0_cmd = [
        PY, SRC / "tests/elastic/test_ep_low_latency.py",
        "--backend", "rdma",
        "--num-processes", "16", "--num-nodes", "1",
        "--num-tokens", "32", "--hidden", "3584", "--num-topk", "8", "--num-experts", "384",
        "--dtype", "fp8", "--fp8-scale-dtype", "int32",
        "--do-cpu-sync", "0", "--dispatch-only", "--skip-perf-test",
        "--correctness-repeats", "2",
        "--master-addr", "127.0.0.1", "--master-port", "29531",
        "--shmem-ip-port", "tcp://127.0.0.1:29532",
        "--output-dir", d0_dir, "--run-name", "d0-bs32",
    ]
    d0_res = run_step("d0_st", d0_cmd, env_d0, timeout=420)
    report["d0_st"] = {"pass": d0_res["rc"] == 0, "rc": d0_res["rc"], "s": d0_res["s"]}
    if d0_res["rc"] != 0:
        report["d0_err"] = d0_res["err"][:500]

    # Step 1b: Official ST D1 full Dispatch + Combine check (DEEPEP_UBX_EP16_COMBINE_META=1, V1 default, repeat-combine=2).
    env_d1_st = dict(env, DEEPEP_UBX_EP16_COMBINE_META="1", DEEPEP_UBX_EP16_COMBINE_MODE="v1")
    d1_dir = ROOT / f"runs-d1-{int(time.time())}"
    d1_cmd = [
        PY, SRC / "tests/elastic/test_ep_low_latency.py",
        "--backend", "rdma",
        "--num-processes", "16", "--num-nodes", "1",
        "--num-tokens", "32", "--hidden", "3584", "--num-topk", "8", "--num-experts", "384",
        "--dtype", "fp8", "--fp8-scale-dtype", "int32",
        "--do-cpu-sync", "0", "--skip-perf-test",
        "--correctness-repeats", "2", "--repeat-combine", "2",
        "--master-addr", "127.0.0.1", "--master-port", "29533",
        "--shmem-ip-port", "tcp://127.0.0.1:29534",
        "--output-dir", d1_dir, "--run-name", "d1-bs32",
    ]
    d1_res = run_step("d1_st", d1_cmd, env_d1_st, timeout=420)
    report["d1_st"] = {"pass": d1_res["rc"] == 0, "rc": d1_res["rc"], "s": d1_res["s"]}
    if d1_res["rc"] != 0:
        report["d1_err"] = d1_res["err"][:500]

    # Step 2: Dedicated 16-rank NPU M1 metadata + M2/M3 V0/V1/V2 + edge cases + NPUGraph verify.
    out_json = ROOT / "verify-worker-result.json"
    if out_json.exists():
        out_json.unlink()
    env_d1 = dict(env, DEEPEP_UBX_EP16_COMBINE_META="1")
    w_cmd = [
        PY, ROOT / "verify-scripts/npu_verify_combine_worker.py",
        "--out", out_json,
        "--master-addr", "127.0.0.1",
        "--master-port", "29541",
        "--shmem-endpoint", "tcp://127.0.0.1:29542",
    ]
    w_res = run_step("combine_worker", w_cmd, env_d1, timeout=900)
    worker_data = None
    if out_json.is_file():
        worker_data = json.loads(out_json.read_text(encoding="utf-8"))
    report["worker"] = {"pass": w_res["rc"] == 0 and bool(worker_data and worker_data.get("all_pass")), "rc": w_res["rc"], "s": w_res["s"]}
    if worker_data:
        report["summary"] = worker_data.get("compact")
    else:
        report["worker_err"] = w_res["err"][:600]

    time.sleep(2)
    post = check_cards_idle()
    report["post"] = {"idle16": post["idle16"], "ok": post["ok_cards"], "busy": len(post["busy"])}
    report["status"] = "PASS" if (report["d0_st"]["pass"] and report["d1_st"]["pass"] and report["worker"]["pass"] and report["post"]["idle16"]) else "FAIL"

    full = dict(report)
    if worker_data:
        full["worker_full"] = worker_data
    (ROOT / "verify-combine-result.json").write_text(json.dumps(full, indent=2) + "\n", encoding="utf-8")

    # Compact ASCII summary strictly < 3.2 KB.
    line = json.dumps(report, ensure_ascii=True, separators=(",", ":"))
    if len(line.encode("utf-8")) > 3200:
        report.pop("d0_err", None)
        if "worker_err" in report:
            report["worker_err"] = report["worker_err"][-400:]
        line = json.dumps(report, ensure_ascii=True, separators=(",", ":"))
    sys.stdout.write(line + "\n")


if __name__ == "__main__":
    main()

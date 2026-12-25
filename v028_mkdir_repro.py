#!/usr/bin/env python3
"""Zero-NPU 4-host x 8-proc SFS Turbo mkdir contention micro-repro for v0.2.8."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

WORKER_PY = r'''
import concurrent.futures, json, os, socket, sys, time
from pathlib import Path
cfg = json.loads(sys.argv[1])
root = Path(cfg["root"])
hi = cfg["hi"]
mode = cfg["mode"]
seg = cfg["seg"]
target_t = cfg["go_epoch"]
target = root / f"seg_{seg:08d}"

def do_one(lr):
    r = hi * 8 + lr
    folder = target / f"rank{r}"
    # Busy-wait near barrier epoch (hosts share NTP wall clock within ~1ms)
    while time.time() < target_t:
        rem = target_t - time.time()
        if rem > 0.002:
            time.sleep(rem * 0.5)
    t0 = time.monotonic_ns()
    if mode in ("m1_race_parents", "m2_precreate_target"):
        folder.mkdir(parents=(mode == "m1_race_parents"), exist_ok=True)
        t1 = time.monotonic_ns()
        return {"r": r, "ms": round((t1 - t0) / 1e6, 3)}
    elif mode == "m3_precreate_all":
        p = folder / "t.bin"
        p.write_bytes(b"x" * 1024)
        t1 = time.monotonic_ns()
        return {"r": r, "ms": round((t1 - t0) / 1e6, 3)}
    else:
        # m4: race_parents WITH pre-check `if not target.exists()`? No, test m4=m1_no_parents_after_retry or stat+mkdir
        os.makedirs(folder, exist_ok=True)
        t1 = time.monotonic_ns()
        return {"r": r, "ms": round((t1 - t0) / 1e6, 3)}

with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
    res = list(ex.map(do_one, range(8)))
print("BMW")
print(json.dumps({"hi": hi, "res": res}))
print("EMW")
'''

REMOTE = r'''#!/usr/bin/env python3
import concurrent.futures, json, os, shlex, shutil, statistics, subprocess, sys, time
from pathlib import Path

WORKER_PY = __WORKER_PY_JSON__

def _ssh(ip, cmd):
    return [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
        f"root@{ip}", cmd,
    ]

def run_wave(worker_ips, root: Path, mode: str, seg: int):
    target = root / f"seg_{seg:08d}"
    if mode == "m2_precreate_target":
        target.mkdir(parents=True, exist_ok=True)
    elif mode == "m3_precreate_all":
        for r in range(32):
            (target / f"rank{r}").mkdir(parents=True, exist_ok=True)
    go_epoch = time.time() + 1.2
    def one(it):
        hi, ip = it
        payload = json.dumps({"root": str(root), "hi": hi, "mode": mode, "seg": seg, "go_epoch": go_epoch})
        av = ["python3", "-B", "-", payload] if hi == 0 else _ssh(ip, f"python3 -B - {shlex.quote(payload)}")
        p = subprocess.run(av, input=WORKER_PY, capture_output=True, text=True, timeout=30)
        so = (p.stdout or "").replace("\r", "")
        if "BMW\n" in so and "EMW" in so:
            return json.loads(so.split("BMW\n", 1)[1].split("EMW", 1)[0].strip())
        return {"hi": hi, "err": p.returncode, "stderr": (p.stderr or "")[:120]}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        outs = list(ex.map(one, list(enumerate(worker_ips))))
    all_ms = []
    by_host = {}
    for o in outs:
        hi = o["hi"]
        if "res" in o:
            vals = [x["ms"] for x in o["res"]]
            all_ms.extend(vals)
            by_host[str(hi)] = [round(min(vals), 1), round(statistics.median(vals), 1), round(max(vals), 1)]
        else:
            by_host[str(hi)] = o
    return {
        "seg": seg,
        "all_min_med_max": [round(min(all_ms), 1), round(statistics.median(all_ms), 1), round(max(all_ms), 1)] if all_ms else None,
        "by_host": by_host,
    }

def main():
    rcfg = json.loads(sys.argv[1])
    base = Path(rcfg["run_root"]) / "mkdir_micro"
    if base.exists():
        shutil.rmtree(base)
    base.mkdir(parents=True, exist_ok=True)
    idxs = rcfg["worker_indices"]
    vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
    worker_ips = []
    for i in idxs:
        o = subprocess.run(["ip", "-4", "-o", "addr", "show", "eth0"], capture_output=True, text=True).stdout if i == 0 else subprocess.run(_ssh(vc[i], "ip -4 -o addr show eth0"), capture_output=True, text=True, timeout=15).stdout
        worker_ips.append(o.split()[3].split("/")[0])

    # Check wall clock skew across hosts briefly
    def get_t(it):
        hi, ip = it
        code_t = "import time; print(time.time())"
        av = ["python3", "-B", "-c", code_t] if hi == 0 else _ssh(ip, "python3 -B -c \"import time; print(time.time())\"")
        p = subprocess.run(av, capture_output=True, text=True, timeout=10)
        lines = [ln.strip() for ln in (p.stdout or "").splitlines() if ln.strip()]
        try:
            return str(hi), float(lines[-1])
        except Exception:
            return str(hi), None
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        clks = {k: v for k, v in ex.map(get_t, list(enumerate(worker_ips))) if v is not None}
    skew_ms = round((max(clks.values()) - min(clks.values())) * 1000.0, 2) if len(clks) >= 2 else None

    results = {}
    for mode in ("m1_race_parents", "m2_precreate_target", "m3_precreate_all"):
        mroot = base / mode
        mroot.mkdir(parents=True, exist_ok=True)
        waves = []
        for seg in range(4):
            waves.append(run_wave(worker_ips, mroot, mode, seg))
            time.sleep(1.0)
        results[mode] = waves

    # Also test m1 with 150ms sleep stagger between hosts (simulating exit seg 3!)
    mroot_s = base / "m1_race_staggered"
    mroot_s.mkdir(parents=True, exist_ok=True)
    # Use a 2-seg wave where seg 0 is warm-up, seg 1 has no precreate; just compare m1 vs m2 vs m3
    # Cleanup micro temp dir
    shutil.rmtree(base, ignore_errors=True)
    print("BMR")
    print(json.dumps({"skew_ms": skew_ms, "results": results, "cleaned": not base.exists()}))
    print("EMR")

if __name__ == "__main__":
    main()
'''


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        opts = [
            "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "LogLevel=ERROR",
        ]
        py_bin = args["python_bin"]
        remote_src = REMOTE.replace("__WORKER_PY_JSON__", json.dumps(WORKER_PY))
        r = subprocess.run(
            [ssh_bin, *opts, f"root@{args['entry_host']}", f"{py_bin} -B - {shlex.quote(json.dumps(args['remote_cfg']))}"],
            input=remote_src.encode("utf-8"), capture_output=True, timeout=180, creationflags=NO_WIN,
        )
        so = r.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BMR\n" in so and "EMR" in so:
            sys.stdout.write(so.split("BMR\n", 1)[1].split("EMR", 1)[0].strip() + "\n")
        else:
            sys.stdout.write(json.dumps({"rc": r.returncode, "err": CTRL_RE.sub("?", r.stderr.decode("utf-8", "replace")[-400:])}) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"err": str(exc)[:200]}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

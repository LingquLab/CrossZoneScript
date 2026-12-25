#!/usr/bin/env python3
"""Zero-NPU 4-host x 8-proc TCP-barrier SFS Turbo mkdir contention repro & fix verification."""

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
import json, multiprocessing as mp, os, socket, sys, time
from pathlib import Path

def barrier_tcp(master_ip, port):
    s = socket.create_connection((master_ip, port), timeout=20)
    s.sendall(b"R")
    d = s.recv(1)
    s.close()
    if d != b"G":
        raise RuntimeError("barrier_fail")

def proc_fn(lr, hi, master_ip, port, root_str, mode, seg, out_q):
    r = hi * 8 + lr
    folder = Path(root_str) / f"seg_{seg:08d}" / f"rank{r}"
    barrier_tcp(master_ip, port)
    t0 = time.monotonic_ns()
    if mode == "m1_race_parents":
        folder.mkdir(parents=True, exist_ok=True)
    elif mode == "m2_precreate_target":
        folder.mkdir(exist_ok=True)
    elif mode == "m3_precreate_all":
        (folder / "t.bin").write_bytes(b"x" * 1024)
    elif mode == "m4_race_parents_after_ls":
        # Check if parent lookup changes behavior
        folder.mkdir(parents=True, exist_ok=True)
    t1 = time.monotonic_ns()
    out_q.put((r, round((t1 - t0) / 1e6, 3)))

def main():
    cfg = json.loads(sys.argv[1])
    hi = cfg["hi"]
    master_ip = cfg["master_ip"]
    port = cfg["port"]
    root_str = cfg["root"]
    mode = cfg["mode"]
    seg = cfg["seg"]
    q = mp.Queue()
    ps = [mp.Process(target=proc_fn, args=(lr, hi, master_ip, port, root_str, mode, seg, q)) for lr in range(8)]
    for p in ps:
        p.start()
    res = [q.get(timeout=40) for _ in range(8)]
    for p in ps:
        p.join(timeout=10)
    print("BMW")
    print(json.dumps({"hi": hi, "res": sorted(res)}))
    print("EMW")

if __name__ == "__main__":
    main()
'''

REMOTE = r'''#!/usr/bin/env python3
import concurrent.futures, json, os, shlex, shutil, socket, statistics, subprocess, sys, threading, time
from pathlib import Path

WORKER_PY = __WORKER_PY_JSON__

def _ssh(ip, cmd):
    return [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
        f"root@{ip}", cmd,
    ]

def _pick_free_port(start_port):
    for p in range(start_port, start_port + 80):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("0.0.0.0", p))
                return p
            except OSError:
                continue
    raise RuntimeError("no free port")

def run_wave(worker_ips, root: Path, mode: str, seg: int, port: int):
    target = root / f"seg_{seg:08d}"
    if mode == "m2_precreate_target":
        target.mkdir(parents=True, exist_ok=True)
    elif mode == "m3_precreate_all":
        for r in range(32):
            (target / f"rank{r}").mkdir(parents=True, exist_ok=True)
    elif mode == "m4_precreate_target_and_check":
        target.mkdir(parents=True, exist_ok=True)

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", port))
    srv.listen(64)
    srv.settimeout(30)
    conns = []
    b_err = []

    def serve_barrier():
        try:
            while len(conns) < 32:
                c, _ = srv.accept()
                c.settimeout(20)
                c.recv(1)
                conns.append(c)
            # Release all 32 procs simultaneously!
            for c in conns:
                c.sendall(b"G")
                c.close()
        except Exception as exc:
            b_err.append(str(exc)[:120])
        finally:
            srv.close()

    bt = threading.Thread(target=serve_barrier, daemon=True)
    bt.start()

    def one(it):
        hi, ip = it
        payload = json.dumps({"root": str(root), "hi": hi, "mode": mode, "seg": seg, "master_ip": worker_ips[0], "port": port})
        av = ["python3", "-B", "-", payload] if hi == 0 else _ssh(ip, f"python3 -B - {shlex.quote(payload)}")
        p = subprocess.run(av, input=WORKER_PY, capture_output=True, text=True, timeout=60)
        so = (p.stdout or "").replace("\r", "")
        if "BMW\n" in so and "EMW" in so:
            return json.loads(so.split("BMW\n", 1)[1].split("EMW", 1)[0].strip())
        return {"hi": hi, "err": p.returncode, "stderr": (p.stderr or "")[-160:]}

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        outs = list(ex.map(one, list(enumerate(worker_ips))))
    bt.join(timeout=10)
    all_ms = []
    by_host = {}
    for o in outs:
        hi = o["hi"]
        if "res" in o:
            vals = [x[1] for x in o["res"]]
            all_ms.extend(vals)
            by_host[str(hi)] = [round(min(vals), 1), round(statistics.median(vals), 1), round(max(vals), 1)]
        else:
            by_host[str(hi)] = o
    return {
        "seg": seg,
        "b_err": b_err,
        "all_min_med_max": [round(min(all_ms), 1), round(statistics.median(all_ms), 1), round(max(all_ms), 1)] if all_ms else None,
        "by_host": by_host,
    }

def main():
    rcfg = json.loads(sys.argv[1])
    base = Path(rcfg["run_root"]) / "mkdir_micro_tcp"
    if base.exists():
        shutil.rmtree(base)
    base.mkdir(parents=True, exist_ok=True)
    idxs = rcfg["worker_indices"]
    vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
    worker_ips = []
    for i in idxs:
        o = subprocess.run(["ip", "-4", "-o", "addr", "show", "eth0"], capture_output=True, text=True).stdout if i == 0 else subprocess.run(_ssh(vc[i], "ip -4 -o addr show eth0"), capture_output=True, text=True, timeout=15).stdout
        worker_ips.append(o.split()[3].split("/")[0])

    # Inspect sfsturbo mount options (redact server IP/path prefixes)
    mnt = subprocess.run(["mount"], capture_output=True, text=True, timeout=10).stdout
    sfs_opts = []
    for ln in mnt.splitlines():
        if "sfsturbo" in ln:
            parts = ln.split("(")
            if len(parts) > 1:
                sfs_opts.append(parts[1].rstrip(")"))

    # Mirror Segments.__init__ (root created once, then seg 0, 1, 2, 3 separated by ~1.5s)
    results = {}
    base_port = 30520
    for mi, mode in enumerate(("m1_race_parents", "m2_precreate_target", "m3_precreate_all")):
        mroot = base / mode
        mroot.mkdir(parents=True, exist_ok=True)
        waves = []
        for seg in range(4):
            port = _pick_free_port(base_port + mi * 20 + seg * 3)
            waves.append(run_wave(worker_ips, mroot, mode, seg, port))
            time.sleep(1.5)
        results[mode] = waves

    shutil.rmtree(base, ignore_errors=True)
    print("BMR")
    print(json.dumps({"sfs_mount_opts": sfs_opts, "results": results, "cleaned": not base.exists()}))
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
            input=remote_src.encode("utf-8"), capture_output=True, timeout=240, creationflags=NO_WIN,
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

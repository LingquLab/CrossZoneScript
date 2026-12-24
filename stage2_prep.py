#!/usr/bin/env python3
"""Generic silent-SSH prep & physical-superpod forensics for cross-SP PanGu validation."""

from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

FORENSICS_PY = """import json, os, subprocess
from pathlib import Path

def run(cmd, t=10):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=t)
        return r.returncode, (r.stdout or "").strip()
    except Exception as ex:
        return -1, str(ex)

_, smi = run(["npu-smi", "info"])
idle = sum(1 for l in smi.splitlines() if "No running processes found in NPU" in l)
_, ips = run(["ip", "-4", "-o", "addr", "show", "up"])
eth0_ip = ""
for ln in ips.splitlines():
    parts = ln.split()
    if len(parts) >= 4 and parts[1] == "eth0":
        eth0_ip = parts[3].split("/")[0]

hccn_ips = {}
for d in range(8):
    rc, out = run(["hccn_tool", "-i", str(d), "-ip", "-g"], t=6)
    hccn_ips[str(d)] = out.splitlines()[0][:80] if (rc == 0 and out) else f"rc={rc}"
_, lldp0 = run(["hccn_tool", "-i", "0", "-lldp", "-g"], t=8)
_, spinfo = run(["hccn_tool", "-g", "-super_pod_info"], t=6)
_, net_h0 = run(["hccn_tool", "-i", "0", "-net_health", "-g"], t=6)
_, npu_board = run(["npu-smi", "info", "-t", "board", "-i", "0"], t=8)
_, npu_map = run(["npu-smi", "info", "-m"], t=8)
# RDMA devices and sysfs guids
ib_dir = Path("/sys/class/infiniband")
rdma = {}
if ib_dir.is_dir():
    for dev in sorted(p.name for p in ib_dir.iterdir()):
        ng = ""
        sg = ""
        st = ""
        try:
            ng = (ib_dir / dev / "node_guid").read_text().strip()
        except OSError:
            pass
        try:
            sg = (ib_dir / dev / "sys_image_guid").read_text().strip()
        except OSError:
            pass
        try:
            st = (ib_dir / dev / "ports/1/state").read_text().strip()
        except OSError:
            pass
        rdma[dev] = {"state": st, "node_guid": ng, "sys_image_guid": sg}
# Locate libhrn5
lib_hits = []
for base in ("/usr/host-lib64", "/host-lib64", "/usr/lib64"):
    bp = Path(base)
    if bp.is_dir():
        for f in sorted(bp.glob("libhrn5*")):
            lib_hits.append(str(f))
sp_env = {k: os.environ.get(k) for k in ("HCCL_LOGIC_SUPERPOD_ID", "SUPER_POD_ID", "PAAS_POD_ID", "SERVER_ID", "ASCEND_RT_VISIBLE_DEVICES")}
print("BF")
print(json.dumps({
    "host": os.uname().nodename,
    "idle": idle,
    "eth0_ip": eth0_ip,
    "hccn_ips": hccn_ips,
    "lldp0": [l.strip()[:120] for l in lldp0.splitlines() if l.strip()][:16],
    "super_pod_info": spinfo[:300],
    "net_health0": net_h0[:120],
    "npu_board0": [l.strip()[:90] for l in npu_board.splitlines() if any(k in l for k in ("Chip Name", "Chip Version", "Board ID", "Serial", "Chassis", "Slot", "Server"))][:10],
    "npu_map_head": [l.strip()[:90] for l in npu_map.splitlines() if l.strip()][:10],
    "rdma": rdma,
    "libhrn5": lib_hits[:8],
    "etc_ibv_d": Path("/etc/libibverbs.d").exists(),
    "sp_env": sp_env,
}))
print("EF")
"""

CLUSTER_PICK_AND_FORENSICS = """import base64, concurrent.futures, hashlib, json, subprocess, sys
from pathlib import Path
cfg = json.loads(base64.b64decode(CFG_B64).decode("utf-8"))
fpy = base64.b64decode(FPY_B64).decode("utf-8")
wport = int(cfg["wport"])
pool = cfg["pool"]
def _chk(item):
    wi, ip = int(item[0]), item[1]
    av = ["python3", "-B", "-"] if wi == 0 else [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", str(wport),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "LogLevel=ERROR",
        f"root@{ip}", "python3 -B -",
    ]
    pr = 'import json,subprocess; s=subprocess.run(["npu-smi","info"],capture_output=True,text=True,timeout=10).stdout; print("BP"); print(sum(1 for l in s.splitlines() if "No running processes found in NPU" in l)); print("EP")'
    try:
        r = subprocess.run(av, input=pr, capture_output=True, text=True, timeout=18)
        so = (r.stdout or "").replace("\\r", "")
        if "BP\\n" in so and "EP" in so:
            return wi, ip, int(so.split("BP\\n", 1)[1].split("EP", 1)[0].strip())
    except Exception:
        pass
    return wi, ip, -1
with concurrent.futures.ThreadPoolExecutor(max_workers=len(pool)) as ex:
    rows = list(ex.map(_chk, pool))
free = [r for r in rows if r[2] == 8]
if not free:
    print("BEGIN_W"); print(json.dumps({"aborted": "no_idle_worker", "seen": rows})); print("END_W"); sys.exit(0)
wi, wip, _ = free[0]
av = ["python3", "-B", "-"] if wi == 0 else [
    "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", str(wport),
    "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
    "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
    f"root@{wip}", "python3 -B -",
]
rf = subprocess.run(av, input=fpy, capture_output=True, text=True, timeout=45)
so = (rf.stdout or "").replace("\\r", "")
info = json.loads(so.split("BF\\n", 1)[1].split("EF", 1)[0].strip()) if "BF\\n" in so and "EF" in so else {"rc": rf.returncode, "err": (rf.stderr or "")[-200:]}
# SHA256 of mr data files on NFS
dd = Path(cfg["src_data_dir"])
shas = {}
for name in ("data_rank_0_step_0.bin", "data_rank_0_step_0.idx"):
    fp = dd / name
    if fp.is_file():
        h = hashlib.sha256()
        with fp.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        shas[name] = {"size": fp.stat().st_size, "sha256": h.hexdigest()}
# Also check exact version of tilexr-straggler on chosen worker
vchk = subprocess.run(av, input="import importlib.metadata as m; print('BV'); print(m.version('tilexr-straggler')); print('EV')", capture_output=True, text=True, timeout=20)
vso = (vchk.stdout or "").replace("\\r", "")
wver = vso.split("BV\\n", 1)[1].split("EV", 1)[0].strip() if "BV\\n" in vso and "EV" in vso else ""
print("BEGIN_W")
print(json.dumps({"chosen_idx": wi, "chosen_ip": wip, "wheel_ver": wver, "forensics": info, "data_shas": shas}, ensure_ascii=True, separators=(",", ":")))
print("END_W")
"""

PEER_PREP = """import base64, hashlib, json, subprocess, tarfile
from pathlib import Path
cfg = json.loads(base64.b64decode(PCFG_B64).decode("utf-8"))
ws = Path(cfg["peer_ws"])
psrc = ws / "pangu-source"
ddir = ws / "mock_mr_data_dir"
ws.mkdir(parents=True, exist_ok=True)
ddir.mkdir(parents=True, exist_ok=True)
extracted = False
if not (psrc / "PanGu/entrypoints/pretrain_omni.py").is_file():
    psrc.mkdir(parents=True, exist_ok=True)
    with tarfile.open(cfg["peer_pangu_tgz"], "r:gz") as tf:
        tf.extractall(psrc)
    extracted = True
whl = cfg["peer_wheel"]
lines = [
    "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true",
    "PY=$(which python3)",
    "V=$($PY -c 'import importlib.metadata as m; print(m.version(\\"tilexr-straggler\\"))' 2>/dev/null || true)",
    f"if [ \\"$V\\" != \\"0.2.6\\" ]; then $PY -m pip install --no-deps --force-reinstall {whl!r} >/dev/null 2>&1; fi",
    "$PY -c 'import importlib.metadata as m; print(\\"PV=\\"+m.version(\\"tilexr-straggler\\"))'",
    "echo \\"PLIB=$(tilexr-straggler probe-lib)\\"",
    "echo \\"PYBIN=$PY\\"",
]
ri = subprocess.run(["bash", "-lc", "\\n".join(lines)], capture_output=True, text=True, timeout=90)
pver, plib, pybin = "", "", ""
for ln in (ri.stdout or "").splitlines():
    if ln.startswith("PV="): pver = ln[3:].strip()
    elif ln.startswith("PLIB="): plib = ln[5:].strip()
    elif ln.startswith("PYBIN="): pybin = ln[6:].strip()
have_data = {}
for name in ("data_rank_0_step_0.bin", "data_rank_0_step_0.idx"):
    fp = ddir / name
    if fp.is_file():
        h = hashlib.sha256()
        with fp.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        have_data[name] = {"size": fp.stat().st_size, "sha256": h.hexdigest()}
print("BP2")
print(json.dumps({"ws": str(ws), "extracted": extracted, "wheel_rc": ri.returncode, "wheel_ver": pver, "plib": plib, "pybin": pybin, "have_data": have_data, "err": (ri.stderr or "")[-200:]}))
print("EP2")
"""


def _clean(text: object, limit: int = 800) -> str:
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    s = CTRL_RE.sub("?", s)
    return s if len(s) <= limit else s[:limit] + "...[trunc]"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        if not Path(ssh_bin).is_file():
            ssh_bin = shutil.which("ssh") or ssh_bin
        opts = [
            "-F", "none", "-T", "-i", args["key_path"],
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "LogLevel=ERROR",
        ]
        fpy_b64 = base64.b64encode(FORENSICS_PY.encode("utf-8")).decode("ascii")
        cfg_b64 = base64.b64encode(json.dumps({
            "pool": args["pool"],
            "wport": int(args.get("wport", 2222)),
            "src_data_dir": args["src_data_dir"],
        }).encode("utf-8")).decode("ascii")
        pcfg_b64 = base64.b64encode(json.dumps({
            "peer_ws": args["peer_ws"],
            "peer_pangu_tgz": args["peer_pangu_tgz"],
            "peer_wheel": args["peer_wheel"],
        }).encode("utf-8")).decode("ascii")
        # 1. Cluster pick + forensics
        rw = subprocess.run(
            [ssh_bin] + opts + ["-p", str(int(args["entry_port"])), f"root@{args['entry_host']}", "python3 -B -"],
            input=(f"CFG_B64={cfg_b64!r}\nFPY_B64={fpy_b64!r}\n" + CLUSTER_PICK_AND_FORENSICS).encode("utf-8"),
            capture_output=True, timeout=90, creationflags=NO_WIN,
        )
        wso = rw.stdout.decode("utf-8", "replace").replace("\r", "")
        res = {}
        if "BEGIN_W" in wso and "END_W" in wso:
            res["cluster"] = json.loads(wso.split("BEGIN_W", 1)[1].split("END_W", 1)[0].strip())
        else:
            res["cluster_err"] = {"rc": rw.returncode, "err": _clean(rw.stderr.decode("utf-8", "replace"), 300)}
        # 2. Peer forensics
        rp = subprocess.run(
            [ssh_bin] + opts + ["-p", str(int(args["peer_port"])), f"{args['peer_user']}@{args['entry_host']}", "python3 -B -"],
            input=FORENSICS_PY.encode("utf-8"),
            capture_output=True, timeout=60, creationflags=NO_WIN,
        )
        pso = rp.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BF\n" in pso and "EF" in pso:
            res["peer_forensics"] = json.loads(pso.split("BF\n", 1)[1].split("EF", 1)[0].strip())
        else:
            res["peer_forensics_err"] = {"rc": rp.returncode, "err": _clean(rp.stderr.decode("utf-8", "replace"), 300)}
        # 3. Peer stage pangu + wheel 0.2.6 only if peer is 8/8 idle
        if res.get("peer_forensics", {}).get("idle") == 8:
            rp2 = subprocess.run(
                [ssh_bin] + opts + ["-p", str(int(args["peer_port"])), f"{args['peer_user']}@{args['entry_host']}", "python3 -B -"],
                input=(f"PCFG_B64={pcfg_b64!r}\n" + PEER_PREP).encode("utf-8"),
                capture_output=True, timeout=120, creationflags=NO_WIN,
            )
            p2so = rp2.stdout.decode("utf-8", "replace").replace("\r", "")
            if "BP2\n" in p2so and "EP2" in p2so:
                res["peer_prep"] = json.loads(p2so.split("BP2\n", 1)[1].split("EP2", 1)[0].strip())
            else:
                res["peer_prep_err"] = {"rc": rp2.returncode, "err": _clean(rp2.stderr.decode("utf-8", "replace"), 300)}
        else:
            res["peer_prep"] = {"skipped": "peer_not_idle"}
        sys.stdout.write(json.dumps(res, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 0
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

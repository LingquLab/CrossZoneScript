#!/usr/bin/env python3
"""Stage v0.2.8 wheel to SFS Turbo, install on 4 idle workers, check PanGu assets & v0.2.8 APIs."""

from __future__ import annotations

import argparse
import base64
import hashlib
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

REMOTE_PREP = r'''import concurrent.futures, hashlib, importlib.metadata as md, json, os, re, subprocess, sys
from pathlib import Path

cfg = json.loads(sys.argv[1])
py = cfg["python_bin"]
whl = Path(cfg["whl_path"])
ws = Path(cfg["ws_root"])
expected_sha = cfg["expected_sha"]
idxs = cfg["worker_indices"]

# 1. Verify wheel sha256
raw_sha = hashlib.sha256(whl.read_bytes()).hexdigest()
assert raw_sha == expected_sha, (raw_sha, expected_sha)

# 2. Check SFS assets + prior v0.2.7 baseline runs
ref_cfg_p = ws / "runs/pangu32p-big24l-r2/cfg.json"
ref_cfg = json.loads(ref_cfg_p.read_text(encoding="utf-8")) if ref_cfg_p.is_file() else {}
v027_ref = {}
for rn in ("p2a-027-xsp32p-d1d2-r1", "p2a-027-d1d2-r1"):
    rp = ws / "runs" / rn
    if rp.is_dir():
        v027_ref[rn] = sorted(p.name for p in rp.iterdir())[:8]
# Check exact D1 v0.2.7 bin bytes if present
d1_bytes = {}
for rel in ("p2a-027-xsp32p-d1d2-r1/D1/capture", "p2a-027-d1d2-r1/D1/capture"):
    cp = ws / "runs" / rel
    if cp.is_dir():
        bins = list(cp.glob("rank*/hccl_probe.*.bin"))
        d1_bytes[rel] = {"n_bins": len(bins), "total_bytes": sum(p.stat().st_size for p in bins)}

# 3. Check workers idle & install 0.2.8 wheel in parallel on selected workers
vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
inst_code = (
    "import importlib.metadata as md, json, subprocess, sys\n"
    "smi=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10).stdout\n"
    "idle=sum(1 for l in smi.splitlines() if 'No running processes found in NPU' in l)\n"
    "if idle != 8: print('BI'+json.dumps({'ok':False,'idle':idle})); sys.exit(0)\n"
    f"r=subprocess.run([{py!r},'-m','pip','install','--no-deps','--force-reinstall',{str(whl)!r}],capture_output=True,text=True,timeout=90)\n"
    "ver=md.version('tilexr-straggler') if r.returncode==0 else None\n"
    f"cli=subprocess.run(['bash','-lc',f'PATH={os.path.dirname(py)}:$PATH tilexr-straggler probe-lib'],capture_output=True,text=True,timeout=15)\n"
    "print('BI'+json.dumps({'ok':r.returncode==0,'idle':idle,'ver':ver,'probe_lib':cli.stdout.strip().splitlines()[-1] if cli.stdout.strip() else '','err':r.stderr[-160:] if r.returncode else ''}))\n"
)
def do_w(i):
    h = vc[i]
    cmd = [py, "-B", "-"] if i == 0 else [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
        f"root@{h}", f"{py} -B -",
    ]
    r = subprocess.run(cmd, input=inst_code, capture_output=True, text=True, timeout=120)
    so = (r.stdout or "").replace("\r", "")
    if "BI{" in so:
        return str(i), {"host": h.split(".")[0], **json.loads(so.split("BI", 1)[1].splitlines()[0].strip())}
    return str(i), {"ok": False, "rc": r.returncode, "err": (r.stderr or "")[-140:]}

with concurrent.futures.ThreadPoolExecutor(max_workers=len(idxs)) as ex:
    w_inst = dict(ex.map(do_w, idxs))

# 4. Check stack & exact v0.2.8 env/schema snippets on worker-0
stack_r = subprocess.run(
    [py, "-B", "-c",
     "import json, numpy, torch, torch_npu, transformers, tilexr_straggler; "
     "print('ST'+json.dumps({'torch':torch.__version__,'torch_npu':torch_npu.__version__,'numpy':numpy.__version__,'transformers':transformers.__version__,'ver_file':tilexr_straggler.__file__}))"],
    capture_output=True, text=True, timeout=30,
)
stack = json.loads(next(l[2:] for l in (stack_r.stdout or "").splitlines() if l.startswith("ST{"))) if "ST{" in (stack_r.stdout or "") else {"err": stack_r.stderr[-200:]}
# Check CLI & segments.py key constants
pkg_dir = Path(stack["ver_file"]).parent if "ver_file" in stack else None
seg_txt = (pkg_dir / "segments.py").read_text(encoding="utf-8", errors="replace") if pkg_dir and (pkg_dir / "segments.py").is_file() else ""
env_keys = sorted(set(re.findall(r"TILEXR_[A-Z0-9_]+", seg_txt)))
dc_txt = (pkg_dir / "dynamic_control.py").read_text(encoding="utf-8", errors="replace") if pkg_dir and (pkg_dir / "dynamic_control.py").is_file() else ""
dc_keys = sorted(set(re.findall(r"TILEXR_[A-Z0-9_]+", dc_txt)))

# Find mr mock dataset files
mr_bin = list((ws / "mock_data_dir").glob("*.bin")) if (ws / "mock_data_dir").is_dir() else []
out = {
    "whl_sha_ok": True,
    "w_inst": w_inst,
    "stack": stack,
    "ref_cfg_keys": sorted(ref_cfg.keys()),
    "pangu_args_len": len(ref_cfg.get("pangu_args", [])),
    "pangu_args": ref_cfg.get("pangu_args", []),
    "mr_files": [p.name for p in sorted(mr_bin)[:6]],
    "pangu_src_exists": (ws / "pangu-source/PanGu").is_dir(),
    "v027_ref": v027_ref,
    "d1_bytes": d1_bytes,
    "seg_env_keys": env_keys,
    "dc_env_keys": dc_keys,
    "seg_snip": seg_txt[:1500],
    "dc_snip_set": dc_txt[dc_txt.find("set_sampling"):dc_txt.find("set_sampling")+900] if "set_sampling" in dc_txt else "",
}
print("BP3")
print(json.dumps(out))
print("EP3")
'''


def _clean(t: object, lim: int = 300) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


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
        c_ssh = [ssh_bin, *opts, f"root@{args['entry_host']}"]
        green_whl = Path(args["green_whl"])
        ws = args["ws_root"]
        remote_whl = f"{ws}/dist/{green_whl.name}"
        subprocess.run(c_ssh + [f"mkdir -p {shlex.quote(ws + '/dist')}"], capture_output=True, timeout=25, creationflags=NO_WIN)
        with green_whl.open("rb") as fw:
            up = subprocess.run(c_ssh + [f"cat > {shlex.quote(remote_whl)}"], stdin=fw, capture_output=True, timeout=120, creationflags=NO_WIN)
        if up.returncode != 0:
            sys.stdout.write(json.dumps({"aborted": "whl_upload_failed", "rc": up.returncode, "err": _clean(up.stderr.decode("utf-8", "replace"), 240)}) + "\n")
            return 0
        rcfg = json.dumps({
            "python_bin": args["python_bin"],
            "whl_path": remote_whl,
            "ws_root": ws,
            "expected_sha": args["expected_sha"],
            "worker_indices": args["worker_indices"],
        })
        r = subprocess.run(
            c_ssh + [f"{args['python_bin']} -B - {shlex.quote(rcfg)}"],
            input=REMOTE_PREP.encode("utf-8"), capture_output=True, timeout=240, creationflags=NO_WIN,
        )
        so = r.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BP3\n" not in so or "EP3" not in so:
            sys.stdout.write(json.dumps({"aborted": "prep_parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
            return 0
        sys.stdout.write(so.split("BP3\n", 1)[1].split("EP3", 1)[0].strip() + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 240)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

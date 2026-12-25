#!/usr/bin/env python3
"""Step 1+2 for v0.2.8 (68ae412b): rebuild wheel reusing audited inst, audit segments.py, run 7/7 test_probe_segments.py."""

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

PEER_REPACK_AND_TEST = r'''import base64, hashlib, json, os, shutil, subprocess, sys, tarfile, zipfile
from pathlib import Path

cfg = json.loads(base64.b64decode(sys.argv[1]).decode("utf-8"))
tgz = Path(cfg["tgz"])
base = Path(cfg["base"])
reuse_inst = Path(cfg["reuse_inst"])
py_exe = cfg["peer_python"]
ver = cfg["version"]

if not reuse_inst.is_dir():
    print("BRP")
    print(json.dumps({"aborted": "reuse_inst_missing", "reuse_inst": str(reuse_inst)}))
    print("ERP")
    sys.exit(0)

src = base / "src"
dist = base / "dist"
overlay = base / "py_overlay"
for d in (src, dist, overlay):
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True, exist_ok=True)
with tarfile.open(tgz, "r:gz") as tf:
    tf.extractall(src)

# Pack wheel reusing audited C++ install_prefix (src/ unchanged between 7e5479a6 and 68ae412b)
def run_sh(cmd, t=180):
    return subprocess.run(["bash", "-lc", cmd], capture_output=True, text=True, timeout=t)

env_prefix = "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true; "
rc_whl = run_sh(
    env_prefix + f"{py_exe!r} {str(src / 'scripts/build_straggler_wheel.py')!r} --install-prefix {str(reuse_inst)!r} --output-dir {str(dist)!r} --version {ver}",
    t=120,
)
whls = sorted(dist.glob("*.whl"))
out = {"whl_rc": rc_whl.returncode, "whl_tail": ((rc_whl.stdout or "") + "\n" + (rc_whl.stderr or ""))[-400:]}
if rc_whl.returncode != 0 or not whls:
    print("BRP"); print(json.dumps(out)); print("ERP"); sys.exit(0)

whl = whls[0]
raw = whl.read_bytes()
wsha = hashlib.sha256(raw).hexdigest()
with zipfile.ZipFile(whl, "r") as zf:
    names = sorted(zf.namelist())
    meta_name = next(n for n in names if n.endswith(".dist-info/METADATA"))
    meta_txt = zf.read(meta_name).decode("utf-8", "replace")
    seg_txt = zf.read("tilexr_straggler/segments.py").decode("utf-8", "replace")

meta_ver = next((ln.split(":", 1)[1].strip() for ln in meta_txt.splitlines() if ln.startswith("Version:")), "")
has_prepare = "prepare_segment" in seg_txt
has_leaf_mkdir = "folder.mkdir(exist_ok=True)" in seg_txt
has_old_parents = "folder.mkdir(parents=True, exist_ok=True)" in seg_txt
has_host_tcp = any("_host_tcp.py" in n for n in names)

out["wheel"] = {
    "name": whl.name,
    "path": str(whl),
    "size": len(raw),
    "sha256": wsha,
    "entry_count": len(names),
    "metadata_version": meta_ver,
    "has_prepare_segment": has_prepare,
    "has_leaf_mkdir_exist_ok": has_leaf_mkdir,
    "has_old_parents_mkdir": has_old_parents,
    "has_host_tcp": has_host_tcp,
    "so_files": [n for n in names if n.endswith(".so")],
}

# Step 2: install into isolated --target and run test_probe_segments.py -v
rc_pip = run_sh(f"{py_exe!r} -m pip install --no-deps --target {str(overlay)!r} {str(whl)!r}", t=90)
out["pip_rc"] = rc_pip.returncode
if rc_pip.returncode != 0:
    out["pip_err"] = (rc_pip.stderr or "")[-300:]
    print("BRP"); print(json.dumps(out)); print("ERP"); sys.exit(0)

v_cmd = (
    env_prefix
    + f"export PATH={overlay}/bin:$PATH; "
    + f"export PYTHONPATH={overlay}:{src}:{src}/tools/straggler:$PYTHONPATH; "
    + f"export LD_LIBRARY_PATH={overlay}/tilexr_straggler/lib:$LD_LIBRARY_PATH; "
    + f"cd {src} && {py_exe!r} -B tests/diagnostics/integration/test_probe_segments.py -v"
)
rp = run_sh(v_cmd, t=120)
comb = ((rp.stdout or "") + "\n" + (rp.stderr or "")).replace("\r", "")
v_lines = [l.strip() for l in comb.splitlines() if " ... " in l or l.startswith("Ran ") or l.strip() in ("OK", "FAILED") or "FAILED (" in l]
out["seg_test"] = {
    "rc": rp.returncode,
    "lines": v_lines,
    "tail": comb[-400:] if rp.returncode != 0 else "",
}
print("BRP")
print(json.dumps(out))
print("ERP")
'''

PULL_WHL_PY = """import base64, sys
from pathlib import Path
print("BW_B64")
print(base64.b64encode(Path(sys.argv[1]).read_bytes()).decode("ascii"))
print("EW_B64")
"""


def _clean(t: object, lim: int = 300) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for ch in iter(lambda: f.read(1 << 20), b""):
            h.update(ch)
    return h.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        opts = [
            "-F", "none", "-T", "-i", args["key_path"],
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=15",
            "-o", "LogLevel=ERROR",
        ]
        repo = Path(args["green_repo"])
        branch = args["branch"]
        prev_sha = args["prev_sha"]
        expected_sha = args["expected_sha"]
        out_dir = Path(args["green_out_dir"])
        out_dir.mkdir(parents=True, exist_ok=True)
        res = {}

        gf = subprocess.run(["git", "-C", str(repo), "fetch", "origin", branch], capture_output=True, text=True, timeout=90, creationflags=NO_WIN)
        res["git_fetch_rc"] = gf.returncode
        if gf.returncode != 0:
            res["git_fetch_err"] = _clean(gf.stderr, 300)
            sys.stdout.write(json.dumps(res) + "\n")
            return 0
        actual_sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "FETCH_HEAD"], capture_output=True, text=True, timeout=15, creationflags=NO_WIN).stdout.strip()
        res["fetch_head"] = actual_sha
        if actual_sha != expected_sha:
            res["aborted"] = "sha_mismatch"
            sys.stdout.write(json.dumps(res) + "\n")
            return 0

        gd = subprocess.run(["git", "-C", str(repo), "diff", "--name-only", f"{prev_sha}..{expected_sha}"], capture_output=True, text=True, timeout=15, creationflags=NO_WIN)
        diff_files = [l.strip() for l in gd.stdout.splitlines() if l.strip()]
        res["diff_files"] = diff_files
        res["src_unchanged"] = not any(f.startswith("src/") for f in diff_files)

        tgz_local = out_dir / "tilexr-src.tar.gz"
        ga = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar.gz", "-o", str(tgz_local), expected_sha], capture_output=True, text=True, timeout=60, creationflags=NO_WIN)
        if ga.returncode != 0 or not tgz_local.is_file():
            res["aborted"] = "archive_failed"
            sys.stdout.write(json.dumps(res) + "\n")
            return 0
        res["archive"] = {"path": str(tgz_local), "size": tgz_local.stat().st_size, "sha256": _sha256(tgz_local)}

        p_ssh = [ssh_bin, *opts, "-p", str(int(args["peer_port"])), f"{args['peer_user']}@{args['entry_host']}"]
        p_base = args["peer_base"]
        p_tgz = f"{p_base}/tilexr-src.tar.gz"
        subprocess.run(p_ssh + [f"mkdir -p {shlex.quote(p_base)}"], capture_output=True, timeout=25, creationflags=NO_WIN)
        with tgz_local.open("rb") as f_in:
            up = subprocess.run(p_ssh + [f"cat > {shlex.quote(p_tgz)}"], stdin=f_in, capture_output=True, timeout=180, creationflags=NO_WIN)
        if up.returncode != 0:
            res["aborted"] = "peer_upload_failed"
            sys.stdout.write(json.dumps(res) + "\n")
            return 0

        cfg_b64 = base64.b64encode(json.dumps({
            "tgz": p_tgz,
            "base": p_base,
            "reuse_inst": args["reuse_inst"],
            "peer_python": args["peer_python"],
            "version": args["version"],
        }).encode("utf-8")).decode("ascii")
        rb = subprocess.run(p_ssh + [f"python3 -B - {cfg_b64}"], input=PEER_REPACK_AND_TEST.encode("utf-8"), capture_output=True, timeout=360, creationflags=NO_WIN)
        so = rb.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BRP\n" not in so or "ERP" not in so:
            res["aborted"] = "peer_parse_fail"
            res["rc"] = rb.returncode
            res["err"] = _clean(rb.stderr.decode("utf-8", "replace"), 300)
            res["tail"] = _clean(so[-300:], 300)
            sys.stdout.write(json.dumps(res) + "\n")
            return 0
        bres = json.loads(so.split("BRP\n", 1)[1].split("ERP", 1)[0].strip())
        res.update(bres)

        if "wheel" in bres:
            rp = subprocess.run(p_ssh + [f"python3 -B - {shlex.quote(bres['wheel']['path'])}"], input=PULL_WHL_PY.encode("utf-8"), capture_output=True, timeout=120, creationflags=NO_WIN)
            pso = rp.stdout.decode("utf-8", "replace").replace("\r", "")
            if "BW_B64\n" in pso and "EW_B64" in pso:
                raw = base64.b64decode(pso.split("BW_B64\n", 1)[1].split("EW_B64", 1)[0].strip().replace("\n", ""))
                got_sha = hashlib.sha256(raw).hexdigest()
                assert got_sha == bres["wheel"]["sha256"], "wheel sha mismatch"
                dst = out_dir / bres["wheel"]["name"]
                dst.write_bytes(raw)
                res["green_archive"] = {"path": str(dst), "size": len(raw), "sha256": got_sha, "sha_match": True}
                (out_dir / "audit.json").write_text(json.dumps(res, indent=2), encoding="utf-8")

        sys.stdout.write(json.dumps(res, ensure_ascii=True) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 240)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

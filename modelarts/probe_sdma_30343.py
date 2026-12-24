#!/usr/bin/env python3
"""Read-only probe for Ascend A5 SDMA environment, NPU occupancy, and reusable artifacts."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
import subprocess

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import modelarts_workers as mw

MAX_STDOUT_BYTES = 40 * 1024
BEGIN_MARK = "===SDMA_PROBE_JSON_BEGIN==="
END_MARK = "===SDMA_PROBE_JSON_END==="


def _sanitize_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(ch for ch in text if ch in ("\n", "\t") or ord(ch) >= 0x20)


def _fail(msg: str) -> int:
    clean = _sanitize_text(msg)
    data = clean.encode("utf-8", errors="replace")
    if len(data) > 2500:
        clean = "...(tail)\n" + data[-2400:].decode("utf-8", errors="ignore")
    sys.stderr.write(clean + "\n")
    return 1


REMOTE_PY = r"""import json, os, pathlib, re, shutil, subprocess

def run_cmd(argv, timeout=15):
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, errors="replace")
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except Exception as exc:
        return -1, "", f"{type(exc).__name__}: {exc}"

def clean(s, limit=1500):
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = "".join(ch for ch in s if ch in ("\n", "\t") or ord(ch) >= 0x20)
    return s[:limit]

info = {}
info["hostname"] = run_cmd(["hostname"])[1]
info["uname"] = run_cmd(["uname", "-a"])[1]
info["ma_job_name"] = os.environ.get("MA_JOB_NAME", "")
info["ma_job_start_time"] = os.environ.get("MA_JOB_START_TIME", "")

rc_smi, out_smi, err_smi = run_cmd(["npu-smi", "info"], timeout=20)
info["npu_smi_rc"] = rc_smi
info["npu_smi_raw_head"] = clean(out_smi, 4500)
if err_smi and rc_smi != 0:
    info["npu_smi_err"] = clean(err_smi, 400)

ver_line = ""
for ln in out_smi.splitlines():
    if "npu-smi" in ln.lower() or "version" in ln.lower():
        ver_line = ln.strip()
        break
info["npu_smi_version"] = ver_line

# Parse busy NPU devices from the process table at the bottom of `npu-smi info`
busy_npus = set()
proc_lines = []
in_procs = False
for ln in out_smi.splitlines():
    if "Process id" in ln and "Process name" in ln:
        in_procs = True
        continue
    if in_procs and ln.strip().startswith("|") and "No running processes" not in ln:
        parts = [p.strip() for p in ln.strip().strip("|").split("|")]
        if parts and parts[0]:
            m = re.match(r"(\d+)", parts[0])
            if m:
                busy_npus.add(int(m.group(1)))
                proc_lines.append(clean(ln.strip(), 160))
info["busy_npus"] = sorted(busy_npus)
info["busy_procs"] = proc_lines[:20]

# Discover total NPU ids
npu_ids = []
rc_l, out_l, _ = run_cmd(["npu-smi", "info", "-l"], timeout=15)
if rc_l == 0:
    for ln in out_l.splitlines():
        m = re.search(r"NPU ID\s*:\s*(\d+)", ln)
        if m:
            npu_ids.append(int(m.group(1)))
info["npu_ids"] = npu_ids
info["idle_npus"] = [i for i in npu_ids if i not in busy_npus]

rc_bd, out_bd, _ = run_cmd(["npu-smi", "info", "-t", "board", "-i", "0"], timeout=15)
info["npu_board_sample"] = "\n".join(clean(out_bd, 2500).splitlines()[:25]) if rc_bd == 0 else ""

# CANN & toolchain
cann_paths = sorted(str(p) for p in pathlib.Path("/usr/local/Ascend").glob("cann*"))
info["cann_paths"] = cann_paths
env_cmd = (
    "set +u; "
    "for f in /usr/local/Ascend/cann/set_env.sh /usr/local/Ascend/ascend-toolkit/set_env.sh; do "
    "  [ -f \"$f\" ] && source \"$f\" >/dev/null 2>&1 && break; "
    "done; "
    "echo ASCEND_HOME_PATH=${ASCEND_HOME_PATH:-}; "
    "echo BISHENG=$(command -v bisheng || true); "
    "bisheng --version 2>&1 | head -n 3; "
    "echo CMAKE=$(command -v cmake || true); "
    "cmake --version 2>&1 | head -n 1; "
    "echo GXX=$(command -v g++ || true); "
    "g++ --version 2>&1 | head -n 1"
)
rc_env, out_env, _ = run_cmd(["bash", "-c", env_cmd], timeout=20)
info["toolchain"] = clean(out_env, 1200) if rc_env == 0 else f"rc={rc_env}"

# Driver HAL headers & key runtime libs
def find_matches(root, names, limit=12):
    found = []
    rp = pathlib.Path(root)
    if not rp.exists():
        return found
    for dirpath, dirnames, filenames in os.walk(rp):
        depth = len(pathlib.Path(dirpath).relative_to(rp).parts)
        if depth > 6:
            dirnames[:] = []
            continue
        for fn in filenames:
            if fn in names:
                found.append(os.path.join(dirpath, fn))
                if len(found) >= limit:
                    return found
    return found

info["driver_hal_headers"] = find_matches("/usr/local/Ascend", {"ascend_hal.h"}, limit=10)
info["runtime_libs"] = find_matches(
    "/usr/local/Ascend",
    {"libruntime.so", "libopapi.so", "libascend_hal.so", "libascendcl.so"},
    limit=16,
)

# Writable NFS mounts
nfs_mounts = []
rc_df, out_df, _ = run_cmd(["df", "-Th"], timeout=10)
if rc_df == 0:
    for ln in out_df.splitlines()[1:]:
        cols = ln.split()
        if len(cols) >= 7 and cols[1] in ("nfs", "nfs4"):
            mp = cols[6]
            nfs_mounts.append({
                "mountpoint": mp,
                "fstype": cols[1],
                "size": cols[2],
                "avail": cols[4],
                "writable": os.access(mp, os.W_OK),
            })
info["nfs_mounts"] = nfs_mounts

# Existing SDMA / TileXR artifacts (bounded to 40 paths)
hits = []
for base in ("/home/ma-user/work", "/mnt/sfsturbo/tilexr"):
    bp = pathlib.Path(base)
    if not bp.exists():
        continue
    for dirpath, dirnames, filenames in os.walk(bp):
        depth = len(pathlib.Path(dirpath).relative_to(bp).parts)
        if depth > 5:
            dirnames[:] = []
            continue
        low_d = dirpath.lower()
        for fn in filenames:
            low_f = fn.lower()
            if (
                "sdma" in low_f
                or "host-warm10x" in low_f
                or "tilexr" in low_f
                or ("sdma" in low_d and ("host" in low_f or "kernel" in low_f or "manifest" in low_f))
            ):
                hits.append(os.path.join(dirpath, fn))
                if len(hits) >= 40:
                    break
        if len(hits) >= 40:
            break
info["existing_sdma_files"] = hits

# SSH config worker aliases count
ssh_cfg = pathlib.Path("/root/.ssh/config")
aliases = []
if ssh_cfg.exists():
    try:
        for ln in ssh_cfg.read_text(errors="replace").splitlines():
            m = re.match(r"^\s*Host\s+(ma-w\S+)", ln)
            if m:
                aliases.append(m.group(1))
    except OSError:
        pass
info["ssh_config_worker_count"] = len(aliases)
info["ssh_config_workers_sample"] = aliases[:8]

print("===SDMA_PROBE_JSON_BEGIN===")
print(json.dumps(info, ensure_ascii=True, indent=2))
print("===SDMA_PROBE_JSON_END===")
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    cli = parser.parse_args()

    try:
        params = json.loads(Path(cli.args_file).read_text(encoding="utf-8"))
        parsed = params["parsed"]
        entry = parsed["entry"]
        key_file = mw.resolve_key_file(parsed, None, None)
        ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
        target = f"{entry['user']}@{entry['host']}"
        port = str(int(entry["port"]))

        cmd = [
            ssh_bin,
            "-o", "BatchMode=yes",
            "-o", "StrictHostKeyChecking=accept-new",
            "-o", "ConnectTimeout=15",
            "-i", str(key_file),
            "-p", port,
            target,
            "python3 -B -",
        ]
        proc = subprocess.run(
            cmd,
            input=REMOTE_PY,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
        )
        if proc.returncode != 0:
            return _fail(f"SSH probe failed (rc={proc.returncode}): {proc.stderr[-1500:]}")

        out = _sanitize_text(proc.stdout)
        b_idx = out.find(BEGIN_MARK)
        e_idx = out.find(END_MARK)
        if b_idx == -1 or e_idx == -1 or e_idx <= b_idx:
            return _fail(f"Probe markers missing from remote stdout: {out[-1500:]}")
        raw_json = out[b_idx + len(BEGIN_MARK):e_idx].strip()
        payload = json.loads(raw_json)
        rendered = json.dumps(payload, ensure_ascii=True, indent=2)
        if len(rendered.encode("utf-8")) > MAX_STDOUT_BYTES:
            rendered = json.dumps(payload, ensure_ascii=True)
        if len(rendered.encode("utf-8")) > MAX_STDOUT_BYTES:
            return _fail(f"Probe JSON exceeds {MAX_STDOUT_BYTES} bytes")
        sys.stdout.write(rendered + "\n")
        return 0
    except Exception as exc:
        return _fail(f"{type(exc).__name__}: {exc}")


if __name__ == "__main__":
    raise SystemExit(main())

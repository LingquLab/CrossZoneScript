#!/usr/bin/env python3
"""Cross-zone orchestrator: build and run the unified 6-step Ascend950DT SDMA benchmark suite."""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tarfile
import tempfile

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import modelarts_workers as mw

MAX_STDOUT_BYTES = 45 * 1024
HARNESS_FILES = (
    "sdma_6step_warm.cpp",
    "sdma_6step_bench.cpp",
    "sdma_6step_host.cpp",
)
CN_TZ = dt.timezone(dt.timedelta(hours=8))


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


def _run_git(argv: list[str], cwd: Path, timeout: int = 180) -> str:
    env = os.environ.copy()
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never")
    proc = subprocess.run(
        ["git", *argv],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(argv[:3])} failed (rc={proc.returncode}): {proc.stderr.strip()[-400:]}"
        )
    return proc.stdout.strip()


def prepare_tilexr_bare(repo_url: str, repo_branch: str, repo_commit: str) -> Path:
    cache_root = Path.cwd() / "repo_cache"
    cache_root.mkdir(parents=True, exist_ok=True)
    bare_dir = cache_root / "TileXR.git"
    if not (bare_dir / "HEAD").is_file():
        _run_git(
            ["clone", "--bare", "--no-tags", "--single-branch", "--branch", repo_branch, repo_url, str(bare_dir)],
            cache_root,
            timeout=180,
        )
    else:
        _run_git(
            ["fetch", "--no-tags", "origin", f"+refs/heads/{repo_branch}:refs/heads/{repo_branch}"],
            bare_dir,
            timeout=180,
        )
    try:
        obj_type = _run_git(["cat-file", "-t", repo_commit], bare_dir, timeout=30)
    except RuntimeError:
        _run_git(["fetch", "--no-tags", "origin", repo_commit], bare_dir, timeout=180)
        obj_type = _run_git(["cat-file", "-t", repo_commit], bare_dir, timeout=30)
    if obj_type != "commit":
        raise RuntimeError(f"Expected commit object for {repo_commit}, got {obj_type!r}")
    return bare_dir


def _upload_tarball_to_worker0(
    ssh_bin: str,
    entry: dict,
    key_file: Path,
    archive: Path,
    remote_dir: str,
    user: str,
    timeout: int = 240,
    replace_dir: bool = True,
) -> None:
    parent_q = shlex.quote(str(Path(remote_dir).parent.as_posix()))
    dest_q = shlex.quote(remote_dir)
    if replace_dir:
        stage_q = shlex.quote(f"{remote_dir}.stage.{user}.{os.getpid()}")
        old_q = shlex.quote(f"{remote_dir}.old.{user}.{os.getpid()}")
        cmd = (
            f"set -e; mkdir -p {parent_q}; rm -rf {stage_q}; mkdir -p {stage_q}; "
            f"tar -xzf - -C {stage_q}; "
            f"if [ -e {dest_q} ]; then mv {dest_q} {old_q}; fi; "
            f"mv {stage_q} {dest_q}; rm -rf {old_q}; echo __UPLOAD_OK__"
        )
    else:
        cmd = f"set -e; mkdir -p {dest_q}; tar -xzf - -C {dest_q}; echo __UPLOAD_OK__"
    with open(archive, "rb") as f_in:
        proc = subprocess.run(
            [ssh_bin, *mw.entry_ssh_base_opts(key_file, entry["port"]), f"{entry['user']}@{entry['host']}", cmd],
            stdin=f_in,
            capture_output=True,
            timeout=timeout,
        )
    if proc.returncode != 0 or b"__UPLOAD_OK__" not in proc.stdout:
        err = proc.stderr.decode("utf-8", errors="replace").strip()[-400:]
        raise RuntimeError(f"tar|ssh upload to {remote_dir} failed (rc={proc.returncode}): {err}")


def upload_tilexr_subset(
    ssh_bin: str,
    entry: dict,
    key_file: Path,
    bare_dir: Path,
    repo_commit: str,
    remote_dir: str,
    user: str,
) -> None:
    with tempfile.TemporaryDirectory(prefix="tilexr-arc-") as tmp:
        archive = Path(tmp) / "tilexr_sdma_src.tar.gz"
        _run_git(
            ["archive", "--format=tar.gz", "-o", str(archive), repo_commit, "src/include", "src/comm"],
            bare_dir,
            timeout=120,
        )
        _upload_tarball_to_worker0(ssh_bin, entry, key_file, archive, remote_dir, user, timeout=180, replace_dir=True)


def upload_harness(
    ssh_bin: str,
    entry: dict,
    key_file: Path,
    remote_dir: str,
    user: str,
) -> None:
    with tempfile.TemporaryDirectory(prefix="sdma-harness-") as tmp:
        archive = Path(tmp) / "harness.tar.gz"
        with tarfile.open(archive, "w:gz") as tf:
            for fn in HARNESS_FILES:
                tf.add(SCRIPT_DIR / fn, arcname=fn)
        _upload_tarball_to_worker0(ssh_bin, entry, key_file, archive, remote_dir, user, timeout=60, replace_dir=False)


def build_case_matrix() -> list[dict]:
    cases: list[dict] = []

    def add(case_id: str, step: str, mode: int, channels: int, aivs: int, per_ch: int,
            payload: int, stride: int, batch_sqes: int, window: int,
            prewarm: int, warmups: int, rounds: int, trace: int = 0) -> None:
        cases.append({
            "case_id": case_id,
            "step": step,
            "mode": mode,
            "channels": channels,
            "aivs": aivs,
            "per_channel": per_ch,
            "payload": payload,
            "stride": stride,
            "batch_sqes": batch_sqes,
            "window": window,
            "prewarm": prewarm,
            "warmups": warmups,
            "rounds": rounds,
            "trace": trace,
        })

    # Step 1: Prewarm effect (5 logical cases)
    add("s1_cold_8x16_600", "step1", 0, 16, 8, 600, 512, 4096, 128, 1, 0, 0, 1, trace=1)
    add("s1_warm_8x16_600_r1", "step1", 0, 16, 8, 600, 512, 4096, 128, 1, 1, 0, 1, trace=1)
    add("s1_warm_8x16_600_r2", "step1", 0, 16, 8, 600, 512, 4096, 128, 1, 1, 0, 1, trace=1)
    add("s1_cold_32x32_b128", "step1", 1, 32, 32, 1600, 512, 4096, 128, 2, 0, 0, 1)
    add("s1_warm_32x32_b128", "step1", 1, 32, 32, 1600, 512, 4096, 128, 2, 1, 0, 1)

    # Step 2: Max-channel 32x32 SQE & window sweep (11 core + 2 Phase-2 196,608-pkt bridge = 13 cases)
    add("s2_single_w1", "step2", 0, 32, 32, 1600, 512, 4096, 128, 1, 1, 10, 10)
    for q in (32, 64, 128, 256, 512):
        for w in (1, 2):
            add(f"s2_sqe{q}_w{w}", "step2", 1, 32, 32, 1600, 512, 4096, q, w, 1, 10, 10)
    add("s2_196k_sqe128_w2", "step2_bridge", 1, 32, 32, 6144, 512, 4096, 128, 2, 1, 10, 10)
    add("s2_196k_sqe256_w2", "step2_bridge", 1, 32, 32, 6144, 512, 4096, 256, 2, 1, 10, 10)

    # Step 3: Full-issue tail-only wait verification (6 cases)
    for b in (512, 1024):
        add(f"s3_b{b}_w2", "step3", 1, 32, 32, 1600, b, 4096, 128, 2, 1, 10, 10)
        add(f"s3_b{b}_final_per_batch", "step3", 2, 32, 32, 1600, b, 4096, 128, 1, 1, 10, 10)
        add(f"s3_b{b}_final_single_tail", "step3", 3, 32, 32, 1600, b, 4096, 128, 1, 1, 10, 10)

    # Step 4: Channel sweep 8..32 step 2, AIV=ch, 1 prewarm AIV, 128 SQE/w2, 10x10 (26 cases)
    for b in (32, 512):
        for c in range(8, 33, 2):
            add(f"s4_b{b}_c{c}", "step4", 1, c, c, 1600, b, 4096, 128, 2, 1, 10, 10)

    # Step 5: Intermediate small-packet peak Mpps check points (6 cases)
    for b in (64, 128, 256):
        for c in (28, 32):
            add(f"s5_b{b}_c{c}", "step5", 1, c, c, 1600, b, 4096, 128, 2, 1, 10, 10)

    # Step 6: Payload bandwidth scaling, unified 32 KiB stride (7 cases)
    for b in (512, 1024, 2048, 4096, 8192, 16384, 32768):
        add(f"s6_stride32k_b{b}", "step6", 1, 32, 32, 1600, b, 32768, 128, 2, 1, 10, 10)

    assert len(cases) == 63, f"Expected 63 logical cases, got {len(cases)}"
    return cases


IDLE_PROBE_SRC = """import json, re, subprocess
o = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, errors="replace").stdout
ol = subprocess.run(["npu-smi", "info", "-l"], capture_output=True, text=True, errors="replace").stdout
ids = [int(m.group(1)) for ln in ol.splitlines() for m in [re.search(r"NPU ID\\s*:\\s*(\\d+)", ln)] if m]
busy = set()
inp = False
for ln in o.splitlines():
    if "Process id" in ln and "Process name" in ln:
        inp = True
        continue
    if inp and ln.strip().startswith("|") and "No running processes" not in ln:
        pts = [p.strip() for p in ln.strip().strip("|").split("|")]
        m = re.match(r"(\\d+)", pts[0]) if pts else None
        if m:
            busy.add(int(m.group(1)))
idle = [i for i in ids if i not in busy]
print("__IDLE_JSON__" + json.dumps({"ids": ids, "busy": sorted(busy), "idle": idle}))
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    cli = parser.parse_args()

    try:
        params = json.loads(Path(cli.args_file).read_text(encoding="utf-8"))
        parsed = params["parsed"]
        tilexr_repo_url = str(params["tilexr_repo_url"])
        tilexr_branch = str(params["tilexr_branch"])
        tilexr_commit = str(params["tilexr_commit"])
        ws_user = mw.validate_safe_token(str(params.get("ws_user", "linzhen")), "workspace user")
        namespace = mw.validate_safe_token(str(params.get("namespace", "tilexr")), "namespace")
        entry = parsed["entry"]
        key_file = mw.resolve_key_file(parsed, None, None)
        ssh_bin = mw.find_openssh_tool("ssh") or "ssh"

        # Step A: bare clone TileXR commit locally on green
        bare_dir = prepare_tilexr_bare(tilexr_repo_url, tilexr_branch, tilexr_commit)

        # Step B1: initialize hybrid NFS + local /tmp workspace on worker-0
        init_py = f"""import datetime as dt, json, os, subprocess, time
cn = dt.timezone(dt.timedelta(hours=8))
job_id = {parsed.get("job_id")!r}
job_name = os.environ.get("MA_JOB_NAME", "") or f"ma-job-{{job_id}}"
raw_st = os.environ.get("MA_JOB_START_TIME", "")
st_epoch = int(raw_st) if raw_st.isdigit() else None
nfs = None
df_p = subprocess.run(["df", "-Th"], capture_output=True, text=True)
for ln in df_p.stdout.splitlines()[1:]:
    pts = ln.split()
    if len(pts) >= 7 and pts[1] in ("nfs", "nfs4") and os.access(pts[6], os.W_OK):
        nfs = pts[6].rstrip("/")
        break
if not nfs:
    raise RuntimeError("No writable NFS mount detected")
ns = {namespace!r}
user = {ws_user!r}
user_root = f"{{nfs}}/{{ns}}/workspaces/{{user}}"
repos_dir = f"{{user_root}}/repos"
runs_root = f"{{user_root}}/runs"
os.makedirs(repos_dir, exist_ok=True)
os.makedirs(runs_root, exist_ok=True)
ts_str = dt.datetime.fromtimestamp(st_epoch if st_epoch is not None else int(time.time()), tz=cn).strftime("%Y%m%d_%H%M%S")
run_dir_name = f"{{ts_str}}_{{job_name}}"
if st_epoch is None:
    existing = sorted(d for d in os.listdir(runs_root) if d.endswith("_" + job_name) and os.path.isdir(os.path.join(runs_root, d)))
    if existing:
        run_dir_name = existing[-1]
run_dir = f"{{runs_root}}/{{run_dir_name}}"
os.makedirs(f"{{run_dir}}/summary", exist_ok=True)
os.makedirs(f"{{run_dir}}/bin", exist_ok=True)
local_root = f"/tmp/{{ns}}/{{user}}/{{job_name}}"
build_dir = f"{{local_root}}/build/sdma_6step"
for sub in ("build/sdma_6step", "pycache", "jit_cache", "runtime_logs"):
    os.makedirs(f"{{local_root}}/{{sub}}", exist_ok=True)
print("__MA_JSON__" + json.dumps({{
    "nfs": nfs,
    "job_name": job_name,
    "repo_dest": f"{{repos_dir}}/TileXR-sdma-6step",
    "run_dir": run_dir,
    "bin_dir": f"{{run_dir}}/bin",
    "local_root": local_root,
    "build_dir": build_dir,
}}))
"""
        paths = mw.run_entry_python(entry, key_file, init_py, timeout=60, ssh_bin=ssh_bin)

        # Step B2: upload unmodified TileXR src/include + src/comm and benchmark harness
        upload_tilexr_subset(ssh_bin, entry, key_file, bare_dir, tilexr_commit, paths["repo_dest"], ws_user)
        upload_harness(ssh_bin, entry, key_file, paths["build_dir"], ws_user)

        # Step C1: CPU-only build on worker-0 + readelf UB check + ldd check + atomic stage
        repo_q = shlex.quote(paths["repo_dest"])
        build_q = shlex.quote(paths["build_dir"])
        bin_q = shlex.quote(paths["bin_dir"])
        local_q = shlex.quote(paths["local_root"])
        build_bash = f"""set -euo pipefail
REPO={repo_q}
BUILD={build_q}
BIN={bin_q}
LOCAL={local_q}
export ASCEND_CACHE_PATH="$LOCAL/jit_cache"
export PYTHONPYCACHEPREFIX="$LOCAL/pycache"
source /usr/local/Ascend/cann/set_env.sh >/dev/null 2>&1

INCS=(
  -I"$REPO/src/include"
  -I"$REPO/src/comm"
  -I"$ASCEND_HOME_PATH/include"
  -I"$ASCEND_HOME_PATH/aarch64-linux/include"
  -I"$ASCEND_HOME_PATH/aarch64-linux/pkg_inc"
  -I"$ASCEND_HOME_PATH/aarch64-linux/pkg_inc/runtime"
  -I"$ASCEND_HOME_PATH/compiler/tikcpp"
  -I"$ASCEND_HOME_PATH/compiler/tikcpp/tikcfw"
  -I"$ASCEND_HOME_PATH/compiler/tikcpp/tikcfw/impl"
  -I"$ASCEND_HOME_PATH/compiler/tikcpp/tikcfw/interface"
  -I"$ASCEND_HOME_PATH/aarch64-linux/asc/include"
  -I"$ASCEND_HOME_PATH/aarch64-linux/ascendc/include"
  -I/usr/local/Ascend/driver/kernel/inc
)

BISHENG="$ASCEND_HOME_PATH/bin/bisheng"
LLD="$ASCEND_HOME_PATH/bin/ld.lld"

echo "STAGE=compile_warm" >&2
"$BISHENG" -xcce --cce-aicore-only --cce-aicore-arch=dav-c310-vec \\
  -mllvm -cce-aicore-stack-size=0x8000 \\
  -mllvm -cce-aicore-function-stack-size=0x8000 \\
  -mllvm -cce-aicore-dcci-insert-for-scalar=false \\
  -O2 -std=gnu++17 -DCATLASS_ARCH=3510 -DTILEXR_SDMA_FORCE_A5=1 \\
  "${{INCS[@]}}" -c "$BUILD/sdma_6step_warm.cpp" -o "$BUILD/sdma_warm.o"
"$LLD" -m aicorelinux -Ttext=0 --no-mmap-output-file \\
  "$BUILD/sdma_warm.o" --static --allow-multiple-definition -o "$BUILD/sdma_warm.bin"

echo "STAGE=compile_bench" >&2
"$BISHENG" -xcce --cce-aicore-only --cce-aicore-arch=dav-c310-vec \\
  -mllvm -cce-aicore-stack-size=0x8000 \\
  -mllvm -cce-aicore-function-stack-size=0x8000 \\
  -mllvm -cce-aicore-dcci-insert-for-scalar=false \\
  -O2 -std=gnu++17 -DCATLASS_ARCH=3510 -DTILEXR_SDMA_FORCE_A5=1 \\
  "${{INCS[@]}}" -c "$BUILD/sdma_6step_bench.cpp" -o "$BUILD/sdma_bench.o"
"$LLD" -m aicorelinux -Ttext=0 --no-mmap-output-file \\
  "$BUILD/sdma_bench.o" --static --allow-multiple-definition -o "$BUILD/sdma_bench.bin"

echo "STAGE=ub_check" >&2
UB_REPORT="$(python3 - "$BUILD/sdma_warm.bin" "$BUILD/sdma_bench.bin" <<'PY'
import json, re, subprocess, sys
out = {{}}
for path in sys.argv[1:]:
    sec_p = subprocess.run(["readelf", "-SW", path], capture_output=True, text=True, check=True)
    sym_p = subprocess.run(["readelf", "-sW", path], capture_output=True, text=True, check=True)
    ub_secs = {{}}
    total_sec = 0
    for ln in sec_p.stdout.splitlines():
        if any(k in ln.lower() for k in ("ub", "local", "share", "smem", "bss")):
            m = re.search(r"\\]\\s+(\\S+)\\s+\\S+\\s+[0-9a-fA-F]+\\s+[0-9a-fA-F]+\\s+([0-9a-fA-F]+)", ln)
            if m:
                sz = int(m.group(2), 16)
                ub_secs[m.group(1)] = sz
                if "ub" in m.group(1).lower() or "share" in m.group(1).lower():
                    total_sec += sz
    if total_sec >= 200000:
        raise SystemExit(f"UB section check failed for {{path}}: {{total_sec}} B >= 200000 B (maxSmSize=262144)")
    syms = [ln.strip() for ln in sym_p.stdout.splitlines() if "sdma_" in ln and "FUNC" in ln]
    out[path.rsplit("/", 1)[-1]] = {{"ub_related_sections": ub_secs, "ub_sum_bytes": total_sec, "func_syms": syms[:8]}}
print(json.dumps(out))
PY
)"

echo "STAGE=compile_host" >&2
g++ -std=c++17 -O2 -DTILEXR_LOG_DISABLE_SPDLOG -Wno-deprecated-declarations \\
  "${{INCS[@]}}" \\
  "$BUILD/sdma_6step_host.cpp" \\
  "$REPO/src/comm/sdma/tilexr_sdma_a5_backend.cpp" \\
  -L"$ASCEND_HOME_PATH/aarch64-linux/lib64" \\
  -L/usr/local/Ascend/driver/lib64/driver \\
  -lascendcl -lruntime -lascend_hal -ldl -lpthread \\
  -Wl,-rpath,/usr/local/Ascend/driver/lib64/driver:"$ASCEND_HOME_PATH/aarch64-linux/lib64" \\
  -o "$BUILD/sdma_6step_host"

echo "STAGE=ldd_check" >&2
LDD_OUT="$(ldd "$BUILD/sdma_6step_host")"
if grep -q "not found" <<< "$LDD_OUT"; then
  echo "ERROR: Missing shared libraries:" >&2
  echo "$LDD_OUT" >&2
  exit 1
fi
HAL_LINE="$(grep 'libascend_hal.so' <<< "$LDD_OUT" || true)"
if ! grep -q "/usr/local/Ascend/driver" <<< "$HAL_LINE"; then
  echo "ERROR: libascend_hal.so does not point to real driver: $HAL_LINE" >&2
  exit 1
fi

mkdir -p "$BIN"
for f in sdma_warm.bin sdma_bench.bin sdma_6step_host sdma_6step_warm.cpp sdma_6step_bench.cpp sdma_6step_host.cpp; do
  cp -f "$BUILD/$f" "$BIN/$f.tmp.$$"
  mv -f "$BIN/$f.tmp.$$" "$BIN/$f"
done
echo "__BUILD_META__$(python3 -c 'import json,sys; print(json.dumps({{"ub":json.loads(sys.argv[1]),"hal":sys.argv[2]}}))' "$UB_REPORT" "$HAL_LINE")"
"""
        bproc = subprocess.run(
            [ssh_bin, *mw.entry_ssh_base_opts(key_file, entry["port"]), f"{entry['user']}@{entry['host']}", "bash -s"],
            input=build_bash.encode("utf-8"),
            capture_output=True,
            timeout=240,
        )
        b_out = bproc.stdout.decode("utf-8", errors="replace")
        b_err = bproc.stderr.decode("utf-8", errors="replace")
        b_markers = [ln for ln in b_out.splitlines() if ln.startswith("__BUILD_META__")]
        if bproc.returncode != 0 or not b_markers:
            return _fail(f"Remote build failed (rc={bproc.returncode}).\nSTDERR:\n{b_err}\nSTDOUT:\n{b_out[-1200:]}")
        build_meta = json.loads(b_markers[-1].removeprefix("__BUILD_META__"))

        # Step C2: scan ma-w0..ma-w15 and select the worker with the MOST idle NPUs (preferring 8/8 idle)
        scan_parsed = dict(parsed)
        scan_parsed.setdefault("workers", [])
        idle_b64 = base64.b64encode(IDLE_PROBE_SRC.encode("utf-8")).decode("ascii")
        idle_cmd = f"python3 -c \"import base64; exec(base64.b64decode('{idle_b64}').decode())\""
        scan_res = mw.run_remote(
            scan_parsed, key_file, (30000, 30250), 31000,
            exec_cmd=idle_cmd, selected_workers=None, timeout=90,
        )
        candidates = []
        worker_summary = []
        for winfo in scan_res.get("workers", []):
            wname = str(winfo.get("name", "?"))
            wok = bool(winfo.get("ok"))
            idle_devs: list[int] = []
            busy_devs: list[int] = []
            all_ids: list[int] = []
            for ln in str(winfo.get("stdout", "")).splitlines():
                if ln.startswith("__IDLE_JSON__"):
                    d = json.loads(ln.removeprefix("__IDLE_JSON__"))
                    all_ids = [int(x) for x in d.get("ids", [])]
                    busy_devs = [int(x) for x in d.get("busy", [])]
                    idle_devs = [int(x) for x in d.get("idle", [])]
            worker_summary.append(f"{wname}: ok={wok} idle={idle_devs} busy={busy_devs}")
            if wok and idle_devs and winfo.get("ssh_target") and winfo.get("ssh_port"):
                # Prefer workers with 8/8 idle cards, then lowest worker index.
                idx_num = int(wname.split("-")[1]) if "-" in wname and wname.split("-")[1].isdigit() else 999
                candidates.append((-len(idle_devs), idx_num, wname, idle_devs[0], str(winfo["ssh_target"]), int(winfo["ssh_port"]), all_ids, busy_devs))
        if not candidates:
            return _fail("ERROR: No idle NPU found across workers:\n" + "\n".join(worker_summary))
        candidates.sort()
        _, _, target_worker, target_dev, t_host, t_port, t_ids, t_busy = candidates[0]

        # Step C3: upload case matrix and run full 6-step suite on the selected idle NPU
        cases = build_case_matrix()
        run_py_payload = json.dumps({
            "bin_dir": paths["bin_dir"],
            "results_dir": f"{paths['run_dir']}/nodes/{target_worker}/results/sdma_6step",
            "local_root": paths["local_root"],
            "target_worker": target_worker,
            "target_dev": target_dev,
            "tilexr_commit": tilexr_commit,
            "build_meta": build_meta,
            "worker_scan": worker_summary,
            "cases": cases,
        })
        runner_py = f"""import hashlib, json, os, pathlib, re, subprocess, sys, time

CFG = json.loads({run_py_payload!r})
BIN = pathlib.Path(CFG["bin_dir"])
RES = pathlib.Path(CFG["results_dir"])
CASES_DIR = RES / "cases"
LOGS_DIR = RES / "logs"
RES.mkdir(parents=True, exist_ok=True)
CASES_DIR.mkdir(parents=True, exist_ok=True)
LOGS_DIR.mkdir(parents=True, exist_ok=True)

# Refresh NFS directory cache
os.listdir(BIN)

def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

def npu_snapshot(dev):
    o = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, errors="replace").stdout
    ol = subprocess.run(["npu-smi", "info", "-l"], capture_output=True, text=True, errors="replace").stdout
    ids = [int(m.group(1)) for ln in ol.splitlines() for m in [re.search(r"NPU ID\\s*:\\s*(\\d+)", ln)] if m]
    busy = set()
    inp = False
    for ln in o.splitlines():
        if "Process id" in ln and "Process name" in ln:
            inp = True
            continue
        if inp and ln.strip().startswith("|") and "No running processes" not in ln:
            pts = [p.strip() for p in ln.strip().strip("|").split("|")]
            m = re.match(r"(\\d+)", pts[0]) if pts else None
            if m:
                busy.add(int(m.group(1)))
    return {{"ids": ids, "busy": sorted(busy), "target_idle": (dev in ids and dev not in busy)}}

def board_info(dev):
    bd = subprocess.run(["npu-smi", "info", "-t", "board", "-i", str(dev)], capture_output=True, text=True, errors="replace").stdout
    ver = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, errors="replace").stdout
    vln = next((ln.strip() for ln in ver.splitlines() if "npu-smi" in ln.lower()), "")
    lines = [ln.strip() for ln in bd.splitlines() if any(k in ln for k in ("NPU Name", "Chip Version", "Product", "Firmware"))]
    return {{"npu_smi_version": vln, "board_lines": lines[:8]}}

dev = int(CFG["target_dev"])
pre_snap = npu_snapshot(dev)
if not pre_snap["target_idle"]:
    raise SystemExit(f"Pre-check failed: NPU {{dev}} on {{CFG['target_worker']}} is busy: {{pre_snap}}")

env = os.environ.copy()
env["ASCEND_CACHE_PATH"] = f"{{CFG['local_root']}}/jit_cache"
env["PYTHONPYCACHEPREFIX"] = f"{{CFG['local_root']}}/pycache"
# Extract CANN env once via bash
env_out = subprocess.check_output(
    ["bash", "-c", "source /usr/local/Ascend/cann/set_env.sh >/dev/null 2>&1 && env -0"],
    timeout=30,
)
for item in env_out.split(b"\\x00"):
    if b"=" in item:
        k, v = item.split(b"=", 1)
        env[k.decode("utf-8", "ignore")] = v.decode("utf-8", "ignore")

host_bin = str(BIN / "sdma_6step_host")
warm_bin = str(BIN / "sdma_warm.bin")
bench_bin = str(BIN / "sdma_bench.bin")

def run_host(args, log_path, timeout=240):
    p = subprocess.run([host_bin] + args, env=env, capture_output=True, text=True, errors="replace", timeout=timeout)
    log_path.write_text("STDOUT:\\n" + p.stdout + "\\nSTDERR:\\n" + p.stderr, encoding="utf-8")
    if p.returncode != 0:
        raise SystemExit(f"Host failed (rc={{p.returncode}}) for {{args}}:\\n{{p.stderr[-1200:]}}\\n{{p.stdout[-800:]}}")
    return p.stdout

t_suite_start = time.time()

# Step 0: clock calibration
cal_json = RES / "CLOCK_CALIBRATION.json"
print("STAGE=clock_cal", file=sys.stderr, flush=True)
run_host(["--calibrate-clock", "--device", str(dev), "--warm-bin", warm_bin, "--json-out", str(cal_json)],
         LOGS_DIR / "clock_cal.log", timeout=120)
cal_data = json.loads(cal_json.read_text(encoding="utf-8"))
ns_per_tick = float(cal_data["ns_per_tick"])

# Smoke check (fail fast before running 63 cases)
print("STAGE=smoke", file=sys.stderr, flush=True)
smoke_json = RES / "SMOKE_CHECK.json"
run_host([
    "--device", str(dev), "--warm-bin", warm_bin, "--bench-bin", bench_bin,
    "--case-id", "smoke_8x8_b512", "--mode", "1", "--channels", "8", "--aivs", "8",
    "--per-channel", "200", "--payload", "512", "--stride", "4096",
    "--batch-sqes", "128", "--window", "2", "--prewarm", "1", "--warmups", "1", "--rounds", "1",
    "--trace", "0", "--ns-per-tick", f"{{ns_per_tick:.10f}}", "--json-out", str(smoke_json)
], LOGS_DIR / "smoke.log", timeout=120)

# Execute all 63 cases
all_cases = []
file_hashes = {{}}
for fn in ("sdma_warm.bin", "sdma_bench.bin", "sdma_6step_host", "sdma_6step_warm.cpp", "sdma_6step_bench.cpp", "sdma_6step_host.cpp"):
    file_hashes[f"bin/{{fn}}"] = sha256_file(BIN / fn)
file_hashes["CLOCK_CALIBRATION.json"] = sha256_file(cal_json)
file_hashes["SMOKE_CHECK.json"] = sha256_file(smoke_json)

for idx, c in enumerate(CFG["cases"]):
    cid = c["case_id"]
    print(f"STAGE=case_{{idx+1}}_{{len(CFG['cases'])}}__{{cid}}", file=sys.stderr, flush=True)
    out_j = CASES_DIR / f"{{cid}}.json"
    log_p = LOGS_DIR / f"{{cid}}.log"
    run_host([
        "--device", str(dev), "--warm-bin", warm_bin, "--bench-bin", bench_bin,
        "--case-id", cid, "--mode", str(c["mode"]),
        "--channels", str(c["channels"]), "--aivs", str(c["aivs"]),
        "--per-channel", str(c["per_channel"]), "--payload", str(c["payload"]),
        "--stride", str(c["stride"]), "--batch-sqes", str(c["batch_sqes"]),
        "--window", str(c["window"]), "--prewarm", str(c["prewarm"]),
        "--warmups", str(c["warmups"]), "--rounds", str(c["rounds"]),
        "--trace", str(c["trace"]), "--ns-per-tick", f"{{ns_per_tick:.10f}}",
        "--json-out", str(out_j),
    ], log_p, timeout=240)
    rec = json.loads(out_j.read_text(encoding="utf-8"))
    rec["step"] = c["step"]
    all_cases.append(rec)
    file_hashes[f"cases/{{cid}}.json"] = sha256_file(out_j)

post_snap = npu_snapshot(dev)
elapsed_s = time.time() - t_suite_start
hostname = subprocess.check_output(["hostname"], text=True).strip()
board = board_info(dev)

pass_count = sum(1 for r in all_cases if r.get("all_rounds_verified"))
core26_count = sum(1 for r in all_cases if r["step"] == "step4" and r.get("all_rounds_verified"))

agg = {{
    "hostname": hostname,
    "worker": CFG["target_worker"],
    "device": dev,
    "cann": env.get("ASCEND_HOME_PATH", ""),
    "tilexr_commit": CFG["tilexr_commit"],
    "board": board,
    "build_meta": CFG["build_meta"],
    "pre_npu_snapshot": pre_snap,
    "post_npu_snapshot": post_snap,
    "clock_calibration": cal_data,
    "elapsed_s": round(elapsed_s, 2),
    "total_cases": len(all_cases),
    "pass_count": pass_count,
    "core26_pass_count": core26_count,
    "cases": all_cases,
}}
all_path = RES / "ALL_6STEP_RESULTS.json"
all_path.write_text(json.dumps(agg, indent=2), encoding="utf-8")
file_hashes["ALL_6STEP_RESULTS.json"] = sha256_file(all_path)

manifest = {{
    "sealed": (pass_count == len(all_cases) == 63 and core26_count == 26),
    "results_dir": str(RES),
    "worker": CFG["target_worker"],
    "device": dev,
    "tilexr_commit": CFG["tilexr_commit"],
    "total_cases": len(all_cases),
    "pass_count": pass_count,
    "core26_pass_count": core26_count,
    "elapsed_s": round(elapsed_s, 2),
    "sha256": file_hashes,
}}
man_path = RES / "SEALED_MANIFEST.json"
man_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
man_sha = sha256_file(man_path)

# Compact stdout summary (< 45 KiB)
compact = {{
    "results_dir": str(RES),
    "hostname": hostname,
    "worker": CFG["target_worker"],
    "device": dev,
    "cann": env.get("ASCEND_HOME_PATH", ""),
    "tilexr_commit": CFG["tilexr_commit"],
    "board": board,
    "build_meta": CFG["build_meta"],
    "pre_npu_snapshot": pre_snap,
    "post_npu_snapshot": post_snap,
    "clock_calibration": {{
        "ns_per_tick": cal_data["ns_per_tick"],
        "intercept_us": cal_data["intercept_us"],
        "r2": cal_data["r2"],
        "max_abs_resid_us": cal_data["max_abs_resid_us"],
    }},
    "elapsed_s": round(elapsed_s, 2),
    "sealed": manifest["sealed"],
    "total_cases": len(all_cases),
    "pass_count": pass_count,
    "core26_pass_count": core26_count,
    "manifest_sha256": man_sha,
    "all_results_sha256": file_hashes["ALL_6STEP_RESULTS.json"],
    "binary_sha256": {{k: v for k, v in file_hashes.items() if k.startswith("bin/")}},
    "cases": [],
}}
for r in all_cases:
    s = r["summary"]
    row = {{
        "id": r["case_id"],
        "step": r["step"],
        "mode": r["mode"],
        "ch": r["channels"],
        "aiv": r["aivs"],
        "B": r["payload"],
        "stride": r["stride"],
        "pkts": r["total_pkts"],
        "q": r["batch_sqes"],
        "w": r["window"],
        "pw": r["prewarm"],
        "wu": r["warmups"],
        "rd": r["rounds"],
        "pw_ms": r["sq_prewarm_event_ms"],
        "wu_ms_med": s["warmup_total_ms"]["median"],
        "wall_us": [s["steady_wall_us"]["mean"], s["steady_wall_us"]["median"], s["steady_wall_us"]["min"], s["steady_wall_us"]["max"]],
        "issue_us": [s["issue_wall_us"]["mean"], s["issue_wall_us"]["median"], s["issue_wall_us"]["min"], s["issue_wall_us"]["max"]],
        "mpps": [s["mpps"]["mean"], s["mpps"]["median"], s["mpps"]["min"], s["mpps"]["max"], s["mpps"]["stdev"]],
        "gbps": [s["gbps"]["mean"], s["gbps"]["median"], s["gbps"]["min"], s["gbps"]["max"], s["gbps"]["stdev"]],
        "sqes_ch": r["sqes_per_ch"],
        "db_ch": r["doorbells_per_ch"],
        "ok": r["all_rounds_verified"],
    }}
    if "trace_stats" in r:
        row["trace"] = r["trace_stats"]
    compact["cases"].append(row)

print("__SDMA_6STEP_BEGIN__")
print(json.dumps(compact, ensure_ascii=True))
print("__SDMA_6STEP_END__")
if not manifest["sealed"]:
    raise SystemExit("Manifest not sealed!")
"""
        if target_worker == "worker-0":
            remote_cmd = "python3 -B -"
        else:
            remote_cmd = (
                f"ssh -p {t_port} -o BatchMode=yes -o ConnectTimeout=10 "
                f"-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null "
                f"root@{shlex.quote(t_host)} python3 -B -"
            )
        rproc = subprocess.run(
            [ssh_bin, *mw.entry_ssh_base_opts(key_file, entry["port"]), f"{entry['user']}@{entry['host']}", remote_cmd],
            input=runner_py.encode("utf-8"),
            capture_output=True,
            timeout=1200,
        )
        r_out = rproc.stdout.decode("utf-8", errors="replace")
        r_err = rproc.stderr.decode("utf-8", errors="replace")
        if rproc.returncode != 0 or "__SDMA_6STEP_BEGIN__" not in r_out:
            return _fail(
                f"6-step benchmark failed on {target_worker} dev={target_dev} (rc={rproc.returncode}).\n"
                f"STDERR:\n{r_err}\nSTDOUT:\n{r_out[-1200:]}"
            )
        body = r_out.split("__SDMA_6STEP_BEGIN__", 1)[1].split("__SDMA_6STEP_END__", 1)[0].strip()
        body = _sanitize_text(body)
        data = body.encode("utf-8")
        if len(data) > MAX_STDOUT_BYTES:
            return _fail(f"Compact JSON exceeds {MAX_STDOUT_BYTES} bytes: {len(data)}")
        sys.stdout.write(body + "\n")
        return 0
    except SystemExit as exc:
        return _fail(str(exc))
    except Exception as exc:
        return _fail(f"{type(exc).__name__}: {exc}")


if __name__ == "__main__":
    raise SystemExit(main())

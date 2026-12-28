#!/usr/bin/env python3
"""Cross-zone orchestrator: deploy DeepGEMM-Ascend commit, build and run single-card W+G+S test + profiling."""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import io
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tarfile
import tempfile

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import modelarts_workers as mw

MAX_STDOUT_BYTES = 55 * 1024
HARNESS_FILES = (
    "wgs_paced_expander.hpp", "wgs_gmm_ablation.hpp", "wgs_gmm_m256n256.hpp",
    "wgs_ep64_bench.asc", "wgs_ep64_profiled.asc", "wgs_ep64_host.cpp",
)
EXCLUDE_DIRS = {".git", "build", "dist", "__pycache__", ".pytest_cache", ".mypy_cache"}
CN_TZ = dt.timezone(dt.timedelta(hours=8))

IDLE_PROBE_SRC = r"""import json, re, subprocess
o = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, errors="replace").stdout
ol = subprocess.run(["npu-smi", "info", "-l"], capture_output=True, text=True, errors="replace").stdout
ids = [int(m.group(1)) for ln in ol.splitlines() for m in [re.search(r"NPU ID\s*:\s*(\d+)", ln)] if m]
busy = set()
hbm_mb = {}
health = {}
inp = False
cur_id = None
for ln in o.splitlines():
    if "Process id" in ln and "Process name" in ln:
        inp = True
        cur_id = None
        continue
    s = ln.strip()
    if not s.startswith("|"):
        continue
    if inp:
        if "No running processes" not in s:
            pts = [p.strip() for p in s.strip("|").split("|")]
            m = re.match(r"(\d+)", pts[0]) if pts else None
            if m:
                busy.add(int(m.group(1)))
    else:
        pts = [p.strip() for p in s.strip("|").split("|")]
        if not pts:
            continue
        m_id = re.match(r"^(\d+)$", pts[0])
        if m_id:
            cur_id = int(m_id.group(1))
            if len(pts) >= 3 and pts[2]:
                health[str(cur_id)] = pts[2]
        elif cur_id is not None and pts[0] == "" and len(pts) >= 4:
            pairs = re.findall(r"(\d+)\s*/\s*(\d+)", pts[-1])
            if pairs:
                hbm_mb[str(cur_id)] = int(pairs[-1][1])
            cur_id = None
idle = [i for i in ids if i not in busy]
healthy_idle = [i for i in idle if health.get(str(i), "OK").upper() == "OK"]
print("__IDLE_JSON__" + json.dumps({"ids": ids, "busy": sorted(busy), "idle": idle, "healthy_idle": healthy_idle, "hbm_mb": hbm_mb, "health": health}))
"""

VALID_PMU_METRICS = {
    "L2Cache", "Memory", "MemoryUB", "PipeUtilization",
    "ArithmeticUtilization", "MemoryL0", "ResourceConflictRatio",
}

COMPACT_PREFIXES = (
    "WORKER=", "BIN=", "=== WGS EP64 TEST", "WGS_POOLMAP", "WGS_VERIFY",
    "WGS_BENCH", "=== [FULL5 PROFILE", "Pool W (", "Pool G (",
    "G Bubble Causes", "SharedGMM1:", "SharedGMM2:", "GMM1 ", "GMM2 ",
    "Mte2Retire:", "FixSync:", "AIC busy:", "Idle causes", "AIC-coloc",
    "WGS_DONE", "PMU_METRIC", "PMU_WARN", "MSOPPROF_",
)

PMU_COLLECT_SRC = r"""import base64, csv, json, shlex, shutil, subprocess, sys
from pathlib import Path

cfg = json.loads(base64.b64decode(sys.argv[1]).decode("utf-8"))
tag = cfg["tag"]
bin_dir = cfg["bin_dir"]
out_root = Path(cfg["out_root"])
out_root.mkdir(parents=True, exist_ok=True)
dev = str(cfg["dev"])
c = cfg["case"]
metrics = cfg["pmu_metrics"]
run_msopprof = bool(cfg.get("run_msopprof", False))

SKIP_COLS = {
    "Model Name", "Model ID", "Stream ID", "Task ID", "Infer ID", "Context ID",
    "OP State", "Task Start Time(us)", "Task Wait Time(us)", "Block Num",
    "Mix Block Num", "Block Dim", "Mix Block Dim", "Input Shapes",
    "Input Data Types", "Input Formats", "Output Shapes", "Output Data Types",
    "Output Formats", "HF32 Eligible", "OP Type", "Device_id", "Iteration ID",
    "Op Name", "Task Type", "aicore_time(us)", "aic_total_cycles", "aiv_total_cycles",
}

def make_host_cmd(bench_modes, warmup, iters):
    return [
        f"{bin_dir}/wgs_ep64_host",
        "--bench-bin", f"{bin_dir}/wgs_ep64_bench.o",
        "--prof-bin", f"{bin_dir}/wgs_ep64_profiled.o",
        "--device", dev,
        "--tokens", "1024", "--experts", "384", "--ranks", "64", "--topk", "6", "--shared", "1",
        "--hidden", "5120", "--intermediate", "2304", "--block-slots", "76",
        "--ng", str(c["ng"]), "--nw", str(c["nw"]), "--ns", str(c["ns"]),
        "--pool-map", c["pool_map"], "--w-mode", c["w_mode"],
        "--w-l2-mode", c["w_l2_mode"], "--gmm-l2-mode", c["gmm_l2_mode"],
        "--gmm-w-reuse", c["gmm_w_reuse"], "--gmm-x-reuse", c["gmm_x_reuse"],
        "--gmm-out-reuse", c["gmm_out_reuse"], "--gmm-tile", c["gmm_tile"],
        "--gmm-opt", str(c["gmm_opt"]),
        "--w-slot-gap-us", str(c["w_slot_gap_us"]), "--w-nblock-gap-us", str(c["w_nblock_gap_us"]),
        "--profile-modes", "hot", "--bench-modes", bench_modes,
        "--warmup", str(warmup), "--iters", str(iters), "--verify", "0", "--run-prof", "0",
    ]

def fnum(v):
    if v is None:
        return None
    s = v.strip().rstrip("%")
    if not s or s.upper() in ("N/A", "NA", "NONE", "-"):
        return None
    try:
        return float(s)
    except ValueError:
        return None

def fmt_val(v):
    if abs(v) >= 1000:
        return f"{v:.1f}"
    if abs(v - round(v)) < 1e-6:
        return str(int(round(v)))
    return f"{v:.2f}"

def parse_csv_rows(csv_path):
    with open(csv_path, "r", encoding="utf-8", errors="replace", newline="") as f:
        rows = list(csv.DictReader(f))
    matched = [r for r in rows if "megamoe_pooled_wgs_bench" in (r.get("Op Name") or "")]
    if not matched:
        matched = [
            r for r in rows
            if (r.get("Task Type") or "") in ("MIX_AIC", "MIX_AIV", "AI_CORE", "AI_VECTOR_CORE")
            and "memset" not in (r.get("Op Name") or "").lower()
            and "memcpy" not in (r.get("Op Name") or "").lower()
        ]
    return matched

def summarize_rows(label_mode, rows, group):
    if not rows:
        return
    cols = []
    for k in rows[0].keys():
        if not k or k in SKIP_COLS:
            continue
        vals = []
        for r in rows:
            fv = fnum(r.get(k))
            if fv is not None:
                vals.append(fv)
            elif (r.get(k) or "").strip() not in ("", "N/A", "NA", "NONE", "-"):
                vals = []
                break
        if vals:
            cols.append(f"{k}={fmt_val(sum(vals) / len(vals))}")
    tt = (rows[0].get("Task Type") or "?").strip()
    print(f"PMU_METRIC case={tag} group={group} mode={label_mode} task={tt} n={len(rows)} " + " ".join(cols))

def run_msprof_group(group):
    mdir = out_root / f"{tag}_{group}"
    if mdir.exists():
        shutil.rmtree(mdir, ignore_errors=True)
    mdir.mkdir(parents=True, exist_ok=True)
    log_path = out_root / f"{tag}_{group}.log"
    cmd = [
        "msprof",
        f"--output={mdir}",
        "--task-time=on", "--ai-core=on", "--aic-mode=task-based",
        f"--aic-metrics={group}", "--ascendcl=on",
        f"--application={shlex.join(make_host_cmd('both', 1, 2))}",
    ]
    try:
        with open(log_path, "wb") as lf:
            p = subprocess.run(cmd, stdout=lf, stderr=subprocess.STDOUT, timeout=60)
        rc = p.returncode
    except subprocess.TimeoutExpired:
        print(f"PMU_WARN case={tag} group={group} rc=TIMEOUT")
        return
    csvs = sorted(mdir.rglob("op_summary_*.csv"))
    if not csvs:
        exp_targets = [mdir] + sorted(d for d in mdir.iterdir() if d.is_dir() and d.name.startswith("PROF_"))
        for et in exp_targets:
            try:
                with open(log_path, "ab") as lf:
                    subprocess.run(["msprof", "--export=on", f"--output={et}"], stdout=lf, stderr=subprocess.STDOUT, timeout=45)
            except subprocess.TimeoutExpired:
                pass
            csvs = sorted(mdir.rglob("op_summary_*.csv"))
            if csvs:
                break
    if not csvs:
        tail = log_path.read_text(encoding="utf-8", errors="replace").strip().replace("\n", " | ")[-240:]
        print(f"PMU_WARN case={tag} group={group} rc={rc} no_csv tail={tail}")
        return
    rows = parse_csv_rows(csvs[-1])
    if not rows:
        tail = log_path.read_text(encoding="utf-8", errors="replace").strip().replace("\n", " | ")[-240:]
        print(f"PMU_WARN case={tag} group={group} rc={rc} no_rows csv={csvs[-1].name} tail={tail}")
        return
    if len(rows) == 6:
        summarize_rows("HotL2", rows[1:3], group)
        summarize_rows("ColdL2", rows[4:6], group)
    else:
        summarize_rows("ALL", rows, group)

AIV_MEAN_MAX_COLS = (
    "aiv_time(us)", "aiv_read_hit_rate(%)", "aiv_write_hit_rate(%)",
    "aiv_gm_to_ub_bw(GB/s)", "aiv_ub_to_gm_bw(GB/s)",
    "aiv_main_mem_read_bw(GB/s)", "aiv_main_mem_write_bw(GB/s)",
    "aiv_mte2_time(us)", "aiv_mte2_ratio", "aiv_mte2_active_bw(GB/s)",
    "aiv_mte3_time(us)", "aiv_mte3_ratio", "aiv_mte3_active_bw(GB/s)",
)
AIV_SUM_COLS = (
    "aiv_read_close_hit", "aiv_read_close_miss", "aiv_read_close_victim",
    "aiv_read_far_hit", "aiv_read_far_miss", "aiv_read_far_victim",
    "aiv_write_close_hit", "aiv_write_close_miss", "aiv_write_close_victim",
    "aiv_write_far_hit", "aiv_write_far_miss", "aiv_write_far_victim",
)
AIC_MEAN_COLS = (
    "aic_time(us)", "aic_read_hit_rate(%)", "aic_write_hit_rate(%)",
    "aic_main_mem_read_bw(GB/s)", "aic_main_mem_write_bw(GB/s)",
    "aic_l1_read_bw(GB/s)", "aic_l1_write_bw(GB/s)",
    "aic_cube_time(us)", "aic_cube_ratio",
    "aic_mte1_time(us)", "aic_mte1_ratio",
    "aic_mte2_time(us)", "aic_mte2_ratio", "aic_mte2_active_bw(GB/s)",
    "aic_fixpipe_time(us)", "aic_fixpipe_ratio",
)
AIC_SUM_COLS = (
    "aic_read_close_hit", "aic_read_close_miss", "aic_read_close_victim",
    "aic_read_far_hit", "aic_read_far_miss", "aic_read_far_victim",
    "aic_write_close_hit", "aic_write_close_miss", "aic_write_close_victim",
)

def summarize_msopprof_csv(fp):
    with open(fp, "r", encoding="utf-8", errors="replace", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return
    aiv_rows = [r for r in rows if (fnum(r.get("aiv_total_cycles")) or 0.0) > 50000.0]
    if aiv_rows:
        parts = []
        for col in AIV_MEAN_MAX_COLS:
            vals = [x for r in aiv_rows if (x := fnum(r.get(col))) is not None]
            if vals:
                parts.append(f"{col}={fmt_val(sum(vals)/len(vals))}(max={fmt_val(max(vals))})")
        for col in AIV_SUM_COLS:
            vals = [x for r in aiv_rows if (x := fnum(r.get(col))) is not None]
            if vals:
                parts.append(f"{col}_sum={fmt_val(sum(vals))}")
        if parts:
            print(f"MSOPPROF_AIV case={tag} file={fp.name} n={len(aiv_rows)} " + " ".join(parts))
    if int(c["ng"]) == 32:
        w_aics = set(range(0, 8)) | set(range(16, 24))
        z_aics = set(range(8, 16)) | set(range(24, 31))
        for gname, gset in (("1AIV_W", w_aics), ("0AIV", z_aics)):
            grows = []
            for r in rows:
                if (fnum(r.get("aic_total_cycles")) or 0.0) <= 50000.0:
                    continue
                bid_f = fnum(r.get("block_id"))
                if bid_f is not None and int(bid_f) in gset:
                    grows.append(r)
            if not grows:
                continue
            parts = []
            for col in AIC_MEAN_COLS:
                vals = [x for r in grows if (x := fnum(r.get(col))) is not None]
                if vals:
                    parts.append(f"{col}={fmt_val(sum(vals)/len(vals))}")
            for col in AIC_SUM_COLS:
                vals = [x for r in grows if (x := fnum(r.get(col))) is not None]
                if vals:
                    parts.append(f"{col}_sum={fmt_val(sum(vals))}")
            if parts:
                print(f"MSOPPROF_AIC case={tag} file={fp.name} grp={gname} n={len(grows)} " + " ".join(parts))

for m in metrics:
    run_msprof_group(m)

if run_msopprof:
    opdir = out_root / f"{tag}_msopprof"
    if opdir.exists():
        shutil.rmtree(opdir, ignore_errors=True)
    opdir.mkdir(parents=True, exist_ok=True)
    oplog = out_root / f"{tag}_msopprof.log"
    op_cmd = [
        "msprof", "op", "--replay-mode=application",
        "--aic-metrics=L2Cache,Memory,PipeUtilization",
        "--warm-up=0", "--launch-skip-before-match=0", "--launch-count=1",
        f"--output={opdir}",
        *make_host_cmd("hot", 0, 1),
    ]
    try:
        with open(oplog, "wb") as lf:
            p = subprocess.run(op_cmd, stdout=lf, stderr=subprocess.STDOUT, timeout=120)
        rc = p.returncode
    except subprocess.TimeoutExpired:
        print(f"MSOPPROF_WARN case={tag} rc=TIMEOUT")
        raise SystemExit(0)
    targets = {"L2Cache.csv", "Memory.csv", "PipeUtilization.csv"}
    csvs = sorted(x for x in opdir.rglob("*.csv") if x.name in targets)
    if not csvs:
        tail = oplog.read_text(encoding="utf-8", errors="replace").strip().replace("\n", " | ")[-240:]
        print(f"MSOPPROF_WARN case={tag} rc={rc} no_csv tail={tail}")
    else:
        for cp in csvs:
            summarize_msopprof_csv(cp)
"""


def _sanitize_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(ch for ch in text if ch in ("\n", "\t") or ord(ch) >= 0x20)


def _fail(msg: str) -> int:
    clean = _sanitize_text(msg)
    data = clean.encode("utf-8", errors="replace")
    if len(data) > 2500:
        clean = data[-2400:].decode("utf-8", errors="ignore")
        clean = "...(tail)\n" + clean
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
        raise RuntimeError(f"git {' '.join(argv[:3])} failed (rc={proc.returncode}): {proc.stderr.strip()[-400:]}")
    return proc.stdout.strip()


def prepare_repo_bare(repo_url: str, repo_branch: str, repo_commit: str) -> Path:
    cache_root = Path.cwd() / "repo_cache"
    cache_root.mkdir(parents=True, exist_ok=True)
    bare_dir = cache_root / "DeepGEMM-Ascend.git"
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


def _upload_tarball_to_worker0(ssh_bin: str, entry: dict, key_file: Path, archive: Path,
                               remote_dir: str, user: str, timeout: int = 240,
                               replace_dir: bool = True) -> None:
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


def stream_git_archive_to_worker0(ssh_bin: str, entry: dict, key_file: Path, bare_dir: Path,
                                  repo_commit: str, remote_dir: str, user: str, timeout: int = 240) -> None:
    with tempfile.TemporaryDirectory(prefix="wgs-arc-") as tmp:
        archive = Path(tmp) / "repo.tar.gz"
        _run_git(["archive", "--format=tar.gz", "-o", str(archive), repo_commit], bare_dir, timeout=180)
        _upload_tarball_to_worker0(
            ssh_bin, entry, key_file, archive, remote_dir, user,
            timeout=timeout, replace_dir=True,
        )


def stream_dir_to_worker0(ssh_bin: str, entry: dict, key_file: Path, local_dir: Path, remote_dir: str,
                          user: str, files_only: tuple[str, ...] | None = None, timeout: int = 240) -> None:
    def tar_filter(ti: tarfile.TarInfo) -> tarfile.TarInfo | None:
        if any(part in EXCLUDE_DIRS for part in Path(ti.name).parts):
            return None
        return ti

    with tempfile.TemporaryDirectory(prefix="wgs-tar-") as tmp:
        archive = Path(tmp) / "bundle.tar.gz"
        with tarfile.open(archive, "w:gz") as tf:
            if files_only is not None:
                for name in files_only:
                    fp = local_dir / name
                    if not fp.is_file():
                        raise FileNotFoundError(f"Missing harness file: {fp}")
                    tf.add(str(fp), arcname=name)
            else:
                for child in sorted(local_dir.iterdir()):
                    if child.name in EXCLUDE_DIRS:
                        continue
                    tf.add(str(child), arcname=child.name, filter=tar_filter)
        _upload_tarball_to_worker0(
            ssh_bin, entry, key_file, archive, remote_dir, user,
            timeout=timeout, replace_dir=(files_only is None),
        )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    cli = parser.parse_args()

    try:
        params = json.loads(Path(cli.args_file).read_text(encoding="utf-8"))
        parsed = params["parsed"]
        repo_url = str(params["repo_url"])
        repo_branch = str(params.get("repo_branch", "codex/megamoe-pooled-dev"))
        repo_commit = str(params["repo_commit"])
        if not re.fullmatch(r"[0-9a-f]{40}", repo_commit):
            return _fail(f"Invalid repo_commit: {repo_commit}")
        ws_user = mw.validate_safe_token(str(params.get("workspace_user", "linzhen")), "workspace user")
        namespace = mw.validate_safe_token(str(params.get("namespace", "tilexr")), "namespace")
        valid_pms = {"paired", "1to1-split", "1to1-8w8s-dombal", "1to1-8w8s-sub01", "1to1-interleave"}
        valid_prof_modes = {"both", "cold", "hot"}
        valid_w_modes = {"legacy", "resident6"}
        valid_w_l2_modes = {"default", "both_bypass", "no_bypass_fv", "no_bypass_lv", "r_bypass_w_lv"}
        valid_gmm_l2_modes = {"normal", "all_bypass", "w_bypass", "normal_lv", "normal_fv"}
        valid_gmm_w_reuses = {"none", "same_expert", "same_tile0", "same_shared", "same_routed0"}
        valid_gmm_x_reuses = {"none", "same_x0"}
        valid_gmm_out_reuses = {"none", "same_out0"}
        valid_gmm_tiles = {"m128n512", "m256n256"}
        raw_cases = params.get("cases")
        cases: list[dict] = []
        if raw_cases is not None:
            for rc in raw_cases:
                pm = str(rc["pool_map"])
                ng = int(rc.get("ng", 32))
                nw = int(rc.get("nw", 16))
                ns = int(rc.get("ns", 16))
                opt = int(rc.get("gmm_opt", 737))
                pmod = str(rc.get("profile_modes", "both"))
                w_mode = str(rc.get("w_mode", "legacy"))
                w_l2_mode = str(rc.get("w_l2_mode", "default"))
                gmm_l2_mode = str(rc.get("gmm_l2_mode", "normal"))
                gmm_w_reuse = str(rc.get("gmm_w_reuse", "none"))
                gmm_x_reuse = str(rc.get("gmm_x_reuse", "none"))
                gmm_out_reuse = str(rc.get("gmm_out_reuse", "none"))
                verify = int(rc.get("verify", 1))
                gmm_tile = str(rc.get("gmm_tile", "m128n512"))
                w_slot_gap_us = int(rc.get("w_slot_gap_us", 0))
                w_nblock_gap_us = int(rc.get("w_nblock_gap_us", 0))
                if pm not in valid_pms:
                    return _fail(f"Invalid pool_map in case: {pm!r}")
                if pmod not in valid_prof_modes:
                    return _fail(f"Invalid profile_modes in case: {pmod!r}")
                if w_mode not in valid_w_modes:
                    return _fail(f"Invalid w_mode in case: {w_mode!r}")
                if w_l2_mode not in valid_w_l2_modes:
                    return _fail(f"Invalid w_l2_mode in case: {w_l2_mode!r}")
                if gmm_l2_mode not in valid_gmm_l2_modes:
                    return _fail(f"Invalid gmm_l2_mode in case: {gmm_l2_mode!r}")
                if gmm_w_reuse not in valid_gmm_w_reuses:
                    return _fail(f"Invalid gmm_w_reuse in case: {gmm_w_reuse!r}")
                if gmm_x_reuse not in valid_gmm_x_reuses:
                    return _fail(f"Invalid gmm_x_reuse in case: {gmm_x_reuse!r}")
                if gmm_out_reuse not in valid_gmm_out_reuses:
                    return _fail(f"Invalid gmm_out_reuse in case: {gmm_out_reuse!r}")
                if verify not in (0, 1):
                    return _fail(f"Invalid verify in case: {verify!r}")
                if gmm_tile not in valid_gmm_tiles:
                    return _fail(f"Invalid gmm_tile in case: {gmm_tile!r}")
                if not (0 <= ng <= 32 and 0 <= nw <= 32 and 0 <= ns <= 16 and (ng + nw + ns) > 0):
                    return _fail(f"Invalid pool sizes in case: ng={ng}, nw={nw}, ns={ns}")
                if not (0 <= w_slot_gap_us <= 255 and 0 <= w_nblock_gap_us <= 255 and 0 <= opt < 65536):
                    return _fail(f"Invalid gap/opt in case: opt={opt}, sg={w_slot_gap_us}, ng={w_nblock_gap_us}")
                cases.append({
                    "pool_map": pm, "ng": ng, "nw": nw, "ns": ns, "gmm_opt": opt,
                    "profile_modes": pmod, "w_mode": w_mode, "w_l2_mode": w_l2_mode,
                    "gmm_l2_mode": gmm_l2_mode, "gmm_w_reuse": gmm_w_reuse,
                    "gmm_x_reuse": gmm_x_reuse, "gmm_out_reuse": gmm_out_reuse,
                    "verify": verify, "gmm_tile": gmm_tile,
                    "w_slot_gap_us": w_slot_gap_us, "w_nblock_gap_us": w_nblock_gap_us,
                })
            if not cases:
                return _fail("Empty cases list")
        else:
            gmm_opts = [int(x) for x in params.get("gmm_opts", [737, 513])]
            raw_pms = params.get("pool_maps")
            if raw_pms is not None:
                pool_maps = [str(x) for x in raw_pms]
            else:
                pool_maps = [str(params.get("pool_map", "paired"))]
            if not pool_maps or any(pm not in valid_pms for pm in pool_maps):
                return _fail(f"Invalid pool_maps: {pool_maps!r} (expected subset of {sorted(valid_pms)})")
            nw = int(params.get("nw", 16))
            ng = int(params.get("ng", 32))
            ns = int(params.get("ns", 16))
            pmod = str(params.get("profile_modes", "both"))
            w_mode = str(params.get("w_mode", "legacy"))
            w_l2_mode = str(params.get("w_l2_mode", "default"))
            gmm_l2_mode = str(params.get("gmm_l2_mode", "normal"))
            gmm_w_reuse = str(params.get("gmm_w_reuse", "none"))
            gmm_x_reuse = str(params.get("gmm_x_reuse", "none"))
            gmm_out_reuse = str(params.get("gmm_out_reuse", "none"))
            verify = int(params.get("verify", 1))
            gmm_tile = str(params.get("gmm_tile", "m128n512"))
            if pmod not in valid_prof_modes:
                return _fail(f"Invalid profile_modes: {pmod!r}")
            if w_mode not in valid_w_modes:
                return _fail(f"Invalid w_mode: {w_mode!r}")
            if w_l2_mode not in valid_w_l2_modes:
                return _fail(f"Invalid w_l2_mode: {w_l2_mode!r}")
            if gmm_l2_mode not in valid_gmm_l2_modes:
                return _fail(f"Invalid gmm_l2_mode: {gmm_l2_mode!r}")
            if gmm_w_reuse not in valid_gmm_w_reuses:
                return _fail(f"Invalid gmm_w_reuse: {gmm_w_reuse!r}")
            if gmm_x_reuse not in valid_gmm_x_reuses:
                return _fail(f"Invalid gmm_x_reuse: {gmm_x_reuse!r}")
            if gmm_out_reuse not in valid_gmm_out_reuses:
                return _fail(f"Invalid gmm_out_reuse: {gmm_out_reuse!r}")
            if verify not in (0, 1):
                return _fail(f"Invalid verify: {verify!r}")
            if gmm_tile not in valid_gmm_tiles:
                return _fail(f"Invalid gmm_tile: {gmm_tile!r}")
            if not (0 <= ng <= 32 and 0 <= nw <= 32 and 0 <= ns <= 16 and (ng + nw + ns) > 0):
                return _fail(f"Invalid pool sizes: ng={ng}, nw={nw}, ns={ns}")
            for pm in pool_maps:
                for opt in gmm_opts:
                    cases.append({
                        "pool_map": pm, "ng": ng, "nw": nw, "ns": ns, "gmm_opt": opt,
                        "profile_modes": pmod, "w_mode": w_mode, "w_l2_mode": w_l2_mode,
                        "gmm_l2_mode": gmm_l2_mode, "gmm_w_reuse": gmm_w_reuse,
                        "gmm_x_reuse": gmm_x_reuse, "gmm_out_reuse": gmm_out_reuse,
                        "verify": verify, "gmm_tile": gmm_tile,
                        "w_slot_gap_us": 0, "w_nblock_gap_us": 0,
                    })
        report_tag = mw.validate_safe_token(str(params.get("report_tag", "wgs_ep64")), "report tag")
        skip_repo_upload = bool(params.get("skip_repo_upload", False))
        rebuild_kernels = bool(params.get("rebuild_kernels", False))
        raw_pmu = params.get("pmu_metrics", [])
        if not isinstance(raw_pmu, list):
            return _fail("pmu_metrics must be a list")
        pmu_metrics = [str(m) for m in raw_pmu]
        if any(m not in VALID_PMU_METRICS for m in pmu_metrics):
            return _fail(f"Invalid pmu_metrics: {pmu_metrics!r}")
        raw_opprof = params.get("msopprof_cases", [])
        if not isinstance(raw_opprof, list):
            return _fail("msopprof_cases must be a list")
        msopprof_cases = {int(x) for x in raw_opprof}
        compact_stdout = bool(params.get("compact_stdout", False))
        entry = parsed["entry"]
        key_file = mw.resolve_key_file(parsed, None, None)
        ssh_bin = mw.find_openssh_tool("ssh") or "ssh"

        # Step A: green-local bare clone (avoids Windows MAX_PATH on long doc filenames)
        bare_dir = None if skip_repo_upload else prepare_repo_bare(repo_url, repo_branch, repo_commit)

        # Step B1: probe worker-0 NFS mount & job metadata and create single-worker hybrid workspace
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
installs_dir = f"{{user_root}}/installs"
runs_root = f"{{user_root}}/runs"
os.makedirs(repos_dir, exist_ok=True)
os.makedirs(installs_dir, exist_ok=True)
os.makedirs(runs_root, exist_ok=True)
ts_str = dt.datetime.fromtimestamp(st_epoch if st_epoch is not None else int(time.time()), tz=cn).strftime("%Y%m%d_%H%M%S")
run_dir_name = f"{{ts_str}}_{{job_name}}"
if st_epoch is None:
    existing = sorted(d for d in os.listdir(runs_root) if d.endswith("_" + job_name) and os.path.isdir(os.path.join(runs_root, d)))
    if existing:
        run_dir_name = existing[-1]
run_dir = f"{{runs_root}}/{{run_dir_name}}"
results_dir = f"{{run_dir}}/nodes/worker-0/results"
logs_dir = f"{{run_dir}}/nodes/worker-0/logs"
os.makedirs(f"{{run_dir}}/summary", exist_ok=True)
os.makedirs(results_dir, exist_ok=True)
os.makedirs(logs_dir, exist_ok=True)
tmp_link = f"{{runs_root}}/latest.tmp.{{os.getpid()}}"
if os.path.lexists(tmp_link):
    os.unlink(tmp_link)
os.symlink(run_dir_name, tmp_link)
os.replace(tmp_link, f"{{runs_root}}/latest")
local_root = f"/tmp/{{ns}}/{{user}}/{{job_name}}"
for sub in ("build/wgs_prof", "pycache", "jit_cache", "runtime_logs", "pkg_unpack"):
    os.makedirs(f"{{local_root}}/{{sub}}", exist_ok=True)
print("__MA_JSON__" + json.dumps({{
    "nfs": nfs, "job_name": job_name, "repo_dest": f"{{repos_dir}}/DeepGEMM-Ascend",
    "run_dir": run_dir, "results_dir": results_dir, "logs_dir": logs_dir,
    "local_root": local_root, "build_dir": f"{{local_root}}/build/wgs_prof",
}}))
"""
        paths = mw.run_entry_python(entry, key_file, init_py, timeout=60, ssh_bin=ssh_bin)

        # Step B2: upload DeepGEMM-Ascend (unless already deployed and present) & standalone WGS harness
        if bare_dir is None:
            chk_q = shlex.quote(f"{paths['repo_dest']}/deep_gemm/include/deep_gemm/megamoe_pooled/common.hpp")
            chk_p = subprocess.run(
                [ssh_bin, *mw.entry_ssh_base_opts(key_file, entry["port"]), f"{entry['user']}@{entry['host']}",
                 f"test -f {chk_q} && echo __REPO_OK__ || echo __REPO_MISSING__"],
                capture_output=True, timeout=30,
            )
            if b"__REPO_OK__" not in chk_p.stdout:
                bare_dir = prepare_repo_bare(repo_url, repo_branch, repo_commit)
        if bare_dir is not None:
            stream_git_archive_to_worker0(ssh_bin, entry, key_file, bare_dir, repo_commit, paths["repo_dest"], ws_user, timeout=240)
        stream_dir_to_worker0(ssh_bin, entry, key_file, SCRIPT_DIR, paths["build_dir"], ws_user,
                              files_only=HARNESS_FILES, timeout=60)

        # Step C1: CPU-only build on worker-0 + atomic stage to shared SFS Turbo + local idle check
        repo_q = shlex.quote(paths["repo_dest"])
        build_q = shlex.quote(paths["build_dir"])
        run_dir_q = shlex.quote(paths["run_dir"])
        bin_dir = f"{paths['run_dir']}/bin"
        bin_q = shlex.quote(bin_dir)
        local_q = shlex.quote(paths["local_root"])
        build_bash = f"""set -euo pipefail
REPO={repo_q}
BUILD={build_q}
BIN={bin_q}
LOCAL={local_q}
export ASCEND_CACHE_PATH="$LOCAL/jit_cache"
export PYTHONPYCACHEPREFIX="$LOCAL/pycache"
source /usr/local/Ascend/cann/set_env.sh >/dev/null 2>&1

test -f "$REPO/deep_gemm/include/deep_gemm/megamoe_pooled/common.hpp"

if [ "{1 if rebuild_kernels else 0}" = "1" ] || [ ! -f "$BUILD/wgs_ep64_bench.o" ]; then
  echo "STAGE=compile_bench" >&2
  CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts "$ASCEND_HOME_PATH/bin/bisheng" \
    -O2 --npu-arch=dav-3510 --cce-aicore-only \
    -mllvm -enable-hiipu-vf-loop-unroll \
    -mllvm -cce-aicore-dcpreload-args=false \
    -Wno-deprecated-declarations -std=c++20 \
    -I"$BUILD" -I"$REPO/deep_gemm/include" -I"$REPO/tests/megamoe_pooled" \
    -I"$ASCEND_HOME_PATH/aarch64-linux/asc/include/adv_api" \
    -c "$BUILD/wgs_ep64_bench.asc" -o "$BUILD/wgs_ep64_bench.rel.o"
  "$ASCEND_HOME_PATH/bin/ld.lld" -m aicorelinux -Ttext 0 --no-mmap-output-file \
    "$BUILD/wgs_ep64_bench.rel.o" -o "$BUILD/wgs_ep64_bench.o"
else
  echo "STAGE=reuse_bench_o" >&2
fi

if [ "{1 if rebuild_kernels else 0}" = "1" ] || [ ! -f "$BUILD/wgs_ep64_profiled.o" ]; then
  echo "STAGE=compile_profiled" >&2
  CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts "$ASCEND_HOME_PATH/bin/bisheng" \
    -O2 --npu-arch=dav-3510 --cce-aicore-only \
    -mllvm -enable-hiipu-vf-loop-unroll \
    -mllvm -cce-aicore-dcpreload-args=false \
    -Wno-deprecated-declarations -std=c++20 \
    -I"$BUILD" -I"$REPO/deep_gemm/include" -I"$REPO/tests/megamoe_pooled" \
    -I"$ASCEND_HOME_PATH/aarch64-linux/asc/include/adv_api" \
    -c "$BUILD/wgs_ep64_profiled.asc" -o "$BUILD/wgs_ep64_profiled.rel.o"
  "$ASCEND_HOME_PATH/bin/ld.lld" -m aicorelinux -Ttext 0 --no-mmap-output-file \
    "$BUILD/wgs_ep64_profiled.rel.o" -o "$BUILD/wgs_ep64_profiled.o"
else
  echo "STAGE=reuse_profiled_o" >&2
fi

echo "STAGE=compile_host" >&2
g++ -std=c++20 -O2 -Wall -Wextra -Werror \
  -I"$BUILD" -I"$REPO/deep_gemm/include" -I"$REPO/tests/megamoe_pooled" -I"$ASCEND_HOME_PATH/include" \
  "$BUILD/wgs_ep64_host.cpp" \
  -L"$ASCEND_HOME_PATH/lib64" -lascendcl -Wl,-rpath,"$ASCEND_HOME_PATH/lib64" \
  -o "$BUILD/wgs_ep64_host"

mkdir -p "$BIN"
for f in wgs_ep64_bench.o wgs_ep64_profiled.o wgs_ep64_host; do
  cp -f "$BUILD/$f" "$BIN/$f.tmp.$$"
  mv -f "$BIN/$f.tmp.$$" "$BIN/$f"
done

echo "__WGS_BUILD_OK__"
"""
        bproc = subprocess.run(
            [ssh_bin, *mw.entry_ssh_base_opts(key_file, entry["port"]), f"{entry['user']}@{entry['host']}", "bash -s"],
            input=build_bash.encode("utf-8"),
            capture_output=True,
            timeout=240,
        )
        b_out = bproc.stdout.decode("utf-8", errors="replace")
        b_err = bproc.stderr.decode("utf-8", errors="replace")
        if bproc.returncode != 0 or "__WGS_BUILD_OK__" not in b_out:
            return _fail(f"Remote build failed (rc={bproc.returncode}).\nSTDERR:\n{b_err}\nSTDOUT:\n{b_out[-1200:]}")

        # Step C2: target worker & idle NPU selection (prefer 8/8 idle worker, lowest index)
        scan_parsed = dict(parsed)
        scan_parsed.setdefault("workers", [])
        idle_b64 = base64.b64encode(IDLE_PROBE_SRC.encode("utf-8")).decode("ascii")
        idle_cmd = f"python3 -c \"import base64; exec(base64.b64decode('{idle_b64}').decode())\""
        scan_res = mw.run_remote(
            scan_parsed, key_file, (30000, 30250), 31000,
            exec_cmd=idle_cmd, selected_workers=None, timeout=90,
        )
        candidates = []
        worker_summaries = []
        for winfo in scan_res.get("workers", []):
            wname = str(winfo.get("name", "?"))
            wok = bool(winfo.get("ok"))
            wrc = winfo.get("exit_code")
            idle_devs: list[int] = []
            healthy_idle: list[int] = []
            busy_devs: list[int] = []
            for ln in str(winfo.get("stdout", "")).splitlines():
                if ln.startswith("__IDLE_JSON__"):
                    d = json.loads(ln.removeprefix("__IDLE_JSON__"))
                    busy_devs = [int(x) for x in d.get("busy", [])]
                    idle_devs = [int(x) for x in d.get("idle", [])]
                    healthy_idle = [int(x) for x in d.get("healthy_idle", idle_devs)]
            worker_summaries.append(f"{wname}: ok={wok} rc={wrc} idle={idle_devs} healthy={healthy_idle} busy={busy_devs}")
            if wok and idle_devs and winfo.get("ssh_target") and winfo.get("ssh_port"):
                idx_num = int(wname.split("-")[1]) if "-" in wname and wname.split("-")[1].isdigit() else 999
                chosen_dev = healthy_idle[0] if healthy_idle else idle_devs[0]
                candidates.append((-len(healthy_idle), -len(idle_devs), idx_num, wname, str(chosen_dev), str(winfo["ssh_target"]), int(winfo["ssh_port"])))
        if not candidates:
            return _fail("ERROR: No idle NPU found across workers:\n" + "\n".join(worker_summaries))
        candidates.sort()
        _, _, _, target_worker, target_dev, t_host, t_port = candidates[0]
        target_ssh = None if target_worker == "worker-0" else (t_host, t_port)

        # Step C3: execute all cases on target_worker and collect report
        pmu_b64 = base64.b64encode(PMU_COLLECT_SRC.encode("utf-8")).decode("ascii")
        case_cmds = []
        for idx, c in enumerate(cases):
            tag = (
                f"{c['pool_map']}_{c['w_mode']}_{c['w_l2_mode']}_{c['gmm_l2_mode']}_{c['gmm_w_reuse']}_{c['gmm_x_reuse']}_{c['gmm_out_reuse']}_{c['gmm_tile']}_g{c['ng']}w{c['nw']}s{c['ns']}"
                f"_opt{c['gmm_opt']}_sg{c['w_slot_gap_us']}_ng{c['w_nblock_gap_us']}"
            )
            cmd_block = (
                f'echo "STAGE=run_{idx}_{tag}" >&2\n'
                f'"$BIN/wgs_ep64_host" \\\n'
                f'  --bench-bin "$BIN/wgs_ep64_bench.o" \\\n'
                f'  --prof-bin "$BIN/wgs_ep64_profiled.o" \\\n'
                f'  --device "$TARGET_DEV" \\\n'
                f'  --tokens 1024 --experts 384 --ranks 64 --topk 6 --shared 1 \\\n'
                f'  --hidden 5120 --intermediate 2304 --block-slots 76 \\\n'
                f'  --ng {c["ng"]} --nw {c["nw"]} --ns {c["ns"]} \\\n'
                f'  --pool-map {shlex.quote(c["pool_map"])} --w-mode {shlex.quote(c["w_mode"])} --w-l2-mode {shlex.quote(c["w_l2_mode"])} --gmm-l2-mode {shlex.quote(c["gmm_l2_mode"])} --gmm-w-reuse {shlex.quote(c["gmm_w_reuse"])} --gmm-x-reuse {shlex.quote(c["gmm_x_reuse"])} --gmm-out-reuse {shlex.quote(c["gmm_out_reuse"])} --gmm-tile {shlex.quote(c["gmm_tile"])} --gmm-opt {c["gmm_opt"]} \\\n'
                f'  --w-slot-gap-us {c["w_slot_gap_us"]} --w-nblock-gap-us {c["w_nblock_gap_us"]} \\\n'
                f'  --profile-modes {shlex.quote(c["profile_modes"])} \\\n'
                f'  --warmup 10 --iters 30 --verify {c["verify"]} \\\n'
                f'  --profile-dir "$RESULTS" >> "$REPORT"'
            )
            if pmu_metrics or (idx in msopprof_cases):
                pmu_cfg_json = json.dumps({
                    "tag": f"c{idx}",
                    "bin_dir": bin_dir,
                    "out_root": f"{paths['local_root']}/pmu",
                    "dev": "__DEV_PLACEHOLDER__",
                    "case": c,
                    "pmu_metrics": pmu_metrics,
                    "run_msopprof": (idx in msopprof_cases),
                })
                pmu_cfg_b64 = base64.b64encode(pmu_cfg_json.encode("utf-8")).decode("ascii")
                cmd_block += (
                    f'\necho "STAGE=pmu_{idx}_{tag}" >&2\n'
                    f'PMU_CFG=$(python3 -c "import base64,json,sys; d=json.loads(base64.b64decode(\'{pmu_cfg_b64}\').decode()); d[\'dev\']=int(sys.argv[1]); print(base64.b64encode(json.dumps(d).encode()).decode())" "$TARGET_DEV")\n'
                    f'python3 -c "import base64; exec(base64.b64decode(\'{pmu_b64}\').decode())" "$PMU_CFG" >> "$REPORT"'
                )
            case_cmds.append(cmd_block)
        cases_bash = "\n".join(case_cmds)
        res_dir = f"{paths['run_dir']}/nodes/{target_worker}/results"
        res_q = shlex.quote(res_dir)
        target_worker_q = shlex.quote(target_worker)
        target_dev_q = shlex.quote(target_dev)
        short_sha = repo_commit[:7]
        run_bash = f"""set -euo pipefail
BIN={bin_q}
RUN_DIR={run_dir_q}
RESULTS={res_q}
LOCAL={local_q}
TARGET_WORKER={target_worker_q}
TARGET_DEV={target_dev_q}
mkdir -p "$RESULTS" "$LOCAL/jit_cache" "$LOCAL/pycache" "$LOCAL/pmu"
ls "$BIN" >/dev/null
export ASCEND_CACHE_PATH="$LOCAL/jit_cache"
export PYTHONPYCACHEPREFIX="$LOCAL/pycache"
source /usr/local/Ascend/cann/set_env.sh >/dev/null 2>&1

python3 -c "import base64, json, sys; exec(base64.b64decode('{idle_b64}').decode())" | python3 -c "import json, sys; dev=int(sys.argv[1]); lines=[ln for ln in sys.stdin if ln.startswith('__IDLE_JSON__')]; d=json.loads(lines[-1].removeprefix('__IDLE_JSON__')) if lines else {{}}; ids=d.get('ids', []); busy=d.get('busy', []); sys.exit(0 if (dev in ids and dev not in busy) else f'ERROR: Selected NPU {{dev}} is no longer idle: {{d}}')" "$TARGET_DEV"
BOARD_STR=$( (npu-smi info -t board -i "$TARGET_DEV" 2>&1 || true) | grep -E "NPU Name|Chip Version|Firmware Version" | sed 's/^[[:space:]]*//; s/[[:space:]]*:[[:space:]]*/=/' | tr '\\n' ' ' | sed 's/ $//' || true )

REPORT="$RESULTS/{report_tag}_{short_sha}_report.txt"
: > "$REPORT"
echo "WORKER=$TARGET_WORKER HOST=$(hostname) DEVICE=$TARGET_DEV BOARD=[$BOARD_STR] CANN=$ASCEND_HOME_PATH COMMIT={repo_commit} CASES={len(cases)}" >> "$REPORT"
echo "BIN=$BIN RESULTS=$RESULTS LOCAL_PMU=$LOCAL/pmu" >> "$REPORT"

echo "STAGE=run_tests" >&2
{cases_bash}

echo "=== SAVED ARTIFACTS ===" >> "$REPORT"
ls -lh "$RESULTS" >> "$REPORT"
echo "__WGS_BEGIN__"
cat "$REPORT"
echo "__WGS_END__"
"""
        if target_ssh is None:
            remote_cmd = "bash -s"
        else:
            t_host, t_port = target_ssh
            remote_cmd = (
                f"ssh -p {t_port} -o BatchMode=yes -o ConnectTimeout=10 "
                f"-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null "
                f"root@{shlex.quote(t_host)} bash -s"
            )
        proc = subprocess.run(
            [ssh_bin, *mw.entry_ssh_base_opts(key_file, entry["port"]), f"{entry['user']}@{entry['host']}", remote_cmd],
            input=run_bash.encode("utf-8"),
            capture_output=True,
            timeout=1080 if (pmu_metrics or msopprof_cases) else 700,
        )
        stdout_txt = proc.stdout.decode("utf-8", errors="replace")
        stderr_txt = proc.stderr.decode("utf-8", errors="replace")
        if proc.returncode != 0 or "__WGS_BEGIN__" not in stdout_txt:
            return _fail(
                f"Remote run on {target_worker} (dev={target_dev}) failed (rc={proc.returncode}).\n"
                f"STDERR:\n{stderr_txt}\nSTDOUT:\n{stdout_txt[-1200:]}"
            )
        body = stdout_txt.split("__WGS_BEGIN__", 1)[1].split("__WGS_END__", 1)[0].strip()
        body = _sanitize_text(body)
        if compact_stdout:
            lines = [ln for ln in body.splitlines() if ln.lstrip().startswith(COMPACT_PREFIXES)]
            body = "\n".join(lines)
        data = body.encode("utf-8")
        if len(data) > MAX_STDOUT_BYTES:
            body = data[:MAX_STDOUT_BYTES].decode("utf-8", errors="ignore") + "\n...(truncated)"
        sys.stdout.write(body + "\n")
        return 0
    except SystemExit as exc:
        return _fail(str(exc))
    except Exception as exc:
        return _fail(f"{type(exc).__name__}: {exc}")


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Cross-zone orchestrator: deploy DeepGEMM-Ascend commit and run single-card W+G+S test over direct SSH."""

from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile

SCRIPT_DIR = Path(__file__).resolve().parent
MAX_STDOUT_BYTES = 55 * 1024
HARNESS_FILES = (
    "wgs_paced_expander.hpp",
    "wgs_gmm_ablation.hpp",
    "wgs_gmm_m256n256.hpp",
    "wgs_ep64_bench.asc",
    "wgs_ep64_profiled.asc",
    "wgs_ep64_host.cpp",
)
VALID_PMS = {"paired", "1to1-split", "1to1-8w8s-dombal", "1to1-8w8s-sub01", "1to1-interleave"}
VALID_PROF_MODES = {"both", "cold", "hot"}
VALID_W_MODES = {"legacy", "resident6"}
VALID_W_L2_MODES = {"default", "both_bypass", "no_bypass_fv", "no_bypass_lv", "r_bypass_w_lv"}
VALID_GMM_L2_MODES = {"normal", "all_bypass", "w_bypass", "normal_lv", "normal_fv"}
VALID_GMM_W_REUSES = {"none", "same_expert", "same_tile0", "same_shared", "same_routed0"}
VALID_GMM_X_REUSES = {"none", "same_x0"}
VALID_GMM_OUT_REUSES = {"none", "same_out0"}
VALID_GMM_TILES = {"m128n512", "m256n256"}
VALID_PMU_METRICS = {
    "L2Cache", "Memory", "MemoryUB", "PipeUtilization",
    "ArithmeticUtilization", "MemoryL0", "ResourceConflictRatio",
}
COMPACT_PREFIXES = (
    "HOST=", "REPO=", "=== WGS EP64 TEST", "WGS_POOLMAP", "WGS_VERIFY",
    "WGS_BENCH", "=== [FULL5 PROFILE", "Pool W (", "Pool G (",
    "G Bubble Causes", "SharedGMM1:", "SharedGMM2:", "GMM1 ", "GMM2 ",
    "Mte2Retire:", "FixSync:", "AIC busy:", "Idle causes", "AIC-coloc",
    "WGS_DONE", "PMU ", "PMU_METRIC", "PMU_WARN", "MSOPPROF_",
)

IDLE_HBM_PROBE_SRC = r"""import json, re, subprocess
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
print("__IDLE_JSON__" + json.dumps({"ids": ids, "busy": sorted(busy), "idle": idle, "hbm_mb": hbm_mb, "health": health}))
"""

SELECT_DEV_SRC = r"""import json, subprocess, sys
prefer_hbm = int(sys.argv[1])
forced_raw = sys.argv[2]
allow_non_ok = bool(int(sys.argv[3])) if len(sys.argv) > 3 else False
lines = [ln for ln in sys.stdin if ln.startswith("__IDLE_JSON__")]
if not lines:
    sys.exit("ERROR: Failed to parse npu-smi output")
d = json.loads(lines[-1].removeprefix("__IDLE_JSON__"))
ids = [int(x) for x in d.get("ids", [])]
busy = {int(x) for x in d.get("busy", [])}
idle = [int(x) for x in d.get("idle", [])]
hbm_mb = {int(k): int(v) for k, v in d.get("hbm_mb", {}).items()}
health = {int(k): str(v) for k, v in d.get("health", {}).items()}

def probe_acl(dev):
    code = (
        "import ctypes, sys; a = ctypes.CDLL('libascendcl.so'); "
        "rc0 = a.aclInit(None); "
        "rc1 = a.aclrtSetDevice(int(sys.argv[1])) if rc0 == 0 else rc0; "
        "rc2 = a.aclrtResetDevice(int(sys.argv[1])) if rc1 == 0 else 0; "
        "a.aclFinalize(); sys.exit(0 if (rc0 == 0 and rc1 == 0) else 1)"
    )
    proc = subprocess.run(["python3", "-c", code, str(dev)], capture_output=True, timeout=15)
    return (proc.returncode == 0, proc.returncode)

if forced_raw != "":
    dev = int(forced_raw)
    if dev not in ids or dev in busy:
        sys.exit(f"ERROR: Requested NPU {dev} is not idle: {d}")
    if (not allow_non_ok) and health.get(dev, "OK").upper() != "OK":
        sys.exit(f"ERROR: Requested NPU {dev} is not healthy (OK): {d}")
    ok, rc = probe_acl(dev)
    if not ok:
        sys.exit(f"ERROR: Requested NPU {dev} failed aclrtSetDevice probe (rc={rc}): {d}")
    print(f"{dev} {hbm_mb.get(dev, 0)} {health.get(dev, 'UNK')}")
    raise SystemExit(0)
if not idle:
    sys.exit(f"ERROR: No idle NPU found: {d}")
candidates = idle if allow_non_ok else [i for i in idle if health.get(i, "OK").upper() == "OK"]
if not candidates:
    sys.exit(f"ERROR: No healthy (OK) idle NPU found: {d}")
candidates = sorted(
    candidates,
    key=lambda i: (
        0 if health.get(i, "OK").upper() == "OK" else (1 if health.get(i, "OK").upper() == "WARNING" else 2),
        0 if (prefer_hbm > 0 and hbm_mb.get(i, 0) >= prefer_hbm) else 1,
        0 if i in (5, 7) else 1,
        i,
    ),
)
tried = []
for dev in candidates:
    ok, rc = probe_acl(dev)
    tried.append((dev, rc))
    if ok:
        print(f"{dev} {hbm_mb.get(dev, 0)} {health.get(dev, 'UNK')}")
        raise SystemExit(0)
sys.exit(f"ERROR: No usable idle NPU passed aclrtSetDevice: {d} tried={tried}")
"""

PMU_COLLECT_SRC = r"""import base64, csv, json, os, shlex, shutil, subprocess, sys
from pathlib import Path

cfg = json.loads(base64.b64decode(sys.argv[1]).decode("utf-8"))
tag = cfg["tag"]
build = cfg["build_dir"]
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
    "Op Name", "Task Type",
    "aicore_time(us)", "aic_total_cycles", "aiv_total_cycles",
    "aic_scalar_time(us)", "aic_scalar_ratio", "aic_mte3_time(us)", "aic_mte3_ratio",
    "aic_icache_miss_rate", "aiv_scalar_time(us)", "aiv_scalar_ratio",
    "aiv_icache_miss_rate", "cube_utilization(%)",
}

COL_ALIAS = {
    "Task Duration(us)": "dur",
    "aiv_time(us)": "aiv_t",
    "aic_read_local_l2_hit": "aic_rh", "aic_read_local_l2_miss": "aic_rm", "aic_read_local_l2_victim": "aic_rv",
    "aic_write_local_l2_hit": "aic_wh", "aic_write_local_l2_miss": "aic_wm", "aic_write_local_l2_victim": "aic_wv",
    "aiv_read_local_l2_hit": "aiv_rh", "aiv_read_local_l2_miss": "aiv_rm", "aiv_read_local_l2_victim": "aiv_rv",
    "aiv_write_local_l2_hit": "aiv_wh", "aiv_write_local_l2_miss": "aiv_wm", "aiv_write_local_l2_victim": "aiv_wv",
    "aic_l1_read_bw(GB/s)": "aic_l1r", "aic_l1_write_bw(GB/s)": "aic_l1w",
    "aic_main_mem_read_bw(GB/s)": "aic_mmr", "aic_main_mem_write_bw(GB/s)": "aic_mmw",
    "aiv_ub_read_bw(GB/s)": "aiv_ubr", "aiv_ub_write_bw(GB/s)": "aiv_ubw",
    "aiv_main_mem_read_bw(GB/s)": "aiv_mmr", "aiv_main_mem_write_bw(GB/s)": "aiv_mmw",
    "aic_mac_time(us)": "aic_mac_t", "aic_mac_ratio": "aic_mac_r",
    "aic_mte1_time(us)": "aic_mte1_t", "aic_mte1_ratio": "aic_mte1_r",
    "aic_mte2_time(us)": "aic_mte2_t", "aic_mte2_ratio": "aic_mte2_r",
    "aic_fixpipe_time(us)": "aic_fix_t", "aic_fixpipe_ratio": "aic_fix_r",
    "aiv_vec_time(us)": "aiv_vec_t", "aiv_vec_ratio": "aiv_vec_r",
    "aiv_mte2_time(us)": "aiv_mte2_t", "aiv_mte2_ratio": "aiv_mte2_r",
    "aiv_mte3_time(us)": "aiv_mte3_t", "aiv_mte3_ratio": "aiv_mte3_r",
}
GRP_SHORT = {"L2Cache": "L2", "Memory": "Mem", "PipeUtilization": "Pipe"}

def make_host_cmd(bench_modes, warmup, iters):
    return [
        f"{build}/wgs_ep64_host",
        "--bench-bin", f"{build}/wgs_ep64_bench.o",
        "--prof-bin", f"{build}/wgs_ep64_profiled.o",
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
        reader = csv.DictReader(f)
        rows = list(reader)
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
            cols.append(f"{COL_ALIAS.get(k, k)}={fmt_val(sum(vals) / len(vals))}")
    print(f"PMU {tag} {GRP_SHORT.get(group, group)} {label_mode} " + " ".join(cols))

def run_msprof_group(group):
    mdir = out_root / f"{tag}_{group}"
    if mdir.exists():
        shutil.rmtree(mdir, ignore_errors=True)
    mdir.mkdir(parents=True, exist_ok=True)
    log_path = out_root / f"{tag}_{group}.log"
    host_cmd = make_host_cmd("both", 1, 2)
    cmd = [
        "msprof",
        f"--output={mdir}",
        "--task-time=on", "--ai-core=on", "--aic-mode=task-based",
        f"--aic-metrics={group}", "--ascendcl=on",
        f"--application={shlex.join(host_cmd)}",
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
    "read_main_memory_datas(KB)", "write_main_memory_datas(KB)",
    "GM_to_UB_datas(KB)", "UB_to_GM_datas(KB)",
)
AIC_MEAN_COLS = (
    "aic_time(us)", "aic_read_hit_rate(%)", "aic_write_hit_rate(%)",
    "aic_main_mem_read_bw(GB/s)", "aic_main_mem_write_bw(GB/s)",
    "aic_l1_read_bw(GB/s)", "aic_l1_write_bw(GB/s)",
    "aic_cube_time(us)", "aic_cube_ratio",
    "aic_mte1_time(us)", "aic_mte1_ratio",
    "aic_mte2_time(us)", "aic_mte2_ratio", "aic_mte2_active_bw(GB/s)",
    "aic_fixpipe_time(us)", "aic_fixpipe_ratio", "aic_fixpipe_active_bw(GB/s)",
)
AIC_SUM_COLS = (
    "aic_read_close_hit", "aic_read_close_miss", "aic_read_close_victim",
    "aic_read_far_hit", "aic_read_far_miss", "aic_read_far_victim",
    "aic_write_close_hit", "aic_write_close_miss", "aic_write_close_victim",
    "aic_write_far_hit", "aic_write_far_miss", "aic_write_far_victim",
    "read_main_memory_datas(KB)", "write_main_memory_datas(KB)",
    "GM_to_L1_datas(KB)", "L0C_to_GM_datas(KB)",
)
W_BLOCKS = set(range(0, 8)) | set(range(16, 24))
Z_BLOCKS = set(range(8, 16)) | set(range(24, 31))

def summarize_msopprof_csv(fp):
    with open(fp, "r", encoding="utf-8", errors="replace", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return
    aiv_rows = [r for r in rows if (fnum(r.get("aiv_total_cycles")) or 0.0) > 50000.0]
    if int(c["nw"]) == 16 and c["pool_map"] == "1to1-8w8s-dombal":
        aiv_rows = [r for r in aiv_rows if (bid_f := fnum(r.get("block_id"))) is not None and int(bid_f) in W_BLOCKS]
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
        for gname, gset in (("1AIV_W", W_BLOCKS), ("0AIV", Z_BLOCKS)):
            grows = [
                r for r in rows
                if (fnum(r.get("aic_total_cycles")) or 0.0) > 50000.0
                and (bid_f := fnum(r.get("block_id"))) is not None
                and int(bid_f) in gset
            ]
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
        clean = "...(tail)\n" + data[-2400:].decode("utf-8", errors="ignore")
    sys.stderr.write(clean + "\n")
    return 1


def _validate_safe_token(value: str, label: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9._-]+", value):
        raise ValueError(f"Invalid {label}: {value!r}")
    return value


def _find_ssh_bin() -> str:
    win_ssh = Path("C:/Windows/System32/OpenSSH/ssh.exe")
    if win_ssh.is_file():
        return str(win_ssh)
    return shutil.which("ssh") or "ssh"


def _ssh_base_args(ssh_bin: str, user: str, host: str, port: int) -> list[str]:
    return [
        ssh_bin,
        "-p", str(port),
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=15",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "UpdateHostKeys=no",
        f"{user}@{host}",
    ]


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


def _upload_tarball(ssh_base: list[str], archive: Path, remote_dir: str,
                    replace_dir: bool, post_cmd: str = "", timeout: int = 240) -> None:
    parent_q = shlex.quote(Path(remote_dir).parent.as_posix())
    dest_q = shlex.quote(remote_dir)
    if replace_dir:
        stage_q = shlex.quote(f"{remote_dir}.stage.{os.getpid()}")
        old_q = shlex.quote(f"{remote_dir}.old.{os.getpid()}")
        cmd = (
            f"set -e; mkdir -p {parent_q}; rm -rf {stage_q}; mkdir -p {stage_q}; "
            f"tar -xzf - -C {stage_q}; "
            f"{post_cmd}"
            f"if [ -e {dest_q} ]; then mv {dest_q} {old_q}; fi; "
            f"mv {stage_q} {dest_q}; rm -rf {old_q}; echo __UPLOAD_OK__"
        )
    else:
        cmd = f"set -e; mkdir -p {dest_q}; tar -xzf - -C {dest_q}; {post_cmd}echo __UPLOAD_OK__"
    with open(archive, "rb") as f_in:
        proc = subprocess.run([*ssh_base, cmd], stdin=f_in, capture_output=True, timeout=timeout)
    if proc.returncode != 0 or b"__UPLOAD_OK__" not in proc.stdout:
        err = _sanitize_text(proc.stderr.decode("utf-8", errors="replace")).strip()[-400:]
        raise RuntimeError(f"tar|ssh upload to {remote_dir} failed (rc={proc.returncode}): {err}")


def _remote_repo_matches(ssh_base: list[str], remote_repo: str, repo_commit: str) -> bool:
    marker_q = shlex.quote(f"{remote_repo}/.commit")
    check_cmd = f"cat {marker_q} 2>/dev/null || true"
    proc = subprocess.run([*ssh_base, check_cmd], capture_output=True, timeout=30)
    if proc.returncode != 0:
        err = _sanitize_text(proc.stderr.decode("utf-8", errors="replace")).strip()[-400:]
        raise RuntimeError(f"Remote repo marker check failed (rc={proc.returncode}): {err}")
    return proc.stdout.decode("utf-8", errors="replace").strip() == repo_commit


def _validate_cases(raw_cases: list[dict]) -> list[dict]:
    cases: list[dict] = []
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
        if pm not in VALID_PMS:
            raise ValueError(f"Invalid pool_map in case: {pm!r}")
        if pmod not in VALID_PROF_MODES:
            raise ValueError(f"Invalid profile_modes in case: {pmod!r}")
        if w_mode not in VALID_W_MODES:
            raise ValueError(f"Invalid w_mode in case: {w_mode!r}")
        if w_l2_mode not in VALID_W_L2_MODES:
            raise ValueError(f"Invalid w_l2_mode in case: {w_l2_mode!r}")
        if gmm_l2_mode not in VALID_GMM_L2_MODES:
            raise ValueError(f"Invalid gmm_l2_mode in case: {gmm_l2_mode!r}")
        if gmm_w_reuse not in VALID_GMM_W_REUSES:
            raise ValueError(f"Invalid gmm_w_reuse in case: {gmm_w_reuse!r}")
        if gmm_x_reuse not in VALID_GMM_X_REUSES:
            raise ValueError(f"Invalid gmm_x_reuse in case: {gmm_x_reuse!r}")
        if gmm_out_reuse not in VALID_GMM_OUT_REUSES:
            raise ValueError(f"Invalid gmm_out_reuse in case: {gmm_out_reuse!r}")
        if verify not in (0, 1):
            raise ValueError(f"Invalid verify in case: {verify!r}")
        if gmm_tile not in VALID_GMM_TILES:
            raise ValueError(f"Invalid gmm_tile in case: {gmm_tile!r}")
        if not (0 <= ng <= 32 and 0 <= nw <= 32 and 0 <= ns <= 16 and (ng + nw + ns) > 0):
            raise ValueError(f"Invalid pool sizes in case: ng={ng}, nw={nw}, ns={ns}")
        if not (0 <= w_slot_gap_us <= 255 and 0 <= w_nblock_gap_us <= 255 and 0 <= opt < 65536):
            raise ValueError(f"Invalid gap/opt in case: opt={opt}, sg={w_slot_gap_us}, ng={w_nblock_gap_us}")
        cases.append({
            "pool_map": pm, "ng": ng, "nw": nw, "ns": ns, "gmm_opt": opt,
            "profile_modes": pmod, "w_mode": w_mode, "w_l2_mode": w_l2_mode,
            "gmm_l2_mode": gmm_l2_mode, "gmm_w_reuse": gmm_w_reuse,
            "gmm_x_reuse": gmm_x_reuse, "gmm_out_reuse": gmm_out_reuse,
            "verify": verify, "gmm_tile": gmm_tile,
            "w_slot_gap_us": w_slot_gap_us, "w_nblock_gap_us": w_nblock_gap_us,
        })
    if not cases:
        raise ValueError("Empty cases list")
    return cases


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    cli = parser.parse_args()

    try:
        params = json.loads(Path(cli.args_file).read_text(encoding="utf-8"))
        host = str(params["host"]).strip()
        if not host or any(ch.isspace() for ch in host):
            return _fail(f"Invalid host: {host!r}")
        user = _validate_safe_token(str(params.get("user", "root")), "user")
        port = int(params.get("port", 22))
        if not (1 <= port <= 65535):
            return _fail(f"Invalid port: {port}")
        repo_url = str(params["repo_url"])
        repo_branch = str(params.get("repo_branch", "codex/megamoe-pooled-dev"))
        repo_commit = str(params["repo_commit"])
        if not re.fullmatch(r"[0-9a-f]{40}", repo_commit):
            return _fail(f"Invalid repo_commit: {repo_commit}")
        remote_root = str(params.get("remote_root", "/tmp/tilexr_linzhen_wgs")).rstrip("/")
        if not remote_root.startswith("/") or any(ch.isspace() for ch in remote_root):
            return _fail(f"Invalid remote_root: {remote_root!r}")
        prefer_hbm_mb = int(params.get("prefer_hbm_mb", 0))
        if prefer_hbm_mb < 0:
            return _fail(f"Invalid prefer_hbm_mb: {prefer_hbm_mb}")
        allow_non_ok_health = bool(params.get("allow_non_ok_health", False))
        forced_device = params.get("device")
        forced_dev_str = ""
        if forced_device is not None:
            dev_int = int(forced_device)
            if dev_int < 0:
                return _fail(f"Invalid device: {dev_int}")
            forced_dev_str = str(dev_int)
        skip_repo_upload = bool(params.get("skip_repo_upload", False))
        rebuild_kernels = bool(params.get("rebuild_kernels", True))
        report_tag = _validate_safe_token(str(params.get("report_tag", "wgs_ssh")), "report tag")
        raw_pmu = params.get("pmu_metrics", [])
        if not isinstance(raw_pmu, list):
            return _fail("pmu_metrics must be a list")
        pmu_metrics = [str(m) for m in raw_pmu]
        if any(m not in VALID_PMU_METRICS for m in pmu_metrics):
            return _fail(f"Invalid pmu_metrics: {pmu_metrics!r} (allowed: {sorted(VALID_PMU_METRICS)})")
        raw_opprof = params.get("msopprof_cases", [])
        if not isinstance(raw_opprof, list):
            return _fail("msopprof_cases must be a list")
        msopprof_cases = {int(x) for x in raw_opprof}
        if bool(params.get("probe_msopprof", False)) and not msopprof_cases:
            msopprof_cases.add(0)
        compact_stdout = bool(params.get("compact_stdout", False))
        cases = _validate_cases(params.get("cases", []))

        ssh_bin = _find_ssh_bin()
        ssh_base = _ssh_base_args(ssh_bin, user, host, port)

        remote_repo = f"{remote_root}/repo"
        remote_build = f"{remote_root}/build"
        remote_results = f"{remote_root}/results"
        remote_jit = f"{remote_root}/jit_cache"
        remote_pycache = f"{remote_root}/pycache"

        # Step 1: ensure remote DeepGEMM-Ascend repo at exact repo_commit
        if not skip_repo_upload and not _remote_repo_matches(ssh_base, remote_repo, repo_commit):
            bare_dir = prepare_repo_bare(repo_url, repo_branch, repo_commit)
            with tempfile.TemporaryDirectory(prefix="wgs-arc-") as tmp:
                archive = Path(tmp) / "repo.tar.gz"
                _run_git(["archive", "--format=tar.gz", "-o", str(archive), repo_commit], bare_dir, timeout=180)
                stage_marker_q = shlex.quote(f"{remote_repo}.stage.{os.getpid()}/.commit")
                post_cmd = f"printf '%s\\n' {shlex.quote(repo_commit)} > {stage_marker_q}; "
                _upload_tarball(ssh_base, archive, remote_repo, replace_dir=True, post_cmd=post_cmd, timeout=240)

        # Step 2: upload standalone harness files
        with tempfile.TemporaryDirectory(prefix="wgs-tar-") as tmp:
            archive = Path(tmp) / "harness.tar.gz"
            with tarfile.open(archive, "w:gz") as tf:
                for name in HARNESS_FILES:
                    fp = SCRIPT_DIR / name
                    if not fp.is_file():
                        raise FileNotFoundError(f"Missing harness file: {fp}")
                    tf.add(str(fp), arcname=name)
            _upload_tarball(ssh_base, archive, remote_build, replace_dir=False, timeout=60)

        # Step 3: compile & run all cases on remote host
        idle_b64 = base64.b64encode(IDLE_HBM_PROBE_SRC.encode("utf-8")).decode("ascii")
        select_b64 = base64.b64encode(SELECT_DEV_SRC.encode("utf-8")).decode("ascii")
        pmu_b64 = base64.b64encode(PMU_COLLECT_SRC.encode("utf-8")).decode("ascii")
        case_cmds = []
        for idx, c in enumerate(cases):
            tag = (
                f"{c['pool_map']}_{c['w_mode']}_{c['w_l2_mode']}_{c['gmm_l2_mode']}_"
                f"{c['gmm_w_reuse']}_{c['gmm_x_reuse']}_{c['gmm_out_reuse']}_{c['gmm_tile']}_"
                f"g{c['ng']}w{c['nw']}s{c['ns']}_opt{c['gmm_opt']}_sg{c['w_slot_gap_us']}_ng{c['w_nblock_gap_us']}"
            )
            cmd_block = (
                f'echo "STAGE=run_{idx}_{tag}" >&2\n'
                f'"$BUILD/wgs_ep64_host" \\\n'
                f'  --bench-bin "$BUILD/wgs_ep64_bench.o" \\\n'
                f'  --prof-bin "$BUILD/wgs_ep64_profiled.o" \\\n'
                f'  --device "$TARGET_DEV" \\\n'
                f'  --tokens 1024 --experts 384 --ranks 64 --topk 6 --shared 1 \\\n'
                f'  --hidden 5120 --intermediate 2304 --block-slots 76 \\\n'
                f'  --ng {c["ng"]} --nw {c["nw"]} --ns {c["ns"]} \\\n'
                f'  --pool-map {shlex.quote(c["pool_map"])} --w-mode {shlex.quote(c["w_mode"])} '
                f'--w-l2-mode {shlex.quote(c["w_l2_mode"])} --gmm-l2-mode {shlex.quote(c["gmm_l2_mode"])} '
                f'--gmm-w-reuse {shlex.quote(c["gmm_w_reuse"])} --gmm-x-reuse {shlex.quote(c["gmm_x_reuse"])} '
                f'--gmm-out-reuse {shlex.quote(c["gmm_out_reuse"])} --gmm-tile {shlex.quote(c["gmm_tile"])} '
                f'--gmm-opt {c["gmm_opt"]} \\\n'
                f'  --w-slot-gap-us {c["w_slot_gap_us"]} --w-nblock-gap-us {c["w_nblock_gap_us"]} \\\n'
                f'  --profile-modes {shlex.quote(c["profile_modes"])} \\\n'
                f'  --warmup 10 --iters 30 --verify {c["verify"]} \\\n'
                f'  --profile-dir "$RESULTS" >> "$REPORT"'
            )
            if pmu_metrics or (idx in msopprof_cases):
                pmu_cfg_json = json.dumps({
                    "tag": f"c{idx}",
                    "build_dir": remote_build,
                    "out_root": f"{remote_results}/pmu",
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
        short_sha = repo_commit[:7]
        remote_bash = f"""set -euo pipefail
REPO={shlex.quote(remote_repo)}
BUILD={shlex.quote(remote_build)}
RESULTS={shlex.quote(remote_results)}
mkdir -p "$RESULTS" {shlex.quote(remote_jit)} {shlex.quote(remote_pycache)}
export ASCEND_CACHE_PATH={shlex.quote(remote_jit)}
export PYTHONPYCACHEPREFIX={shlex.quote(remote_pycache)}

if [ -f /usr/local/Ascend/cann/set_env.sh ]; then
  source /usr/local/Ascend/cann/set_env.sh >/dev/null 2>&1
elif [ -f /usr/local/Ascend/ascend-toolkit/set_env.sh ]; then
  source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1
else
  echo "ERROR: No Ascend set_env.sh found" >&2
  exit 1
fi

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
    -I"$ASCEND_HOME_PATH/asc/include/adv_api" \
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
    -I"$ASCEND_HOME_PATH/asc/include/adv_api" \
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

echo "STAGE=select_npu" >&2
DEV_LINE=$(python3 -c "import base64; exec(base64.b64decode('{idle_b64}').decode())" | python3 -c "import base64; exec(base64.b64decode('{select_b64}').decode())" {prefer_hbm_mb} {shlex.quote(forced_dev_str)} {1 if allow_non_ok_health else 0})
read -r TARGET_DEV TARGET_HBM TARGET_HEALTH <<< "$DEV_LINE"
BOARD_STR=$( (npu-smi info -t board -i "$TARGET_DEV" 2>&1 || true) | grep -E "NPU Name|Chip Version|Firmware Version" | sed 's/^[[:space:]]*//; s/[[:space:]]*:[[:space:]]*/=/' | tr '\\n' ' ' | sed 's/ $//' || true )

REPORT="$RESULTS/{report_tag}_{short_sha}_report.txt"
: > "$REPORT"
echo "HOST=$(hostname) DEVICE=$TARGET_DEV HBM_MB=$TARGET_HBM HEALTH=$TARGET_HEALTH BOARD=[$BOARD_STR] CANN=$ASCEND_HOME_PATH COMMIT={repo_commit} CASES={len(cases)}" >> "$REPORT"
echo "REPO=$REPO BUILD=$BUILD RESULTS=$RESULTS" >> "$REPORT"

echo "STAGE=run_tests" >&2
{cases_bash}

echo "=== SAVED ARTIFACTS ===" >> "$REPORT"
ls -lh "$RESULTS" >> "$REPORT"
echo "__WGS_BEGIN__"
cat "$REPORT"
echo "__WGS_END__"
"""
        proc = subprocess.run(
            [*ssh_base, "bash -s"],
            input=remote_bash.encode("utf-8"),
            capture_output=True,
            timeout=1080 if (pmu_metrics or msopprof_cases) else 780,
        )
        stdout_txt = proc.stdout.decode("utf-8", errors="replace")
        stderr_txt = proc.stderr.decode("utf-8", errors="replace")
        if proc.returncode != 0 or "__WGS_BEGIN__" not in stdout_txt:
            return _fail(
                f"Remote build/run failed (rc={proc.returncode}).\n"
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

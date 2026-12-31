#!/usr/bin/env python3
"""Poll ModelArts 8-worker job for any idle Ascend 950DT NPU; as soon as one is free,
build & run gsw_ideal Depth=2 Golden verify + 30-iter Cold L2 A/B + capture traces to green."""
import base64
import gzip
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw  # noqa: E402

JOB = HERE / "ma_job_new.txt"
TAR_GZ = HERE / "d2_bundle" / "gsw_ideal.tar.gz"
TRACE_PY = HERE / "d2_bundle" / "make_trace_d2.py"
DST_DIR = Path(r"D:\ChenBohao\10-MegaMoe\01-Result\20261231_1440_gsw_ideal_L6_f1_1d_w0_d2_profile")

POLL_MAX_ROUNDS = 20
POLL_INTERVAL_S = 15

def find_idle_npus_from_smi(out: str):
    """Return list of idle NPU IDs (0..7) from Ascend 950DT npu-smi info output."""
    if not out or "Ascend950" not in out:
        return []
    lines = out.splitlines()
    # Find all NPU IDs present in top table
    present = set()
    busy = set()
    in_proc = False
    for ln in lines:
        if "Process id" in ln and "NPU ID" in ln:
            in_proc = True
            continue
        if not ln.startswith("|"):
            continue
        parts = [p.strip() for p in ln.strip("|").split("|")]
        if not parts:
            continue
        if not in_proc:
            # Top table row: | 0      | Ascend950DT | OK | ...
            if len(parts) >= 3 and parts[0].isdigit() and "Ascend950" in parts[1]:
                present.add(int(parts[0]))
        else:
            if "No running processes" in ln:
                continue
            if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
                busy.add(int(parts[0]))
    if len(present) == 0:
        return []
    return sorted(present - busy)

def analyze_trace(path: Path):
    d = json.loads(path.read_text(encoding="utf-8"))
    evs = d["traceEvents"]
    tmap = {(e["pid"], e["tid"]): e["args"]["name"] for e in evs if e.get("ph") == "M" and e.get("name") == "thread_name"}
    per = {i: [] for i in range(32)}
    for e in evs:
        if e.get("ph") == "X" and tmap.get((e["pid"], e["tid"]), "").startswith("AIC") and e["name"] != "WaitFirstTile":
            per[int(tmap[(e["pid"], e["tid"])].split()[1])].append(e)
    w0_ts, w0_d, g12, busy, ends, bubs = [], [], [], [], [], []
    for i in range(32):
        arr = sorted(per[i], key=lambda x: x["ts"])
        if len(arr) < 2:
            continue
        w0_ts.append(arr[0]["ts"])
        w0_d.append(arr[0]["dur"])
        g12.append(arr[1]["ts"] - (arr[0]["ts"] + arr[0]["dur"]))
        busy.append(sum(x["dur"] for x in arr))
        ends.append(arr[-1]["ts"] + arr[-1]["dur"])
        for a, b in zip(arr, arr[1:]):
            g = b["ts"] - (a["ts"] + a["dur"])
            if g > 1.0:
                bubs.append((round(g, 2), i, round(a["ts"] + a["dur"], 1), round(b["ts"], 1), a["name"], b["name"]))
    bubs.sort(reverse=True)
    return {
        "1st_ts": [round(min(w0_ts), 2), round(max(w0_ts), 2), round(sum(w0_ts) / len(w0_ts), 2)],
        "1st_dur_avg": round(sum(w0_d) / len(w0_d), 2),
        "gap12_avg": round(sum(g12) / len(g12), 2),
        "end": [round(min(ends), 2), round(max(ends), 2)],
        "2pt": round(max(ends) - min(w0_ts), 2),
        "mean_busy": round(sum(busy) / len(busy), 2),
        "total_bub_gt1us": round(sum(x[0] for x in bubs), 1),
        "bub_cnt": len(bubs),
        "top5_bubs": bubs[:5],
    }

def main():
    parsed = mw.parse_job_text(JOB.read_text(encoding="utf-8"))
    key_file = mw.resolve_key_file(parsed, None, None)

    chosen = None
    last_busy_summary = []
    for rnd in range(1, POLL_MAX_ROUNDS + 1):
        res = mw.run_remote(parsed, key_file, (30000, 30200), 31000, "npu-smi info 2>&1", None, timeout=60)
        last_busy_summary = []
        candidates = []
        for w in res.get("workers", []):
            idle = find_idle_npus_from_smi(w.get("stdout", ""))
            last_busy_summary.append(f"{w.get('name')}:idle={idle}")
            if idle:
                candidates.append((w.get("name"), w.get("ssh_target"), w.get("ssh_port"), idle[0]))
        if candidates:
            # Double-check 2 seconds later to confirm it is genuinely idle (not between iterations)
            time.sleep(2)
            wname, wtarget, wport, dev_id = candidates[0]
            res2 = mw.run_remote(parsed, key_file, (30000, 30200), 31000, "npu-smi info 2>&1", [wname], timeout=45)
            w2 = res2.get("workers", [{}])[0]
            idle2 = find_idle_npus_from_smi(w2.get("stdout", ""))
            if dev_id in idle2:
                chosen = (wname, wtarget, wport, dev_id, rnd)
                break
        if rnd < POLL_MAX_ROUNDS:
            time.sleep(POLL_INTERVAL_S)

    if chosen is None:
        print(json.dumps({
            "ok": False,
            "reason": "no_idle_npu_found",
            "rounds": POLL_MAX_ROUNDS,
            "last_status": last_busy_summary,
        }, ensure_ascii=False))
        return

    wname, wtarget, wport, dev_id, found_rnd = chosen
    tar_b64 = base64.b64encode(TAR_GZ.read_bytes()).decode("ascii")
    trace_py_b64 = base64.b64encode(TRACE_PY.read_bytes()).decode("ascii")

    # Run build + Golden Verify + 30-iter Cold L2 A/B + Trace capture on chosen worker!
    remote_runner = ("""
import base64, gzip, json, os, shutil, subprocess, sys

TARGET_WORKER = __TARGET_WORKER__
TARGET_HOST = __TARGET_HOST__
TARGET_PORT = __TARGET_PORT__
DEV_ID = __DEV_ID__
TAR_B64 = __TAR_B64__
TRACE_PY_B64 = __TRACE_PY_B64__

inner_sh = r'''set -euo pipefail
WORK=/tmp/tilexr/cbh_d2_probe
rm -rf "$WORK" && mkdir -p "$WORK"
cd "$WORK"
base64 -d <<'TARB64' | tar -xzf -
''' + TAR_B64 + r'''
TARB64
base64 -d <<'PYB64' > "$WORK/make_trace_d2.py"
''' + TRACE_PY_B64 + r'''
PYB64

if [ -f /usr/local/Ascend/cann/set_env.sh ]; then
  source /usr/local/Ascend/cann/set_env.sh
elif [ -f /usr/local/Ascend/cann-9.2.2/set_env.sh ]; then
  source /usr/local/Ascend/cann-9.2.2/set_env.sh
elif [ -f /usr/local/Ascend/ascend-toolkit/set_env.sh ]; then
  source /usr/local/Ascend/ascend-toolkit/set_env.sh
fi

cd "$WORK/gsw_ideal"
echo "=== 1. CLEAN BUILD + GOLDEN VERIFY + 30-ITER COLD-L2 BENCH ==="
bash ./build.sh ./build >/dev/null
./build/gsw_ideal_host ./build/gsw_ideal.o ''' + str(DEV_ID) + r'''

echo "=== 2. TRACE BUILD + CAPTURE ==="
python3 "$WORK/make_trace_d2.py"
bash ./build.sh ./build_trace >/dev/null
./build_trace/gsw_ideal_host ./build_trace/gsw_ideal.o ''' + str(DEV_ID) + r'''

echo "__TR1_BEGIN__"
gzip -c "$WORK/gsw_ideal_1d_w0_d2_faste0_trace.json" | base64 -w 0
echo ""
echo "__TR1_END__"
echo "__TR2_BEGIN__"
gzip -c "$WORK/gsw_ideal_1d_w0_d2_pacedw16_trace.json" | base64 -w 0
echo ""
echo "__TR2_END__"
rm -rf "$WORK"
'''

if TARGET_WORKER == "worker-0":
    p = subprocess.run(["bash", "-s"], input=inner_sh, capture_output=True, text=True, timeout=300)
else:
    p = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
         "-p", str(TARGET_PORT), "root@" + TARGET_HOST, "bash -s"],
        input=inner_sh, capture_output=True, text=True, timeout=300
    )

out = p.stdout or ""
def extract(tag):
    b = "__" + tag + "_BEGIN__"
    e = "__" + tag + "_END__"
    if b in out and e in out:
        return out.split(b, 1)[1].split(e, 1)[0].strip()
    return ""

tr1 = extract("TR1")
tr2 = extract("TR2")
clean_lines = []
skip = False
for ln in out.splitlines():
    if ln.startswith("__TR1_BEGIN__") or ln.startswith("__TR2_BEGIN__"):
        skip = True; continue
    if ln.startswith("__TR1_END__") or ln.startswith("__TR2_END__"):
        skip = False; continue
    if not skip:
        clean_lines.append(ln)

print("__MA_JSON__" + json.dumps({
    "rc": p.returncode,
    "log": "\\n".join(clean_lines[-80:]),
    "err": (p.stderr or "")[-600:],
    "tr1_gz_b64": tr1,
    "tr2_gz_b64": tr2,
}))
"""
        .replace("__TARGET_WORKER__", repr(wname))
        .replace("__TARGET_HOST__", repr(wtarget))
        .replace("__TARGET_PORT__", repr(wport))
        .replace("__DEV_ID__", repr(dev_id))
        .replace("__TAR_B64__", repr(tar_b64))
        .replace("__TRACE_PY_B64__", repr(trace_py_b64))
    )

    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    res = mw.run_entry_python(parsed["entry"], key_file, remote_runner, timeout=360, ssh_bin=ssh_bin)

    DST_DIR.mkdir(parents=True, exist_ok=True)
    saved = []
    summaries = {}
    for key, fname in [
        ("tr1_gz_b64", "chrome_trace_1d_w0_d2_faste0.json"),
        ("tr2_gz_b64", "chrome_trace_1d_w0_d2_pacedw16.json"),
    ]:
        b64 = res.get(key, "")
        if b64:
            raw = gzip.decompress(base64.b64decode(b64))
            dst = DST_DIR / fname
            dst.write_bytes(raw)
            saved.append({"file": str(dst), "bytes": len(raw)})
            summaries[fname] = analyze_trace(dst)

    readme = DST_DIR / "README.md"
    readme.write_text(
        f"# gsw_ideal 1D-Stl+Str + Wave0 + Depth2 Trace\n\n"
        f"- 节点：`{wname}` NPU `{dev_id}`（ModelArts job `359c3b01-2e43-43d9-ad9a-e6bc022c6bb6`, Ascend 950DT, CANN 9.2.2）\n"
        f"- 实测输出：\n```text\n{res.get('log', '')}\n```\n",
        encoding="utf-8",
    )
    saved.append({"file": str(readme), "bytes": readme.stat().st_size})

    print(json.dumps({
        "ok": res.get("rc") == 0 and len(summaries) > 0,
        "worker": wname,
        "npu": dev_id,
        "found_round": found_rnd,
        "rc": res.get("rc"),
        "log": res.get("log", "")[-2400:],
        "err": res.get("err", "")[-400:],
        "dst_dir": str(DST_DIR),
        "saved": saved,
        "trace_summaries": summaries,
    }, ensure_ascii=False))

if __name__ == "__main__":
    main()

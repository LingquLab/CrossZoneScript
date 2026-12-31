#!/usr/bin/env python3
"""Authorized cleanup on worker-0 of job 438bc214, then run gsw_ideal Depth=2
Golden Verify + 30-iter Cold L2 A/B + capture 3 Perfetto traces to green."""
import base64
import gzip
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw  # noqa: E402

JOB = HERE / "ma_job_438bc214.txt"
TAR_GZ = HERE / "d2_bundle" / "gsw_ideal.tar.gz"
TRACE_PY = HERE / "d2_bundle" / "make_trace_d2.py"
DST_DIR = Path(r"D:\ChenBohao\10-MegaMoe\01-Result\20261231_1500_gsw_ideal_L6_f1_1d_w0_d2_profile")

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
    tar_b64 = base64.b64encode(TAR_GZ.read_bytes()).decode("ascii")
    trace_py_b64 = base64.b64encode(TRACE_PY.read_bytes()).decode("ascii")

    remote_runner = ("""
import base64, json, subprocess

TAR_B64 = __TAR_B64__
TRACE_PY_B64 = __TRACE_PY_B64__

inner_sh = r'''set -euo pipefail

# 1. Authorized cleanup of NPU workload processes on worker-0 only (never touch PID 1 or sshd)
for attempt in 1 2 3; do
  PIDS=$(npu-smi info 2>/dev/null | awk '/Process id/{p=1; next} p && /^\\| *[0-7] +\\| *[0-9]+/{print $4}' | sort -u || true)
  if [ -z "$PIDS" ]; then
    break
  fi
  echo "Cleaning worker-0 NPU PIDs (attempt $attempt): $PIDS"
  for pid in $PIDS; do
    [ "$pid" -gt 1 ] && kill -9 "$pid" 2>/dev/null || true
  done
  pkill -9 -f 'a5_zerocopy_mul|clos_scale_mix_' 2>/dev/null || true
  sleep 2
done

# Pick first idle NPU on worker-0
IDLE_NPU=$(python3 - <<'PYIDLE'
import subprocess
out = subprocess.check_output(["npu-smi", "info"], text=True, stderr=subprocess.STDOUT)
present, busy = set(), set()
in_proc = False
for ln in out.splitlines():
    if "Process id" in ln and "NPU ID" in ln:
        in_proc = True; continue
    if not ln.startswith("|"): continue
    parts = [p.strip() for p in ln.strip("|").split("|")]
    if not in_proc:
        if len(parts) >= 3 and parts[0].isdigit() and "Ascend950" in parts[1]:
            present.add(int(parts[0]))
    else:
        if "No running processes" in ln: continue
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            busy.add(int(parts[0]))
idle = sorted(present - busy)
print(idle[0] if idle else "")
PYIDLE
)
if [ -z "$IDLE_NPU" ]; then
  echo "ERROR: worker-0 still has no idle NPU after cleanup"
  npu-smi info 2>&1 | tail -n 30
  exit 2
fi
echo "USING worker-0 IDLE_NPU=$IDLE_NPU"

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
./build/gsw_ideal_host ./build/gsw_ideal.o "$IDLE_NPU"

echo "=== 2. TRACE BUILD + CAPTURE ==="
python3 "$WORK/make_trace_d2.py"
bash ./build.sh ./build_trace >/dev/null
./build_trace/gsw_ideal_host ./build_trace/gsw_ideal.o "$IDLE_NPU"

for tag in 1d_d2_faste0 1d_w0_d2_faste0 1d_w0_d2_pacedw16; do
  echo "__TR_${tag}_BEGIN__"
  gzip -c "$WORK/gsw_ideal_${tag}_trace.json" | base64 -w 0
  echo ""
  echo "__TR_${tag}_END__"
done
rm -rf "$WORK"
'''

p = subprocess.run(["bash", "-s"], input=inner_sh, capture_output=True, text=True, timeout=360)
out = p.stdout or ""
traces = {}
for tag in ("1d_d2_faste0", "1d_w0_d2_faste0", "1d_w0_d2_pacedw16"):
    b = "__TR_" + tag + "_BEGIN__"
    e = "__TR_" + tag + "_END__"
    if b in out and e in out:
        traces[tag] = out.split(b, 1)[1].split(e, 1)[0].strip()

clean_lines = []
skip = False
for ln in out.splitlines():
    if ln.startswith("__TR_") and ln.endswith("_BEGIN__"):
        skip = True; continue
    if ln.startswith("__TR_") and ln.endswith("_END__"):
        skip = False; continue
    if not skip:
        clean_lines.append(ln)

print("__MA_JSON__" + json.dumps({
    "rc": p.returncode,
    "log": "\\n".join(clean_lines[-90:]),
    "err": (p.stderr or "")[-600:],
    "traces": traces,
}))
"""
        .replace("__TAR_B64__", repr(tar_b64))
        .replace("__TRACE_PY_B64__", repr(trace_py_b64))
    )

    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    res = mw.run_entry_python(parsed["entry"], key_file, remote_runner, timeout=420, ssh_bin=ssh_bin)

    DST_DIR.mkdir(parents=True, exist_ok=True)
    saved = []
    summaries = {}
    for tag, b64 in res.get("traces", {}).items():
        if b64:
            raw = gzip.decompress(base64.b64decode(b64))
            fname = f"chrome_trace_{tag}.json"
            dst = DST_DIR / fname
            dst.write_bytes(raw)
            saved.append({"file": str(dst), "bytes": len(raw)})
            summaries[fname] = analyze_trace(dst)

    readme = DST_DIR / "README.md"
    readme.write_text(
        f"# gsw_ideal 1D-Stl+Str + Depth=2 Trace (2026-12-31)\n\n"
        f"- 节点：ModelArts `438bc214-cfc9-4924-9c12-4203719058b2` `worker-0`（Ascend 950DT, CANN 9.2.2）\n"
        f"- 实测输出：\n```text\n{res.get('log', '')}\n```\n",
        encoding="utf-8",
    )
    saved.append({"file": str(readme), "bytes": readme.stat().st_size})

    print(json.dumps({
        "ok": res.get("rc") == 0 and len(summaries) > 0,
        "rc": res.get("rc"),
        "log": res.get("log", "")[-2600:],
        "err": res.get("err", "")[-400:],
        "dst_dir": str(DST_DIR),
        "saved": saved,
        "trace_summaries": summaries,
    }, ensure_ascii=False))

if __name__ == "__main__":
    main()

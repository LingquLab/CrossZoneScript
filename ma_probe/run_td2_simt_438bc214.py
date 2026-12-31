#!/usr/bin/env python3
"""Run target single-dispatcher TailD2 + TailSimtPush + Grace2.5 A/B + trace on 438bc214 worker-0."""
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
TRACE_PY = HERE / "d2_bundle" / "make_trace_m256.py"
PATCH_PY = HERE / "d2_bundle" / "patch_td2_simt.py"
DST_DIR = Path(r"D:\ChenBohao\10-MegaMoe\01-Result\20261231_1735_gsw_ideal_L6_f1_m256n256_td2_simt_profile")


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
    patch_py_b64 = base64.b64encode(PATCH_PY.read_bytes()).decode("ascii")

    remote_runner = ("""
import json, subprocess

TAR_B64 = __TAR_B64__
TRACE_PY_B64 = __TRACE_PY_B64__
PATCH_PY_B64 = __PATCH_PY_B64__

inner_sh = r'''set -euo pipefail
for attempt in 1 2; do
  PIDS=$(npu-smi info 2>/dev/null | awk '/Process id/{p=1; next} p && /^\\| *[0-7] +\\| *[0-9]+/{print $4}' | sort -u || true)
  if [ -z "$PIDS" ]; then break; fi
  for pid in $PIDS; do [ "$pid" -gt 1 ] && kill -9 "$pid" 2>/dev/null || true; done
  pkill -9 -f 'a5_zerocopy_mul|clos_scale_mix_' 2>/dev/null || true
  sleep 2
done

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
[ -n "$IDLE_NPU" ] || { echo "NO_IDLE_NPU"; exit 2; }
echo "USING worker-0 IDLE_NPU=$IDLE_NPU"

WORK=/tmp/tilexr/cbh_m256_trace
rm -rf "$WORK" && mkdir -p "$WORK/bench" "$WORK/trace"
base64 -d <<'PY1' > "$WORK/make_trace_m256.py"
''' + TRACE_PY_B64 + r'''
PY1
base64 -d <<'PY2' > "$WORK/patch_td2_simt.py"
''' + PATCH_PY_B64 + r'''
PY2

cd "$WORK/bench"
base64 -d <<'TAR1' | tar -xzf -
''' + TAR_B64 + r'''
TAR1

cd "$WORK/trace"
base64 -d <<'TAR2' | tar -xzf -
''' + TAR_B64 + r'''
TAR2

if [ -f /usr/local/Ascend/cann/set_env.sh ]; then
  source /usr/local/Ascend/cann/set_env.sh
elif [ -f /usr/local/Ascend/cann-9.2.2/set_env.sh ]; then
  source /usr/local/Ascend/cann-9.2.2/set_env.sh
fi

echo "=== 1. TARGET 1D TAIL-D2 + SIMT PUSH + GRACE2.5 A/B (M256xN256, F=1 Cold L2) ==="
cd "$WORK/bench/gsw_ideal"
python3 "$WORK/patch_td2_simt.py" bench
bash ./build.sh ./build 256 256 >/dev/null
./build/gsw_ideal_host ./build/gsw_ideal.o "$IDLE_NPU"

echo "=== 2. TAIL-D2 + TAIL-SIMT + GRACE2.5 TRACE ==="
cd "$WORK/trace/gsw_ideal"
python3 "$WORK/make_trace_m256.py"
python3 "$WORK/patch_td2_simt.py" trace
bash ./build.sh ./build_trace 256 256 >/dev/null
./build_trace/gsw_ideal_host ./build_trace/gsw_ideal.o "$IDLE_NPU"

echo "__TR_BEGIN__"
gzip -c "$WORK/gsw_ideal_m256n256_1d_w0_d3pg_w24_trace.json" | base64 -w 0
echo ""
echo "__TR_END__"
rm -rf "$WORK"
'''

p = subprocess.run(["bash", "-s"], input=inner_sh, capture_output=True, text=True, timeout=300)
out = p.stdout or ""
tr = out.split("__TR_BEGIN__", 1)[1].split("__TR_END__", 1)[0].strip() if ("__TR_BEGIN__" in out and "__TR_END__" in out) else ""
clean_lines = []
skip = False
for ln in out.splitlines():
    if ln.startswith("__TR_BEGIN__"): skip = True; continue
    if ln.startswith("__TR_END__"): skip = False; continue
    if not skip: clean_lines.append(ln)

print("__MA_JSON__" + json.dumps({
    "rc": p.returncode,
    "log": "\\n".join(clean_lines[-60:]),
    "err": (p.stderr or "")[-600:],
    "tr_gz_b64": tr,
}))
"""
        .replace("__TAR_B64__", repr(tar_b64))
        .replace("__TRACE_PY_B64__", repr(trace_py_b64))
        .replace("__PATCH_PY_B64__", repr(patch_py_b64))
    )

    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    res = mw.run_entry_python(parsed["entry"], key_file, remote_runner, timeout=360, ssh_bin=ssh_bin)

    if res.get("rc") != 0:
        sys.stderr.write(f"LOG:\n{res.get('log', '')}\nERR:\n{res.get('err', '')}\n")
        sys.exit(res.get("rc") or 1)

    DST_DIR.mkdir(parents=True, exist_ok=True)
    saved = []
    summary = {}
    b64 = res.get("tr_gz_b64", "")
    if b64:
        raw = gzip.decompress(base64.b64decode(b64))
        dst = DST_DIR / "chrome_trace_m256n256_td2_simt_g25_w24.json"
        dst.write_bytes(raw)
        saved.append({"file": str(dst), "bytes": len(raw)})
        summary = analyze_trace(dst)

    readme = DST_DIR / "README.md"
    readme.write_text(
        f"# gsw_ideal M256xN256 1D TailD2 + TailSimtPush + Grace2.5 (2026-12-31)\n\n"
        f"- 实测输出：\n```text\n{res.get('log', '')}\n```\n",
        encoding="utf-8",
    )
    saved.append({"file": str(readme), "bytes": readme.stat().st_size})

    print(json.dumps({
        "ok": res.get("rc") == 0 and bool(summary),
        "rc": res.get("rc"),
        "log": res.get("log", ""),
        "dst_dir": str(DST_DIR),
        "saved": saved,
        "trace_summary": summary,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()

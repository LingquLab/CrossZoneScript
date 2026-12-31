#!/usr/bin/env python3
"""Measure exact device-side min(entry)->max(exit) across all 64 active cores on 438bc214 worker-0."""
import base64
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw  # noqa: E402

JOB = HERE / "ma_job_438bc214.txt"
TAR_GZ = HERE / "d2_bundle" / "gsw_ideal.tar.gz"
PATCH_PY = HERE / "d2_bundle" / "patch_kern_span.py"


def main():
    parsed = mw.parse_job_text(JOB.read_text(encoding="utf-8"))
    key_file = mw.resolve_key_file(parsed, None, None)
    tar_b64 = base64.b64encode(TAR_GZ.read_bytes()).decode("ascii")
    patch_b64 = base64.b64encode(PATCH_PY.read_bytes()).decode("ascii")

    remote_runner = ("""
import json, subprocess

TAR_B64 = __TAR_B64__
PATCH_B64 = __PATCH_B64__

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

WORK=/tmp/tilexr/cbh_kern_span
rm -rf "$WORK" && mkdir -p "$WORK"
cd "$WORK"
base64 -d <<'TARB64' | tar -xzf -
''' + TAR_B64 + r'''
TARB64
base64 -d <<'PYB64' > "$WORK/patch_kern_span.py"
''' + PATCH_B64 + r'''
PYB64

if [ -f /usr/local/Ascend/cann/set_env.sh ]; then
  source /usr/local/Ascend/cann/set_env.sh
elif [ -f /usr/local/Ascend/cann-9.2.2/set_env.sh ]; then
  source /usr/local/Ascend/cann-9.2.2/set_env.sh
fi

cd "$WORK/gsw_ideal"
python3 "$WORK/patch_kern_span.py"
bash ./build.sh ./build 256 256 >/dev/null
./build/gsw_ideal_host ./build/gsw_ideal.o "$IDLE_NPU"
rm -rf "$WORK"
'''

p = subprocess.run(["bash", "-s"], input=inner_sh, capture_output=True, text=True, timeout=240)
print("__MA_JSON__" + json.dumps({
    "rc": p.returncode,
    "log": p.stdout or "",
    "err": (p.stderr or "")[-600:],
}))
"""
        .replace("__TAR_B64__", repr(tar_b64))
        .replace("__PATCH_B64__", repr(patch_b64))
    )

    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    res = mw.run_entry_python(parsed["entry"], key_file, remote_runner, timeout=300, ssh_bin=ssh_bin)
    if res.get("rc") != 0:
        sys.stderr.write(f"LOG:\n{res.get('log', '')}\nERR:\n{res.get('err', '')}\n")
        sys.exit(res.get("rc") or 1)
    print(json.dumps({"ok": True, "rc": 0, "log": res.get("log", "")}, ensure_ascii=False))


if __name__ == "__main__":
    main()

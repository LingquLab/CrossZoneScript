#!/usr/bin/env python3
"""100% read-only probe: inspect hccn_tool/npu-smi UB port-counter commands and cloud_atlas_950_1.json structure."""
import json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import modelarts_workers as mw


def main():
    job_text = (HERE / "job_page.txt").read_text(encoding="utf-8")
    parsed = mw.parse_job_text(job_text)
    key_file = mw.resolve_key_file(parsed, None, None)
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"

    remote_py = r"""
import json, os, subprocess

def sh(cmd, timeout=10):
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except Exception as e:
        return -1, "", str(e)[:120]

_, drv_tools, _ = sh("ls /usr/local/Ascend/driver/tools/ 2>&1")
_, hccn_h, _ = sh("hccn_tool -h 2>&1 | head -n 60")
_, hccn_g, _ = sh("hccn_tool -g -h 2>&1 | head -n 60")
_, npu_types, _ = sh("npu-smi info -h 2>&1 | grep -A 30 'The type value'")
_, npu_ub, _ = sh("npu-smi info -t hccs-stat -i 0 2>&1 | head -n 25")
_, npu_sio, _ = sh("npu-smi info -t sio-info -i 0 2>&1 | head -n 25")
_, npu_ub2, _ = sh("npu-smi info -t ub-stat -i 0 2>&1 | head -n 25")
_, npu_port, _ = sh("npu-smi info -t port-stat -i 0 2>&1 | head -n 25")

# Summarize cloud_atlas_950_1.json structure (top keys + port counts/roles, compact)
topo_summary = {}
try:
    t = json.load(open("/etc/cloud/topo/950/cloud_atlas_950_1.json"))
    topo_summary["top_keys"] = sorted(list(t.keys())) if isinstance(t, dict) else type(t).__name__
    if isinstance(t, dict):
        for k, v in list(t.items())[:8]:
            if isinstance(v, list):
                topo_summary[k] = {"len": len(v), "sample0": str(v[0])[:200] if v else None}
            elif isinstance(v, dict):
                topo_summary[k] = {"keys": list(v.keys())[:10]}
            else:
                topo_summary[k] = str(v)[:100]
except Exception as e:
    topo_summary["err"] = str(e)[:120]

print("__MA_JSON__" + json.dumps({
    "drv_tools": drv_tools[:400],
    "hccn_h": hccn_h[:600],
    "hccn_g": hccn_g[:600],
    "npu_types": npu_types[:700],
    "npu_ub": npu_ub[:300],
    "npu_ub2": npu_ub2[:300],
    "npu_port": npu_port[:300],
    "topo_summary": topo_summary,
}))
"""
    rep = mw.run_entry_python(parsed["entry"], key_file, remote_py, timeout=45, ssh_bin=ssh_bin)
    for k in ("drv_tools", "hccn_h", "hccn_g", "npu_types", "npu_ub", "npu_ub2", "npu_port"):
        v = str(rep.get(k) or "").replace("\n", " | ")
        if v:
            print(f"{k.upper()}={v[:550]}")
    print("TOPO=" + json.dumps(rep.get("topo_summary"), ensure_ascii=False)[:600])


if __name__ == "__main__":
    main()

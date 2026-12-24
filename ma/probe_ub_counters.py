#!/usr/bin/env python3
"""100% read-only probe on worker-0: discover available UB/CLOS per-port counter & link-status tools."""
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
import glob, json, os, shutil, subprocess

def sh(cmd, timeout=10):
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return p.returncode, (p.stdout or "").strip()[:500], (p.stderr or "").strip()[:200]
    except Exception as e:
        return -1, "", str(e)[:120]

tools = {t: shutil.which(t) for t in ["hccn_tool", "npu-smi", "urma_admin", "ubctl", "ub_tool", "ethtool", "rdma", "ibstat", "perfquery"]}
sys_ub = sorted(glob.glob("/sys/class/*ub*") + glob.glob("/sys/class/infiniband*") + glob.glob("/sys/class/net/*"))[:25]
_, hccn_h, _ = sh("hccn_tool -h 2>&1 | head -n 40")
_, hccn_stat, hccn_se = sh("hccn_tool -i 0 -stat -g 2>&1 | head -n 30")
_, npu_h, _ = sh("npu-smi info -h 2>&1 | grep -iE 'stat|port|ub|hccs|roce|net|link|topo' | head -n 25")
_, urma_h, _ = sh("urma_admin -h 2>&1 | head -n 25")
_, topo_ls, _ = sh("ls -la /etc/cloud/topo/950/ 2>&1 | head -n 10")
_, urma_dev, _ = sh("urma_admin show 2>&1 | head -n 25")
print("__MA_JSON__" + json.dumps({
    "tools": {k: v for k, v in tools.items() if v},
    "sys_ub": sys_ub,
    "hccn_stat": hccn_stat[:400] or hccn_se[:200],
    "hccn_h": hccn_h[:400],
    "npu_h": npu_h[:400],
    "urma_dev": urma_dev[:400] or urma_h[:300],
    "topo_ls": topo_ls[:300],
}))
"""
    rep = mw.run_entry_python(parsed["entry"], key_file, remote_py, timeout=45, ssh_bin=ssh_bin)
    print("TOOLS=" + json.dumps(rep.get("tools")))
    print("SYS_UB=" + json.dumps(rep.get("sys_ub")))
    print("TOPO_LS=" + str(rep.get("topo_ls")).replace("\n", " | "))
    print("HCCN_STAT=" + str(rep.get("hccn_stat")).replace("\n", " | "))
    print("URMA_DEV=" + str(rep.get("urma_dev")).replace("\n", " | "))
    print("NPU_H=" + str(rep.get("npu_h")).replace("\n", " | "))


if __name__ == "__main__":
    main()

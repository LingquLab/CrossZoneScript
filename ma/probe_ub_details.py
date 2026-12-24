#!/usr/bin/env python3
"""100% read-only probe: inspect hccn_tool -h -g and query device 0's 8 CLOS ports (0/1,0/2,1/0..1/6)."""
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
import json, subprocess

def sh(cmd, timeout=10):
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except Exception as e:
        return -1, "", str(e)[:120]

_, hg, _ = sh("hccn_tool -h -g 2>&1")
ports = [(0,1),(0,2),(1,0),(1,1),(1,2),(1,3),(1,5),(1,6)]
links = {}
stats = {}
for u, p in ports:
    _, out, err = sh(f"hccn_tool -g -link -i 0 -u {u} -p {p} 2>&1")
    links[f"{u}/{p}"] = (out or err).replace("\n", " ; ")[:160]
_, s0, e0 = sh("hccn_tool -g -stat -i 0 -u 0 -p 1 2>&1")
_, s1, e1 = sh("hccn_tool -g -stat -i 0 -u 1 -p 0 2>&1")
_, sp0, _ = sh("hccn_tool -g -speed -i 0 -u 0 -p 1 2>&1")
_, sp1, _ = sh("hccn_tool -g -speed -i 0 -u 1 -p 0 2>&1")
print("__MA_JSON__" + json.dumps({
    "hg": hg[:2200],
    "links": links,
    "stat_0_1": (s0 or e0)[:900],
    "stat_1_0": (s1 or e1)[:900],
    "speed_0_1": sp0[:200],
    "speed_1_0": sp1[:200],
}))
"""
    rep = mw.run_entry_python(parsed["entry"], key_file, remote_py, timeout=45, ssh_bin=ssh_bin)
    print("HG=" + str(rep.get("hg") or "").replace("\n", " | "))
    print("LINKS=" + json.dumps(rep.get("links"), ensure_ascii=False))
    print("SPEED_0_1=" + str(rep.get("speed_0_1")).replace("\n", " | "))
    print("SPEED_1_0=" + str(rep.get("speed_1_0")).replace("\n", " | "))
    print("STAT_0_1=" + str(rep.get("stat_0_1")).replace("\n", " | "))
    print("STAT_1_0=" + str(rep.get("stat_1_0")).replace("\n", " | "))


if __name__ == "__main__":
    main()

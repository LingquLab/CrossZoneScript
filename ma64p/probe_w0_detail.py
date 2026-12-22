import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MA = os.path.join(HERE, "modelarts_workers.py")
JOB = os.path.join(HERE, "job_page.txt")

def run_py(args, timeout=90):
    p = subprocess.run([sys.executable, MA] + args, capture_output=True, text=True, timeout=timeout)
    return {"rc": p.returncode, "out": p.stdout[-6000:], "err": p.stderr[-1000:]}

res = {}
# 1. Inspect worker-0 env, SFS Turbo, TileXR, CANN, rootinfo, and actual npu-smi process table
w0_cmd = (
    "set +e; "
    "echo '===NPU_PROCS==='; npu-smi info 2>/dev/null | tail -n 16; "
    "echo '===SFS_ROOT==='; ls -la /mnt/sfsturbo 2>/dev/null | head -n 30; "
    "echo '===SFS_TILEXR==='; ls -la /mnt/sfsturbo/tilexr /mnt/sfsturbo/tilexr/shared /mnt/sfsturbo/tilexr/shared/pkgs /mnt/sfsturbo/tilexr/workspaces 2>/dev/null | head -n 60; "
    "echo '===SFS_DEEP==='; find /mnt/sfsturbo/tilexr -maxdepth 4 \\( -name 'libtile-comm.so' -o -name 'set_env.sh' -o -name '*rootinfo*' -o -name 'DeepGEMM-Ascend*' -o -name 'full5_distributed_host' \\) 2>/dev/null | head -n 40; "
    "echo '===LOCAL_CANN==='; ls -ld /usr/local/Ascend/cann* /usr/local/Ascend/ascend-toolkit/* 2>/dev/null; "
    "echo '===COMPILERS==='; command -v bisheng g++ python3 git; g++ --version | head -n 1; bisheng --version 2>&1 | head -n 2; "
    "echo '===NET_IF==='; ip -4 -o addr show 2>/dev/null | grep -v 127.0.0.1 | head -n 12; "
    "echo '===RANK_TABLE==='; ls -la /user/config /etc/hccn.conf 2>/dev/null; head -n 15 /etc/hccn.conf 2>/dev/null"
)
r = run_py(["exec", "--input", JOB, "--workers", "worker-0", "--json", "--cmd", w0_cmd], timeout=60)
try:
    j = json.loads(r["out"])
    res["w0_stdout"] = j["workers"][0]["stdout"] if j.get("workers") else r
except Exception:
    res["w0_raw"] = r

# 2. Initialize conflict-free hybrid workspace for d00943142
iw = run_py(["init-workspace", "--input", JOB, "--user", "d00943142", "--json"], timeout=90)
try:
    res["init_workspace"] = json.loads(iw["out"])
except Exception:
    res["init_workspace"] = iw

print(json.dumps(res, ensure_ascii=False))

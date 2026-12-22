import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MA = os.path.join(HERE, "modelarts_workers.py")
JOB = os.path.join(HERE, "job_page.txt")

def run_py(args, timeout=90):
    p = subprocess.run([sys.executable, MA] + args, capture_output=True, text=True, timeout=timeout)
    return {"rc": p.returncode, "out": p.stdout[-4000:], "err": p.stderr[-1500:]}

res = {}
# 1. Connect & discover all 8 workers (read-only)
c = run_py(["connect", "--input", JOB, "--json"], timeout=90)
try:
    res["connect"] = json.loads(c["out"])
except Exception:
    res["connect"] = c

# 2. Inspect worker-0 SFS Turbo, CANN, TileXR, rootinfo, compilers, network
w0_cmd = (
    "set +e; "
    "echo '===SFS_ROOT==='; ls -la /mnt/sfsturbo 2>/dev/null | head -n 25; "
    "echo '===SFS_TILEXR==='; ls -la /mnt/sfsturbo/tilexr /mnt/sfsturbo/tilexr/shared /mnt/sfsturbo/tilexr/shared/pkgs /mnt/sfsturbo/tilexr/workspaces 2>/dev/null | head -n 50; "
    "echo '===TILEXR_SO==='; find /mnt/sfsturbo/tilexr /usr/local /opt /home/ma-user -maxdepth 5 -name 'libtile-comm.so' 2>/dev/null | head -n 20; "
    "echo '===CANN==='; ls -ld /usr/local/Ascend/cann* /mnt/sfsturbo/tilexr/shared/*cann* /mnt/sfsturbo/tilexr/workspaces/*/installs/* /mnt/sfsturbo/tilexr/workspaces/*/repos/* 2>/dev/null | head -n 35; "
    "echo '===COMPILERS==='; which bisheng g++ python3 git 2>/dev/null; g++ --version 2>/dev/null | head -n 1; bisheng --version 2>/dev/null | head -n 2; "
    "echo '===NET_IF==='; ip -4 -o addr show 2>/dev/null | grep -v 127.0.0.1 | head -n 12; "
    "echo '===ROOTINFO==='; ls -la /user/config /etc/hccn.conf 2>/dev/null | head -n 10; find /mnt/sfsturbo/tilexr -maxdepth 4 -name '*rootinfo*' 2>/dev/null | head -n 10"
)
res["w0_env"] = run_py(["exec", "--input", JOB, "--workers", "0", "--json", "--cmd", w0_cmd], timeout=60)

# 3. Quick read-only NPU process check across all 8 workers
npu_cmd = "set +e; h=$(hostname); cnt=$(ls -1 /dev/davinci[0-9]* 2>/dev/null | wc -l); busy=$(npu-smi info 2>/dev/null | awk '/Process id/{flag=1;next} flag && /\\|/{print}' | grep -v 'No running processes' | grep -E '[0-9]+' | wc -l); echo \"$h npus=$cnt busy_lines=$busy\""
res["all_workers_npu"] = run_py(["exec", "--input", JOB, "--json", "--cmd", npu_cmd], timeout=60)

print(json.dumps(res, ensure_ascii=False))

#!/usr/bin/env python3
"""Read-only diagnostic iter 2 on ModelArts e43a18c5: check rank_0.out/err, superpod IDs of all 16 workers, and TileXR SDK."""
from __future__ import annotations
import base64, json, re, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
import modelarts_workers as ma  # noqa: E402

ENTRY_HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
ENTRY_PORT = 31215
KEY_PAIR = "public_huabei3_fp8"

def clean(s: str) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s.replace("\r\n", "\n").replace("\r", "\n"))

def ssh_run(target_cmd: str, host: str = "", port: int = 2222, timeout: int = 30) -> tuple[int, str, str]:
    ssh_bin = ma.find_openssh_tool("ssh") or "ssh"
    key_file = ma.find_private_key(KEY_PAIR, [Path.home() / ".ssh", Path.home(), Path.cwd()])
    if not host:
        args = [ssh_bin, "-i", str(key_file), "-p", str(ENTRY_PORT),
                "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
                "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
                f"root@{ENTRY_HOST}", target_cmd]
    else:
        proxy = f'"{ssh_bin}" -i "{key_file}" -p {ENTRY_PORT} -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=10 -W %h:%p root@{ENTRY_HOST}'
        args = [ssh_bin, "-i", str(key_file), "-p", str(port),
                "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
                "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
                "-o", f"ProxyCommand={proxy}", f"root@{host}", target_cmd]
    p = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return p.returncode, p.stdout, p.stderr

def main() -> int:
    sh = r"""
echo "=== RANK0_OUT ==="
cat /tmp/tilexr/admin/logs/x1e43a_M0_wt_bal_all/rank_0.out 2>&1 | head -n 40
echo "=== RANK0_ERR ==="
cat /tmp/tilexr/admin/logs/x1e43a_M0_wt_bal_all/rank_0.err 2>&1 | head -n 40
echo "=== RANK1_ERR ==="
cat /tmp/tilexr/admin/logs/x1e43a_M0_wt_bal_all/rank_1.err 2>&1 | head -n 25
echo "=== CANN_AND_DRIVER ==="
cat /usr/local/Ascend/ascend-toolkit/latest/aarch64-linux/ascend_toolkit_install.info 2>/dev/null || true
npu-smi info -t usages -i 0 2>&1 | head -n 5 || true
echo "=== URMA_EID ==="
urma_admin show 2>/dev/null | head -n 20 || true
echo "=== HCCN_IP ==="
hccn_tool -i 0 -ip -g 2>/dev/null || true
hccn_tool -i 0 -super_pod -g 2>/dev/null || true
echo "=== SSH_CONFIG ==="
grep -E "^Host |HostName " /root/.ssh/config 2>/dev/null | head -n 36 || true
"""
    b = base64.b64encode(sh.encode()).decode()
    rc, out, _ = ssh_run(f"python3 -c 'import base64,subprocess; subprocess.run([\"bash\",\"-c\",base64.b64decode(\"{b}\").decode()])'", timeout=45)
    # Strip banner
    idx = out.find("entering them in the command line.\n")
    if idx >= 0:
        out = out[idx + len("entering them in the command line.\n"):]

    # Query hccn_tool / urma_admin EID on worker-0..15 via /root/.ssh/config or pod DNS
    sp_py = r"""
import os, subprocess
h = os.uname().nodename
eid = subprocess.run("urma_admin show 2>/dev/null | grep -E 'eid|ub' | head -n 3", shell=True, capture_output=True, text=True).stdout.strip().replace("\n", "; ")
ip = subprocess.run("hccn_tool -i 0 -ip -g 2>/dev/null | head -n 2", shell=True, capture_output=True, text=True).stdout.strip().replace("\n", "; ")
sp = subprocess.run("hccn_tool -i 0 -super_pod -g 2>/dev/null | head -n 3", shell=True, capture_output=True, text=True).stdout.strip().replace("\n", "; ")
hip = subprocess.run("hostname -I", shell=True, capture_output=True, text=True).stdout.strip().split()
print("__N__" + f"{h} | hip={hip[0] if hip else ''} | sp={sp} | ip={ip} | eid={eid[:120]}")
"""
    b_sp = base64.b64encode(sp_py.encode()).decode()
    sp_cmd = f"python3 -c 'import base64; exec(base64.b64decode(\"{b_sp}\").decode())'"
    targets = [
        ("worker-0", ""),
        ("worker-1", "12.16.19.207"),
        ("worker-2", "12.16.26.101"),
        ("worker-3", "12.16.14.31"),
        ("worker-8", "12.16.12.135"),
        ("worker-9", "12.16.54.53"),
        ("worker-10", "12.16.32.14"),
        ("worker-11", "12.16.38.0"),
    ]
    def one(item):
        name, ip = item
        rc2, o2, _ = ssh_run(sp_cmd, host=ip, port=2222, timeout=20)
        i = o2.find("__N__")
        return name, (o2[i+5:].splitlines()[0] if i >= 0 else f"rc={rc2}")
    with ThreadPoolExecutor(max_workers=8) as ex:
        nodes_info = dict(ex.map(one, targets))

    print(clean(json.dumps({
        "ok": True,
        "w0_out": out[:4500],
        "nodes_info": nodes_info,
    }, ensure_ascii=False, indent=2)))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())

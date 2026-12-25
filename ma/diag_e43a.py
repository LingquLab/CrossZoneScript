#!/usr/bin/env python3
"""Read-only diagnostic on ModelArts e43a18c5: inspect saved M0_wt_bal stderr/plog + superpod_id on workers."""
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
    diag_sh = r"""
echo "=== LOGS_W0 ==="
ls -lh /tmp/tilexr/admin/logs/x1e43a_M0_wt_bal_all/ 2>&1 || true
echo "=== RANK0_OUT ==="
tail -n 30 /tmp/tilexr/admin/logs/x1e43a_M0_wt_bal_all/rank_0.out 2>&1 || true
echo "=== RANK0_ERR ==="
tail -n 30 /tmp/tilexr/admin/logs/x1e43a_M0_wt_bal_all/rank_0.err 2>&1 || true
echo "=== RANK1_ERR ==="
tail -n 25 /tmp/tilexr/admin/logs/x1e43a_M0_wt_bal_all/rank_1.err 2>&1 || true
echo "=== PLOG_ERR ==="
grep -rn "ERROR\|AICORE\|EZ2001\|urma\|UDMA\|exception\|timeout" /tmp/tilexr/admin/plog/ 2>/dev/null | head -n 25 || true
echo "=== SUPERPOD_INFO ==="
npu-smi info -t topo 2>&1 | head -n 5 || true
python3 -c '
import glob, subprocess
for cmd in ["npu-smi info -t board -i 0 | grep -iE \"super|pod|chassis|slot\"", "cat /etc/hccn.conf 2>/dev/null | head -n 5", "urma_admin show 2>/dev/null | head -n 10", "env | grep -iE \"SUPER|POD|GROUP|RANK|SERVER\""]:
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    if r.stdout.strip():
        print("CMD:", cmd)
        print(r.stdout.strip()[:300])
'
"""
    b = base64.b64encode(diag_sh.encode()).decode()
    rc, out, err = ssh_run(f"python3 -c 'import base64,subprocess; subprocess.run([\"bash\",\"-c\",base64.b64decode(\"{b}\").decode()])'", timeout=45)
    # Also check superpod/chassis on worker-0..3 and worker-8..11 via /root/.ssh/config or pod IPs
    ips = [
        ("worker-0", ""),
        ("worker-1", "12.16.19.207"),
        ("worker-2", "12.16.26.101"),
        ("worker-3", "12.16.14.31"),
        ("worker-8", "12.16.12.135"),
        ("worker-9", "12.16.54.53"),
        ("worker-10", "12.16.32.14"),
        ("worker-11", "12.16.38.0"),
    ]
    sp_cmd = "python3 -c 'import os,subprocess; h=os.uname().nodename; r=subprocess.run(\"npu-smi info -t board -i 0\",shell=True,capture_output=True,text=True).stdout; ls=[l.strip() for l in r.splitlines() if any(k in l.lower() for k in (\"super\",\"pod\",\"server\",\"chassis\"))]; print(\"__SP__\"+h+\"|\"+\"; \".join(ls))'"
    def one_sp(item):
        name, ip = item
        rc2, o2, _ = ssh_run(sp_cmd, host=ip, port=2222, timeout=20)
        idx = o2.find("__SP__")
        return name, (o2[idx+6:].splitlines()[0] if idx >= 0 else f"rc={rc2}")
    with ThreadPoolExecutor(max_workers=8) as ex:
        sp_res = dict(ex.map(one_sp, ips))
    print(clean(json.dumps({
        "ok": True,
        "w0_diag": out[-6000:],
        "superpods": sp_res,
    }, ensure_ascii=False, indent=2)))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())

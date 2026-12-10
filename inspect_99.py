import logging
import os
import subprocess
import sys
import time
from pathlib import Path
import paramiko

logging.getLogger('paramiko').disabled = True
logging.getLogger('paramiko.transport').disabled = True


def connect_99():
    ps = r"""$ErrorActionPreference = 'Stop'
$path = Join-Path $env:LOCALAPPDATA 'MegaMoEBridge/credential.xml'
$cred = Import-Clixml -LiteralPath $path
$user = $cred.UserName; if ([string]::IsNullOrEmpty($user)) { $user = 'root' }
$pwd = $cred.GetNetworkCredential().Password
$ub = [Text.Encoding]::UTF8.GetBytes($user)
$pb = [Text.Encoding]::UTF8.GetBytes($pwd)
try {
  $s = [Console]::OpenStandardOutput()
  $s.Write($ub, 0, $ub.Length); $s.WriteByte(0); $s.Write($pb, 0, $pb.Length)
} finally {
  [Array]::Clear($ub, 0, $ub.Length); [Array]::Clear($pb, 0, $pb.Length)
}
"""
    res = subprocess.run(
        ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', ps],
        capture_output=True,
        timeout=15,
    )
    if res.returncode != 0:
        sys.stderr.write(res.stderr.decode('utf-8', 'replace')[-1500:])
        sys.exit(res.returncode)
    user_b, secret_b = res.stdout.split(b'\x00', 1)
    username, secret = user_b.decode('utf-8'), secret_b.decode('utf-8')

    client = paramiko.SSHClient()
    for kf in (
        Path.home() / '.ssh/known_hosts',
        Path(os.environ.get('ProgramData', 'C:/ProgramData')) / 'ssh/ssh_known_hosts',
    ):
        if kf.is_file():
            client.load_system_host_keys(str(kf))
    client.set_missing_host_key_policy(paramiko.RejectPolicy())

    for attempt in range(1, 4):
        try:
            client.connect(
                '141.61.94.99',
                username=username,
                password=secret,
                look_for_keys=False,
                allow_agent=False,
                timeout=10,
                banner_timeout=10,
                auth_timeout=10,
            )
            break
        except Exception as e:
            if attempt == 3:
                sys.stderr.write(f'SSH connect failed ({type(e).__name__}): {e}\n')
                sys.exit(2)
            time.sleep(3)
    client.get_transport().set_keepalive(15)
    return client


REMOTE_SCRIPT = r"""set -u
BASE=/mnt/share/t00953803
HOSTS=(141.61.94.99 141.61.94.103 141.61.94.107 141.61.94.111 141.61.94.139 141.61.94.143 141.61.94.147 141.61.94.151)

echo "=== NPU_STATUS ==="
for h in "${HOSTS[@]}"; do
  p=$(timeout 8 bash "$BASE/PR14-Y6YnPvaW/ssh_node.sh" "$h" 'npu-smi info 2>/dev/null | awk "/^\|[[:space:]]*[0-7][[:space:]]*\|[[:space:]]*[0-9]+[[:space:]]*\|/ {c++} END {print c+0}"' 2>/dev/null | tail -n 1 || echo ERR)
  echo "$h: procs=$p"
done

echo "=== SHARE_DIRS ==="
ls -1 "$BASE" 2>/dev/null | head -n 60

echo "=== HOST_CANN ==="
ls -d /usr/local/Ascend/cann-* 2>/dev/null || true
which python3 cmake git 2>/dev/null || true
python3 --version 2>/dev/null || true

echo "=== PR14_DIR ==="
ls -1 "$BASE/PR14-Y6YnPvaW" 2>/dev/null | head -n 60

echo "=== CONTAINERS ==="
docker ps -a --format '{{.Names}} {{.Status}}' 2>/dev/null | grep -E 'deepep|tile|urma' || true

echo "=== TILEXR_DIRS ==="
for d in "$BASE"/TileXR* "$BASE"/tilexr*; do
  if [ -d "$d" ]; then
    echo "--- $d ---"
    git -C "$d" log -n 1 --oneline 2>/dev/null || true
    ls -1 "$d" 2>/dev/null | head -n 20
  fi
done

echo "=== ACTIVE_RUNNERS ==="
ps -ef | grep -E 'wait_all_idle|run_stage_merge|run_dispatch|bench_dispatch_stage0|urma_bench' | grep -v grep | head -n 20 || true
"""


def main():
    client = connect_99()
    try:
        stdin, stdout, stderr = client.exec_command('bash -s', timeout=75)
        stdin.write(REMOTE_SCRIPT)
        stdin.channel.shutdown_write()
        out = stdout.read().decode('utf-8', 'replace')
        err = stderr.read().decode('utf-8', 'replace')
        rc = stdout.channel.recv_exit_status()
        if rc != 0:
            sys.stderr.write((err or out)[-2500:])
            sys.exit(rc)
        print(out[:60000], end='')
    finally:
        client.close()


if __name__ == '__main__':
    main()

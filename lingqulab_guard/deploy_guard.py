"""Deploy lingqulab-npu-guard.sh to Pod-C 8 hosts and lingqulab-podc-guard.sh to Jump-53 (do NOT start)."""
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent


def ssh_exe():
    p = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'System32/OpenSSH/ssh.exe'
    return str(p) if p.is_file() else (shutil.which('ssh') or 'ssh')


JUMP_DEPLOY = r'''from concurrent.futures import ThreadPoolExecutor
import base64, hashlib, json, os, pathlib, subprocess

podc_ctl_bytes = base64.b64decode(J_CTL_B64)
host_guard_bytes = base64.b64decode(J_HOST_B64)
assert hashlib.sha256(podc_ctl_bytes).hexdigest() == J_CTL_SHA
assert hashlib.sha256(host_guard_bytes).hexdigest() == J_HOST_SHA

ctl_path = pathlib.Path('/home/hzy/lingqulab-podc-guard.sh')
ctl_path.parent.mkdir(parents=True, exist_ok=True)
ctl_path.write_bytes(podc_ctl_bytes)
os.chmod(ctl_path, 0o755)
p_chk = subprocess.run(['bash', '-n', str(ctl_path)], capture_output=True, text=True, timeout=10)
assert p_chk.returncode == 0, 'jump bash -n failed: ' + (p_chk.stderr or '')

HOST_INSTALL = r"""
import base64, hashlib, json, os, pathlib, subprocess
data = base64.b64decode(H_B64)
assert hashlib.sha256(data).hexdigest() == H_SHA
dst = pathlib.Path('/usr/local/sbin/lingqulab-npu-guard.sh')
dst.parent.mkdir(parents=True, exist_ok=True)
dst.write_bytes(data)
os.chmod(dst, 0o755)
p = subprocess.run(['bash', '-n', str(dst)], capture_output=True, text=True, timeout=10)
assert p.returncode == 0, 'bash -n failed: ' + (p.stderr or '')
st = subprocess.run([str(dst), 'status'], capture_output=True, text=True, timeout=10)
assert st.returncode == 0, 'status failed: ' + (st.stderr or '')
print(json.dumps({'path': str(dst), 'sha256': H_SHA, 'status': st.stdout.strip()}))
""".replace('H_B64', repr(J_HOST_B64)).replace('H_SHA', repr(J_HOST_SHA))

HOSTS = ['7.248.102.' + str(i) for i in range(57, 65)]


def deploy_one(h):
    p = subprocess.run(
        ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8', 'root@' + h, 'python3 -B -'],
        input=HOST_INSTALL, capture_output=True, text=True, timeout=30,
    )
    if p.returncode != 0:
        return h, {'ok': False, 'error': (p.stderr or p.stdout or '')[-400:]}
    return h, {'ok': True, **json.loads(p.stdout)}


with ThreadPoolExecutor(max_workers=8) as ex:
    host_res = dict(ex.map(deploy_one, HOSTS))

ctl_st = subprocess.run([str(ctl_path), 'status'], capture_output=True, text=True, timeout=30)
assert ctl_st.returncode == 0, 'ctl status failed: ' + (ctl_st.stderr or '')
all_ok = all(v.get('ok') and v.get('status') == 'STOPPED' for v in host_res.values())
print(json.dumps({
    'pass_': all_ok,
    'jump_controller': str(ctl_path),
    'jump_controller_sha256': J_CTL_SHA,
    'host_script': '/usr/local/sbin/lingqulab-npu-guard.sh',
    'host_script_sha256': J_HOST_SHA,
    'hosts': host_res,
    'ctl_status_output': ctl_st.stdout.strip().splitlines(),
}, ensure_ascii=False))
raise SystemExit(0 if all_ok else 1)
'''


def main():
    # Normalize to LF in case Green PC checked out with CRLF
    ctl_raw = (HERE / 'lingqulab-podc-guard.sh').read_bytes().replace(b'\r\n', b'\n')
    host_raw = (HERE / 'lingqulab-npu-guard.sh').read_bytes().replace(b'\r\n', b'\n')
    ctl_b64 = base64.b64encode(ctl_raw).decode('ascii')
    host_b64 = base64.b64encode(host_raw).decode('ascii')
    ctl_sha = hashlib.sha256(ctl_raw).hexdigest()
    host_sha = hashlib.sha256(host_raw).hexdigest()
    src = (
        JUMP_DEPLOY
        .replace('J_CTL_B64', repr(ctl_b64))
        .replace('J_HOST_B64', repr(host_b64))
        .replace('J_CTL_SHA', repr(ctl_sha))
        .replace('J_HOST_SHA', repr(host_sha))
    )
    p = subprocess.run(
        [
            ssh_exe(), '-T',
            '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
            '-p', '8120', 'root@7.221.134.132', 'python3 -B -',
        ],
        input=src, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=90,
    )
    if p.returncode != 0:
        sys.stderr.write((p.stderr or '')[-1200:] + '\n' + (p.stdout or '')[-800:])
        return p.returncode
    sys.stdout.write(p.stdout)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

"""Existing Windows OpenSSH/public-key transport from the cited session; never exports key material."""
import os, pathlib, shutil, subprocess
def find_ssh(host):
    windir = os.environ.get('WINDIR') or 'C:\\Windows'
    win_ssh = pathlib.Path(windir) / 'System32' / 'OpenSSH' / 'ssh.exe'
    exes = [str(win_ssh)] if win_ssh.is_file() else []
    w = shutil.which('ssh')
    if w and os.path.isfile(w) and all((os.path.normcase(os.path.abspath(w)) != os.path.normcase(os.path.abspath(e)) for e in exes)):
        exes.append(w)
    keys = []
    for base in (os.environ.get('USERPROFILE'), os.path.expanduser('~')):
        if not base:
            continue
        d = pathlib.Path(base) / '.ssh'
        for name in ('id_ed25519_deploy', 'id_ed25519', 'id_rsa'):
            p = d / name
            if p.is_file() and str(p) not in keys:
                keys.append(str(p))
    opts = ['-T', '-o', 'BatchMode=yes', '-o', 'PreferredAuthentications=publickey', '-o', 'StrictHostKeyChecking=accept-new', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=4']
    for exe in exes:
        for k in keys:
            pref = [exe, *opts, '-i', k, '-o', 'IdentitiesOnly=yes', f'root@{host}']
            if subprocess.run([*pref, 'true'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15).returncode == 0:
                return pref
    raise RuntimeError(f'SSH failed for {host}')

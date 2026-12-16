"""Read-only probe of Pod-C deepep_test spec, /share image/P257 assets, Pod-A/B images, bond0.700, disk, and Pod-A port 23100."""
import subprocess
import sys

import common

JUMP_PROBE = r'''from concurrent.futures import ThreadPoolExecutor
import json
import os
import subprocess

PORTS = {'7.248.102.53': '2222'}


def ssh_run(host, script, timeout=25):
    cmd = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8']
    if host in PORTS:
        cmd += ['-p', PORTS[host]]
    cmd += ['root@' + host, 'python3 -B -']
    p = subprocess.run(cmd, input=script, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


# 1. Inspect Pod-C .57 deepep_test full config
C57_SPEC = r"""import json, os, subprocess
p = subprocess.run(['docker', 'inspect', 'deepep_test'], capture_output=True, text=True, timeout=12)
info = json.loads(p.stdout)[0]
hc = info['HostConfig']
cfg = info['Config']
out = {
    'image': cfg.get('Image'),
    'image_id': info.get('Image', '')[:19],
    'cmd': cfg.get('Cmd'),
    'entrypoint': cfg.get('Entrypoint'),
    'net': hc.get('NetworkMode'),
    'ipc': hc.get('IpcMode'),
    'priv': hc.get('Privileged'),
    'shm_size': hc.get('ShmSize'),
    'cap_add': hc.get('CapAdd'),
    'binds': hc.get('Binds'),
    'devices': [d.get('PathOnHost') + '->' + d.get('PathInContainer') for d in (hc.get('Devices') or [])[:20]],
    'mounts': [f"{m.get('Type')}:{m.get('Source')}->{m.get('Destination')}" for m in (info.get('Mounts') or [])],
}
p2 = subprocess.run(['docker', 'exec', 'deepep_test', 'bash', '-c',
                     'ls -ld /usr/local/Ascend/cann-9.3.0.P257 /usr/local/Ascend/cann-9.3.0.P257/set_env.sh /etc/hixlep /lib/route.conf 2>&1; readlink -f /usr/local/Ascend/cann-9.3.0.P257 2>&1'],
                    capture_output=True, text=True, timeout=12)
out['p257_inside'] = p2.stdout.strip()
print(json.dumps(out))
"""

# 2. Check /share assets from jump host (.53)
print('=== /share ASSETS ===')
for d in ['/share/deepep-test-r207-fydzY3or', '/share/images', '/share/docker-image-backup-20261211', '/share/deepep-env-transfer-20261210', '/share/hzy-test-runs']:
    if os.path.isdir(d):
        items = sorted(os.listdir(d))[:25]
        print(f'{d}: {items}')
    else:
        print(f'{d}: MISSING')
p_find = subprocess.run(['bash', '-c', 'ls -lh /share/deepep-test-r207-fydzY3or/* /share/images/* /share/docker-image-backup-20261211/* 2>/dev/null | head -n 40'],
                        capture_output=True, text=True, timeout=15)
if p_find.stdout.strip():
    print('--- details ---')
    print(p_find.stdout.strip())

# 3. Inspect Pod-C .57 deepep_test
print('\n=== Pod-C .57 deepep_test SPEC ===')
rc, out, err = ssh_run('7.248.102.57', C57_SPEC, timeout=25)
print(out.strip() if rc == 0 else f'ERR rc={rc}: {err[-300:]}')

# 4. Check Pod-A (.53-.56) & Pod-B (.65-.68): docker images matching r207/b063, df /, bond0.700, port 23100
HOST_CHK = r"""import json, subprocess
p_img = subprocess.run(['docker', 'images', '--format', '{{.Repository}}:{{.Tag}}|{{.ID}}'],
                       capture_output=True, text=True, timeout=12)
imgs = [l for l in (p_img.stdout or '').splitlines() if any(k in l for k in ('1202-r207', '132313aa', '20261130-r210', 'fbf4704a', '68bd8058', 'a-ep64'))]
p_df = subprocess.run(['df', '-BG', '--output=avail,pcent,target', '/', '/var/lib/docker'],
                      capture_output=True, text=True, timeout=10)
p_ip = subprocess.run(['bash', '-c', 'ip -4 -o addr show bond0.700 2>/dev/null || ip -4 -o addr show | grep 7.248.102'],
                      capture_output=True, text=True, timeout=10)
p_ss = subprocess.run(['bash', '-c', 'ss -tlnp 2>/dev/null | grep -E ":23100\\b" || true'],
                      capture_output=True, text=True, timeout=10)
print(json.dumps({
    'imgs': imgs,
    'df': [l.strip() for l in (p_df.stdout or '').splitlines()[1:]],
    'nic': (p_ip.stdout or '').strip()[:140],
    'p23100': (p_ss.stdout or '').strip()[:140],
}))
"""

hosts = ['7.248.102.53', '7.248.102.54', '7.248.102.55', '7.248.102.56',
         '7.248.102.65', '7.248.102.66', '7.248.102.67', '7.248.102.68']


def one(h):
    rc, o, e = ssh_run(h, HOST_CHK, timeout=20)
    return h, json.loads(o) if rc == 0 and o.strip() else {'err': f'rc={rc} {e[-150:]}'}


with ThreadPoolExecutor(max_workers=8) as pool:
    rows = list(pool.map(one, hosts))

print('\n=== Pod-A & Pod-B HOSTS READY-CHECK ===')
for h, d in rows:
    print(f'[{h}] {json.dumps(d, ensure_ascii=False)}')
'''


def main():
    p = subprocess.run(
        [
            common.ssh_exe(), '-T',
            '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
            '-p', '8120', 'root@7.221.134.132', 'python3 -B -',
        ],
        input=JUMP_PROBE,
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        timeout=90,
    )
    if p.returncode != 0:
        sys.stderr.write((p.stderr or '')[-1500:] + '\n')
        return p.returncode
    sys.stdout.write(p.stdout)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

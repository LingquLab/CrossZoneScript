"""Read-only probe of Pod-A/B/C containers, images, P257 toolchains, coordinator locks, and idle status."""
import subprocess
import sys

import common

JUMP_PROBE = r'''from concurrent.futures import ThreadPoolExecutor
import json
import os
import sqlite3
import subprocess

PODS = {
    'Pod-A': ['7.248.102.53', '7.248.102.54', '7.248.102.55', '7.248.102.56'],
    'Pod-B': ['7.248.102.65', '7.248.102.66', '7.248.102.67', '7.248.102.68'],
    'Pod-C': ['7.248.102.57', '7.248.102.58', '7.248.102.59', '7.248.102.60',
              '7.248.102.61', '7.248.102.62', '7.248.102.63', '7.248.102.64'],
}
PORTS = {'7.248.102.53': '2222'}


def ssh_run(host, script, timeout=25):
    cmd = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8']
    if host in PORTS:
        cmd += ['-p', PORTS[host]]
    cmd += ['root@' + host, 'python3 -B -']
    p = subprocess.run(cmd, input=script, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


HOST_QUICK = r"""import json, os, pathlib, sqlite3, subprocess
res = {}
p = subprocess.run(['docker', 'ps', '-a', '--format', '{{.Names}}|{{.Status}}|{{.Image}}'],
                   capture_output=True, text=True, timeout=12)
ctrs = []
for line in (p.stdout or '').splitlines():
    parts = line.split('|', 2)
    if len(parts) == 3:
        name, status, img = parts
        low = (name + ' ' + img).lower()
        if status.startswith('Up') or any(k in low for k in ('deepep', 'vllm', 'ascend', 'openeuler', 'cann', 'p257', 'megamoe')):
            ctrs.append(f'{name}({status})[{img}]')
res['ctrs'] = ctrs
st = os.statvfs('/dev/shm')
res['shm_free_gb'] = round(st.f_bavail * st.f_frsize / (1024 ** 3), 1)
dbp = pathlib.Path('/tmp/mindie-npu-coordinator/v1/coordinator.sqlite3')
if dbp.is_file():
    try:
        db = sqlite3.connect('file:' + str(dbp) + '?mode=ro', uri=True, timeout=3)
        term = {'released', 'cancelled', 'failed', 'expired', 'rejected', 'completed', 'succeeded'}
        act_t = [r for r in db.execute('SELECT * FROM tasks') if r[1] not in term] if False else [r[0] for r in db.execute('SELECT state FROM tasks') if r[0] not in term]
        act_h = [r[0] for r in db.execute('SELECT state FROM holds') if r[0] not in term]
        ports = db.execute('SELECT * FROM ports LIMIT 5').fetchall()
        pcnt = db.execute('SELECT COUNT(*) FROM ports').fetchone()[0]
        db.close()
        res['coord'] = {'active_tasks': len(act_t), 'active_holds': len(act_h), 'ports_count': pcnt, 'ports_sample': [str(x)[:120] for x in ports]}
    except Exception as exc:
        res['coord'] = {'err': str(exc)[:120]}
else:
    res['coord'] = None
root = pathlib.Path('/dev/shm/bs256-v5-vs-v0-profile64-20261216')
res['prof_ready'] = {
    'v5': (root / 'dual_v5/jit/prepared.json').is_file(),
    'v0': (root / 'm128_v0/jit/prepared.json').is_file(),
}
print(json.dumps(res))
"""

HOST_DEEP = r"""import json, os, pathlib, subprocess
out = {}
p_img = subprocess.run(['docker', 'images', '--format', '{{.Repository}}:{{.Tag}}|{{.ID}}|{{.Size}}'],
                       capture_output=True, text=True, timeout=12)
out['images'] = [l for l in (p_img.stdout or '').splitlines()[:30]]
out['host_ascend'] = sorted(os.listdir('/usr/local/Ascend')) if os.path.isdir('/usr/local/Ascend') else []
out['host_paths'] = {
    p: os.path.exists(p) for p in [
        '/etc/hixlep', '/lib/route.conf', '/dev/uburma', '/dev/ummu',
        '/home/hzy/test-runs/pr43-m128-podb-32p-p257-20261213/deps',
        '/usr/local/Ascend/cann-9.3.0.P257/set_env.sh',
    ]
}
share_hits = []
if os.path.isdir('/share'):
    for entry in sorted(os.listdir('/share')):
        low = entry.lower()
        if any(k in low for k in ('p257', 'cann', 'deepep', 'vllm', 'ascend', 'image', 'tar', 'deps', 'hzy')):
            share_hits.append('/share/' + entry)
out['share_hits'] = share_hits[:30]

p_ps = subprocess.run(['docker', 'ps', '-a', '--format', '{{.Names}}|{{.Status}}|{{.Image}}'],
                      capture_output=True, text=True, timeout=12)
inspected = []
host_shm_ino = os.stat('/dev/shm').st_ino
for line in (p_ps.stdout or '').splitlines():
    parts = line.split('|', 2)
    if len(parts) != 3:
        continue
    name, status, img = parts
    if name == 'usgvpn':
        continue
    running = status.startswith('Up')
    low = (name + ' ' + img).lower()
    if not running and not any(k in low for k in ('deepep', 'vllm', 'openeuler', 'p257')):
        continue
    rec = {'name': name, 'status': status, 'image': img}
    pi = subprocess.run(['docker', 'inspect', name], capture_output=True, text=True, timeout=12)
    if pi.returncode == 0:
        info = json.loads(pi.stdout)[0]
        rec['net'] = info['HostConfig'].get('NetworkMode')
        rec['priv'] = info['HostConfig'].get('Privileged')
        rec['mounts'] = [f"{m.get('Source')}->{m.get('Destination')}" for m in info.get('Mounts', [])[:16]]
    if running:
        inner = (
            "import importlib, json, os, shutil, sys\n"
            "d = {\n"
            "    'py': sys.version.split()[0],\n"
            "    'exe': sys.executable,\n"
            "    'shm_ino': os.stat('/dev/shm').st_ino,\n"
            "    'ascend': sorted(os.listdir('/usr/local/Ascend')) if os.path.isdir('/usr/local/Ascend') else [],\n"
            "    'p257': sorted(os.listdir('/usr/local/Ascend/cann-9.3.0.P257'))[:15] if os.path.isdir('/usr/local/Ascend/cann-9.3.0.P257') else [],\n"
            "    'checks': {p: os.path.exists(p) for p in [\n"
            "        '/usr/local/Ascend/cann-9.3.0.P257/set_env.sh',\n"
            "        '/usr/local/Ascend/cann-9.3.0.P257/bin/bisheng',\n"
            "        '/usr/local/Ascend/cann-9.3.0.P257/bin/ld.lld',\n"
            "        '/etc/hixlep', '/lib/route.conf', '/dev/uburma', '/dev/ummu',\n"
            "        '/home/hzy/test-runs/pr43-m128-podb-32p-p257-20261213/deps',\n"
            "    ]},\n"
            "    'gxx': shutil.which('g++'),\n"
            "}\n"
            "pkgs = {}\n"
            "for m in ('torch', 'torch_npu', 'tilelang', 'tvm_ffi'):\n"
            "    try:\n"
            "        mod = importlib.import_module(m)\n"
            "        pkgs[m] = getattr(mod, '__version__', 'OK')\n"
            "    except Exception as e:\n"
            "        pkgs[m] = 'ERR:' + type(e).__name__\n"
            "d['pkgs'] = pkgs\n"
            "print(json.dumps(d))\n"
        )
        pe = subprocess.run(['docker', 'exec', '-i', name, 'python3', '-B', '-'],
                            input=inner, capture_output=True, text=True, timeout=20)
        if pe.returncode == 0 and pe.stdout.strip():
            d = json.loads(pe.stdout)
            d['shm_shared'] = (d.get('shm_ino') == host_shm_ino)
            rec['inner'] = d
        else:
            rec['inner_err'] = (pe.stderr or pe.stdout or '')[-250:]
    inspected.append(rec)
    if len(inspected) >= 6:
        break
out['inspected'] = inspected
print(json.dumps(out))
"""

# 1. Idle status
p = subprocess.run(['timeout', '45', '/home/hzy/check-npu-status.sh'], capture_output=True, text=True, timeout=50)
snap = json.loads(p.stdout)
print('=== POD IDLE ===')
s = snap.get('summary', {})
print(f"checked_at={snap.get('checked_at')} total_idle={s.get('idle')}/{s.get('devices')} unknown={s.get('unknown')}")
for pod, info in snap.get('pod_summary', {}).items():
    ih = info.get('idle_hosts', [])
    print(f"{pod}: idle={info.get('idle')}/{info.get('hosts', 0)*8}P idle_hosts={len(ih)}/{info.get('hosts', 0)} {ih}")

# 2. All 16 hosts quick check
all_hosts = [(pod, h) for pod, hs in PODS.items() for h in hs]


def do_quick(item):
    pod, h = item
    try:
        rc, out, err = ssh_run(h, HOST_QUICK, timeout=25)
        if rc == 0 and out.strip():
            return pod, h, json.loads(out)
        return pod, h, {'err': f'rc={rc} {err[-200:]}'}
    except Exception as exc:
        return pod, h, {'err': str(exc)[:200]}


with ThreadPoolExecutor(max_workers=16) as pool:
    qres = list(pool.map(do_quick, all_hosts))

print('\n=== ALL 16 HOSTS QUICK ===')
for pod, h, info in qres:
    print(f'[{pod} {h}] shm={info.get("shm_free_gb")}G prof={info.get("prof_ready")} coord={info.get("coord")} ctrs={info.get("ctrs")} err={info.get("err")}')

# 3. Deep check on .53 (Pod-A), .65 (Pod-B), .57 (Pod-C)
print('\n=== DEEP CHECK (.53 Pod-A, .65 Pod-B, .57 Pod-C) ===')
for pod, h in [('Pod-A', '7.248.102.53'), ('Pod-B', '7.248.102.65'), ('Pod-C', '7.248.102.57')]:
    rc, out, err = ssh_run(h, HOST_DEEP, timeout=45)
    print(f'\n--- {pod} {h} (rc={rc}) ---')
    if rc == 0 and out.strip():
        d = json.loads(out)
        print('host_ascend:', d.get('host_ascend'))
        print('host_paths:', d.get('host_paths'))
        print('share_hits:', d.get('share_hits'))
        print('images:', d.get('images'))
        for rec in d.get('inspected', []):
            print('CTR:', json.dumps(rec, ensure_ascii=False))
    else:
        print('ERR:', err[-400:], out[-200:])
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
        timeout=120,
    )
    if p.returncode != 0:
        sys.stderr.write((p.stderr or '')[-1500:] + '\n')
        return p.returncode
    sys.stdout.write(p.stdout)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

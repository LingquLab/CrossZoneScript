"""备份并更新用户已确认的三台 ma 端口，再核对机器身份和 SSH 密钥路径；不读取密钥内容。"""
import argparse
import concurrent.futures
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess

PORTS = {'ma-0': 31848, 'ma-1': 32691, 'ma-2': 30752}
INSPECT = r'''
import importlib.metadata,json,os,pathlib,pwd,socket,subprocess,sys
root=pathlib.Path('/home/c00996840/ai/ArcVexa')
data={'hostname':socket.gethostname(),'boot_id':pathlib.Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
 'user':pwd.getpwuid(os.getuid()).pw_name,'python':sys.executable,'python_version':sys.version.split()[0],
 'root_exists':root.is_dir(),'mc2_entry_exists':(root/'workloads/mc2/api.py').is_file(),'packages':{}}
for n in ('.arcvexa/deployed-commit','.arcvexa/source-archive-sha256'):
 p=root/n;data[n]=p.read_text().strip()[:100] if p.is_file() else None
for n in ('torch','torch-npu','numpy'):
 try:data['packages'][n]=importlib.metadata.version(n)
 except importlib.metadata.PackageNotFoundError:data['packages'][n]=None
parent=root.parent
while not parent.exists():parent=parent.parent
data['existing_parent']=str(parent);data['parent_writable']=os.access(parent,os.W_OK)
try:data['sudo_available']=subprocess.run(['sudo','-n','true'],capture_output=True,timeout=4).returncode==0
except (OSError,subprocess.TimeoutExpired):data['sudo_available']=False
try:
 p=subprocess.run(['ip','-j','-4','addr','show'],capture_output=True,text=True,timeout=5)
 data['interfaces']=[{'name':x.get('ifname'),'ipv4':[a.get('local') for a in x.get('addr_info',[])]} for x in json.loads(p.stdout)] if p.returncode==0 else []
except (OSError,ValueError,subprocess.TimeoutExpired):data['interfaces']=[]
ascend=pathlib.Path('/usr/local/Ascend')
data['toolkits']=[{'path':str(p),'resolved':str(p.resolve())} for p in sorted(ascend.iterdir()) if p.name.startswith('cann') or p.name=='ascend-toolkit'] if ascend.is_dir() else []
print(json.dumps(data))
'''


def inspect(host):
    try:
        p = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
                            '-o', 'StrictHostKeyChecking=accept-new',
                            '-p', str(PORTS[host]), host, 'python3 -'], input=INSPECT.encode(),
                           capture_output=True, timeout=35)
        return {'host': host, 'port': PORTS[host], 'exit_code': p.returncode,
                'evidence': json.loads(p.stdout) if p.returncode == 0 else None,
                'error_tail': p.stderr.decode('utf-8', 'replace')[-1000:]}
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        return {'host': host, 'port': PORTS[host], 'error': type(e).__name__}


def update_config():
    config = Path.home() / '.ssh/config'
    raw = config.read_bytes()
    text = raw.decode('utf-8')
    newline = '\r\n' if b'\r\n' in raw else '\n'
    rows = text.splitlines(keepends=True)
    starts = [i for i, line in enumerate(rows) if re.match(r'^\s*(Host|Match)\s+', line, re.I)]
    starts.append(len(rows))
    edits = []
    found = set()
    for start, end in zip(starts, starts[1:]):
        match = re.match(r'^\s*Host\s+(.+?)\s*(?:#.*)?$', rows[start], re.I)
        if not match:
            continue
        names = match.group(1).split()
        selected = [n for n in names if n in PORTS]
        if not selected:
            continue
        # 不改写通配符、组合段或未知 Include 中的配置。
        assert len(names) == len(selected) == 1, 'Combined Host section requires separate review'
        name = selected[0]
        assert name not in found, 'Duplicate Host section requires separate review'
        found.add(name)
        block = rows[start:end]
        port_lines = [i for i, line in enumerate(block) if re.match(r'^\s*Port\s+', line, re.I)]
        assert len(port_lines) <= 1, 'Duplicate Port entries require separate review'
        if port_lines:
            block[port_lines[0]] = re.sub(r'(?i)^(\s*Port\s+)\d+', lambda m: m[1] + str(PORTS[name]), block[port_lines[0]])
        else:
            block.insert(1, '    Port ' + str(PORTS[name]) + newline)
        edits.append((start, end, block))
    assert found == set(PORTS), 'Expected three explicit Host sections not found; configuration preserved'
    for start, end, block in reversed(edits):
        rows[start:end] = block
    changed = ''.join(rows).encode('utf-8')
    if changed == raw:
        return {'updated': False, 'reason': 'already_current', 'path': str(config)}
    backup = config.with_name('config.arcvexa-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ') + '.bak')
    backup.write_bytes(raw)
    assert config.read_bytes() == raw, 'SSH configuration changed concurrently; preserved'
    temporary = config.with_name('config.arcvexa-new.tmp')
    with temporary.open('xb') as stream:
        stream.write(changed)
    os.replace(temporary, config)
    return {'updated': True, 'path': str(config), 'backup': str(backup)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge 参数文件；使用用户确认的端口映射')
    parser.parse_args()
    config = update_config()
    resolved = []
    for host in PORTS:
        p = subprocess.run(['ssh', '-G', host], capture_output=True, text=True, timeout=8)
        record = {'host': host, 'identity_files': []}
        for line in p.stdout.splitlines():
            pair = line.split(None, 1)
            if len(pair) != 2:
                continue
            key, value = pair
            if key in ('hostname', 'port', 'user', 'identitiesonly'):
                record[key] = value
            elif key == 'identityfile':
                path = Path(os.path.expandvars(value)).expanduser()
                record['identity_files'].append({'path': str(path), 'exists': path.is_file()})
        resolved.append(record)
    assert all(int(r.get('port', 0)) == PORTS[r['host']] for r in resolved), 'Effective SSH ports differ from requested mapping'
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(inspect, PORTS))
    print(json.dumps({'ports': PORTS, 'hosts': results, 'ssh_config': config, 'resolved_configuration': resolved,
                      'workloads_launched': False, 'processes_signalled': False}))


if __name__ == '__main__':
    main()

"""Green-only, bounded readiness check of the sixteen user-selected NPUs."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import shlex
import shutil
import sys
import tempfile
import combine_deploy_ep16 as deploy

PROBE = r'''import concurrent.futures, hashlib, json, os, re, shutil, socket, subprocess, sys
from pathlib import Path
config = {'version': 1, 'defaults': {'devices': list(range(8)), 'probe_timeout_seconds': 12},
          'environments': [{'name': 'ep16-local', 'ssh': 'local'}]}
p = subprocess.run([sys.executable, '-c', checker, '-'], input=json.dumps(config),
                   capture_output=True, text=True, timeout=25)
try:
    occupancy = json.loads(p.stdout)
    state = occupancy.get('status', 'indeterminate')
except ValueError:
    state = 'indeterminate'
report = {'host': host, 'devices': list(range(8)), 'occupancy': state, 'npu_launched': False}
def health(device):
    try:
        p = subprocess.run(['npu-smi', 'info', '-t', 'health', '-i', str(device)],
                           capture_output=True, text=True, timeout=8)
        matches = re.findall(r'Health\s+(?:Status|Code)\s*:\s*([^\r\n]+)', p.stdout, re.I)
        return {'device': device, 'query_ok': p.returncode == 0,
                'health': [x.strip()[:48] for x in matches]}
    except (OSError, subprocess.TimeoutExpired):
        return {'device': device, 'query_ok': False, 'health': []}
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    report['health'] = list(pool.map(health, range(8)))
sdk = Path('/home/cyj/combine32-compare/install')
library = sdk / 'lib64/libtile-comm.so'
report['sdk'] = {'prefix': str(sdk), 'headers': (sdk/'include/tilexr/comm/api.h').is_file(),
                 'library': library.is_file(), 'sha256': hashlib.sha256(library.read_bytes()).hexdigest() if library.is_file() else None}
cann = Path('/usr/local/Ascend/ascend-toolkit/latest')
if not (cann/'bin/bisheng').is_file():
    cann = Path('/usr/local/Ascend/cann')
report['cann'] = {'path': str(cann.resolve()), 'compiler': (cann/'bin/bisheng').is_file()}
rootpath = Path(os.environ.get('TILEXR_UDMA_ROOTINFO_PATH') or '/etc/hccl_rootinfo.json')
ri = {'path': str(rootpath), 'exists': rootpath.is_file(), 'valid': False}
def objects(value, key):
    if isinstance(value, dict):
        if key in value:
            yield value
        for child in value.values():
            yield from objects(child, key)
    elif isinstance(value, list):
        for child in value:
            yield from objects(child, key)
try:
    data = json.loads(rootpath.read_text())
    devices = list(objects(data, 'device_id'))
    ids = [int(d['device_id']) for d in devices]
    localids = [int(d['local_id']) for d in devices]
    eids = [list(objects(d, 'addr')) for d in devices]
    topo = next(objects(data, 'topo_file_path'))['topo_file_path']
    ri.update(device_count=len(ids), local_id_count=len(set(localids)),
              eid_counts=[len(x) for x in eids], topology_exists=Path(topo).is_file())
    ri['valid'] = (len(ids) == 8 and len(set(ids)) == 8 and len(set(localids)) == 8
                   and all(eids) and Path(topo).is_file()
                   and all(isinstance(x.get('addr'), str) and re.fullmatch('[0-9a-fA-F]{32}', x['addr'])
                           and isinstance(x.get('ports'), list) and bool(x['ports'])
                           for group in eids for x in group))
except (OSError, ValueError, KeyError, StopIteration, TypeError):
    pass
report['rootinfo'] = ri
try:
    with socket.socket() as s:
        s.bind(('0.0.0.0', 29819))
    report['bootstrap_port_free'] = True
except OSError:
    report['bootstrap_port_free'] = False
report['rootinfo_generator'] = bool(shutil.which('mindcluster-tools'))
report['ready'] = (state == 'idle' and p.returncode == 0 and report['sdk']['headers']
                   and report['sdk']['library'] and report['cann']['compiler'] and ri['valid']
                   and report['bootstrap_port_free'] and all(x['query_ok'] for x in report['health']))
print('CZD_EP16_READINESS ' + json.dumps(report, sort_keys=True))
'''

def probe(host):
    checker = Path(__file__).with_name('combine_npu_status.py').read_text(encoding='utf-8')
    code = 'host=' + repr(host) + '\nchecker=' + repr(checker) + '\n' + PROBE
    payload = code.encode('utf-8')
    loader = 'import sys;exec(sys.stdin.buffer.read(int(sys.stdin.buffer.readline())))'
    with tempfile.TemporaryFile() as packet:
        packet.write(str(len(payload)).encode('ascii') + b'\n' + payload)
        packet.seek(0)
        try:
            output = deploy.remote(shutil.which('ssh'), host, 'python3 -c ' + shlex.quote(loader), 60, packet)
        except deploy.StepFailure as error:
            return {'host': host, 'ready': False, 'error': str(error), 'npu_launched': False}
    records = [json.loads(line[len('CZD_EP16_READINESS '):]) for line in output.splitlines()
               if line.startswith('CZD_EP16_READINESS ')]
    if len(records) != 1:
        raise RuntimeError('MISSING_READINESS_RECORD')
    return records[0]

def main():
    with ThreadPoolExecutor(max_workers=2) as pool:
        reports = list(pool.map(probe, deploy.HOSTS))
    result = {'hosts': reports, 'all_ready': all(x['ready'] for x in reports),
              'matching_tilexr': reports[0].get('sdk', {}).get('sha256') is not None
                   and reports[0].get('sdk', {}).get('sha256') == reports[1].get('sdk', {}).get('sha256')}
    Path('combine-ep16-readiness.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    ok = result['all_ready'] and result['matching_tilexr']
    print(json.dumps(result, sort_keys=True), file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1

if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps({'status': 'BLOCKED', 'category': type(error).__name__}), file=sys.stderr)
        sys.exit(1)

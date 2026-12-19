"""Read-only inventory for the authorized POD3 .57/.62 EP16 rerun."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import sys
import combine_deploy_ep16 as deploy
import combine_ep16_correctness as runner
import combine_ep16_readiness as readiness

HOSTS = ("7.248.102.57", "7.248.102.62")
REVISION = "30734fba0783ca100ed870a3d8d99407ce8a6bc3"
PORTS = (29852, 29853)

INSPECT = r'''from pathlib import Path
import hashlib, json, os, re, shutil, socket, subprocess
root = Path('/home/cyj/DeepGEMM-Ascend-combine-30734fba0783')
expected = {'combine.o':'440106ccff57711592faa0db9c2fc829673a89fae6f112fbf271194bae80c313',
            'combine_distributed_host':'c5e7a7aeb452dc52a3c8384ac5973e4da6479398bae3a069945b5df1ca578dd0'}
report = {'host':host, 'root':str(root), 'root_exists':root.is_dir(), 'npu_launched':False}
manifest = root/'.combine-deployment.json'
report['manifest_exists'] = manifest.is_file()
if manifest.is_file():
    record = json.loads(manifest.read_text())
    report['source_commit'] = record.get('commit')
    report['source_file_count'] = len(record.get('files',{}))
    report['source_verified'] = record.get('commit') == revision and bool(record.get('files')) and all(
        (root/name).is_file() and not (root/name).is_symlink()
        and hashlib.sha256((root/name).read_bytes()).hexdigest() == digest
        for name,digest in record.get('files',{}).items())
report['artifacts'] = {}
for name,digest in expected.items():
    path=root/'.build/pooled_combine'/name
    observed=hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
    report['artifacts'][name]={'exists':path.is_file(), 'sha256':observed, 'matches_baseline':observed==digest}
report['ports']={}
for port in [29852,29853]:
    try:
        with socket.socket() as sock:
            sock.bind(('0.0.0.0',port))
        report['ports'][str(port)]=True
    except OSError:
        report['ports'][str(port)]=False
sdk_candidates=[]
for pattern in ['*/install/lib64/libtile-comm.so','*/lib64/libtile-comm.so','*/sdk-install/lib64/libtile-comm.so']:
    for library in sorted(Path('/home/cyj').glob(pattern))[:12]:
        include=library.parent.parent/'include/tilexr/comm/api.h'
        sdk_candidates.append({'prefix':str(library.parent.parent), 'headers':include.is_file(),
                               'sha256':hashlib.sha256(library.read_bytes()).hexdigest()})
report['sdk_candidates']=sdk_candidates[:12]
toolkits=[]
for path in [Path('/usr/local/Ascend/ascend-toolkit/latest'),Path('/usr/local/Ascend/cann')]:
    if path.is_dir():
        toolkits.append({'root':str(path.resolve()), 'compiler':(path/'bin/bisheng').is_file(),
                         'msprof':(path/'tools/profiler/bin/msprof').is_file()})
report['toolkits']=toolkits
report['free_disk_gib']=round(shutil.disk_usage('/home/cyj').free/1024**3,2)
probe=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=12)
report['device_models']=sorted(set(re.findall(r'\b(?:Ascend\s*)?(?:910|950)[A-Za-z0-9_-]*\b',probe.stdout)))
report['arch']=os.uname().machine
report['status']='INSPECTED'
print('CZD_POD3_INVENTORY '+json.dumps(report,sort_keys=True))
'''

def probe(host):
    health = readiness.probe(host)
    inventory = runner.remote_program(
        host, 'host='+repr(host)+'\nrevision='+repr(REVISION)+'\n'+INSPECT,
        'CZD_POD3_INVENTORY ', 70)
    return {'host':host, 'readiness':health, 'inventory':inventory}

def main():
    deploy.HOSTS=HOSTS
    readiness.PROBE=readiness.PROBE.replace('29819','29852')
    with ThreadPoolExecutor(max_workers=2) as pool:
        hosts=list(pool.map(probe,HOSTS))
    complete=all(item['inventory'].get('status')=='INSPECTED' for item in hosts)
    result={'status':'PASS' if complete else 'BLOCKED', 'phase':'read_only_inventory',
            'source_commit':REVISION, 'hosts':hosts, 'npu_launched':False}
    Path('combine-pod3-57-62-inventory.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result,sort_keys=True),file=sys.stdout if complete else sys.stderr)
    return 0 if complete else 1

if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','category':type(error).__name__}),file=sys.stderr)
        sys.exit(1)

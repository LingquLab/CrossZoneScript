"""Fixed EP16 ABBA fixture on pod3; preserve the tested benchmark/kernel bytes."""
import argparse
import datetime
import fcntl
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess as sp
import sys

ROOT=Path('/home/cyj/combine32-compare')
RECIPE=ROOT/'pod3abba1217/ep16/recipe'
BASE=ROOT/'pushonlyabba1217/ep16/recipe'
PIN='0d169414b9e080b3e9e487da66ee4caf33557dc7'
BENCH='a5efc765d518d3fabd74bf1219220f01e0453163e283404aaf76afdc144e1690'
SNAPSHOT=ROOT/'pushonly1217-tokenmajor'
WORK=ROOT/'pushonlyabba1217-tokenmajor-ep16-work'


def sha(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def occupancy():
    rows={}
    for device in range(8):
        try:
            r=sp.run(['timeout','7s','npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=9)
            rows[str(device)]=('busy' if re.search(r'Process id\s*:\s*\d+',r.stdout) else
                'idle' if r.returncode==0 and 'No process in device.' in r.stdout else 'unknown')
        except (OSError,sp.TimeoutExpired):rows[str(device)]='unknown'
    return rows


def verify():
    migration=json.loads((ROOT/'pod3-migration1217/migration-complete.json').read_text())
    assert migration['native_revision']==PIN and migration['working_root']=='/home/cyj'
    manifest=json.loads((SNAPSHOT/'ep32-build-source.json').read_text())
    assert manifest['original_revision']==PIN and manifest['push_only_diagnostic']
    assert all(sha(SNAPSHOT/name)==value for name,value in manifest['kernel_sha256'].items())
    assert sha(SNAPSHOT/'deep_gemm/_C.cpython-312-aarch64-linux-gnu.so')==manifest['reused_extension_sha256']
    assert sha(RECIPE/'abba_pushonly_bench.py')==BENCH
    plan=json.loads((RECIPE/'benchmark-plan.json').read_text())
    assert plan['revisions']=={'tokenmajor':PIN} and plan['pod']==3
    assert all(sha(RECIPE/name)==value for name,value in plan['generated'].items())
    return manifest


def prepare(node):
    assert node in range(57,65)
    receipt=json.loads((ROOT/'pod3-migration1217/migration-complete.json').read_text())
    assert receipt['node']==node and receipt['benchmark_sha256']==BENCH
    links={'install':ROOT/'install','TileXR/include/tilexr':ROOT/'sentinel-tokenmajor1216-ep16-work/TileXR/include/tilexr',
           'TileXR/include/deep_gemm':SNAPSHOT/'deep_gemm/include/deep_gemm'}
    for relative,source in links.items():
        assert source.is_dir()
        destination=WORK/relative;destination.parent.mkdir(parents=True,exist_ok=True)
        if destination.is_symlink():assert destination.resolve()==source.resolve()
        else:
            assert not destination.exists();destination.symlink_to(source.resolve(),target_is_directory=True)
    names=('abba_pushonly_bench.py','abba_pushonly_common.py','run-env.sh',
           'run-image-pushonly1217.sh','phase-names-tokenmajor.json')
    generated={}
    for name in names:
        data=(BASE/name).read_bytes();target=RECIPE/name
        assert not target.exists() or target.read_bytes()==data
        target.write_bytes(data);generated[name]=sha(target)
    assert sha(RECIPE/'run-image-pushonly1217.sh')=='7dcf31f837e257e9b2f995e6892828e0eab35825d1741342b578d794fd080d8f'
    source=(BASE/'abba_pushonly_run_case.sh').read_text()
    old='sentinel-16p-bs256-pushonlyabba1217-tokenmajor-$phase-mte'
    assert source.count(old)==1
    launcher=source.replace(old,'sentinel-16p-bs256-pod3abba1217-tokenmajor-$phase-mte')
    assert sp.run(['bash','-n'],input=launcher,capture_output=True,text=True).returncode==0
    target=RECIPE/'run-case.sh'
    assert not target.exists() or target.read_text()==launcher
    target.write_text(launcher);generated['run-case.sh']=sha(target)
    plan=json.loads((BASE/'benchmark-plan.json').read_text())
    plan.update(pod=3,allowed_nodes=list(range(57,65)),generated=generated,
        image_mode='Reuse existing shared read-only rootfs; writable work remains in /home/cyj')
    target=RECIPE/'benchmark-plan.json'
    assert not target.exists() or json.loads(target.read_text())==plan
    target.write_text(json.dumps(plan,indent=2));verify()
    interface=sp.run(['ip','-j','addr','show','dev','bond0.700'],capture_output=True,text=True,timeout=10)
    assert interface.returncode==0
    addresses=[item['local'] for row in json.loads(interface.stdout) for item in row['addr_info'] if item['family']=='inet']
    assert '7.248.102.'+str(node) in addresses,'POD3_NETWORK_INTERFACE_MISMATCH'
    assert Path('/etc/hccl_rootinfo.json').is_file(),'POD3_HOST_ROOTINFO_MISSING'
    return dict(stage='POD3_ABBA_NODE_READY',node=node,native_revision=PIN,benchmark_sha256=BENCH,
        interface='bond0.700',working_root='/home/cyj',new_npu_tests=0)


def validate(config):
    from abba_pushonly_common import validate_records
    folder=ROOT/config['case']/('node'+str(config['rank']))
    assert (folder/'exit').read_text().strip()=='0'
    for rank in range(config['rank']*8,config['rank']*8+8):
        records=json.loads((folder/f'rank{rank:02d}.json').read_text())
        identity=json.loads((folder/f'rank{rank:02d}-abba-identity.json').read_text())
        validate_records(records,identity,config['phase'])
        assert identity['rank']==rank and all(row['rank']==rank for row in records)
        for row in records:
            if row['profiled']:
                info=json.loads((folder/row['trace_file']).with_suffix('.json').read_text())
                assert info['complete'] and not info['dropped'] and info['records']>0
                assert info['clock_alignment']==row['alignment']
    return dict(status='PASS',exit_code=0,ranks=8,phase_traces=32 if config['phase']=='profile' else 0,
        payload_checked=True,output_checked=False,revision=PIN,variant='tokenmajor')


def run(config,existing=False):
    phase=config['phase'];nodes=config['nodes']
    assert phase in ('perf','profile') and config['rank'] in (0,1)
    assert len(nodes)==2 and nodes==sorted(set(nodes)) and all(node in range(57,65) for node in nodes)
    assert config['master']=='7.248.102.'+str(nodes[0])
    assert config['case']=='sentinel-16p-bs256-pod3abba1217-tokenmajor-'+phase+'-mte'
    assert (config['port'],config['domain'])==((63721,2721) if phase=='perf' else (63722,2722))
    verify()
    if existing:return validate(config)
    states=occupancy()
    assert set(states.values())=={'idle'},'POD3_NODE_NO_LONGER_IDLE'
    assert next(int(line.split()[1])*1024 for line in Path('/proc/meminfo').read_text().splitlines()
                if line.startswith('MemAvailable:'))>=96*1024**3
    folder=ROOT/config['case']/('node'+str(config['rank']))
    log=ROOT/'logs'/(config['case']+'-node'+str(config['rank'])+'.log')
    assert not folder.exists() and not log.exists(),'EXISTING_POD3_CASE_NOT_REPLAYED'
    scratch='/dev/shm/pod3abba1217/'+phase
    program='set -eo pipefail\nsource '+shlex.quote(str(RECIPE/'run-env.sh'))+'\n'
    program+='export MEGAMOE_MASTER_ADDR='+shlex.quote(config['master'])+' MEGAMOE_JIT_RAM_DIR='+scratch+'/jit TMPDIR='+scratch+'/tmp\n'
    program+='mkdir -p "$MEGAMOE_JIT_RAM_DIR" "$TMPDIR"\n'
    program+='python3 -c '+shlex.quote('import shutil;assert shutil.disk_usage("/dev/shm").total>=32*1024**3')+'\n'
    program+=shlex.join(['bash',str(RECIPE/'run-case.sh'),str(ROOT),str(config['rank']),config['case'],
                        str(config['port']),str(config['domain']),phase])+'\n'
    with log.open('x') as stream:
        result=sp.run(['timeout','-k','20s','1140s','bash',str(RECIPE/'run-image-pushonly1217.sh'),
                       '/bin/bash','-c',program],stdout=stream,stderr=sp.STDOUT,timeout=1180)
    mounts=sum('/home/cyj/verified32-sentinel/.image-run.' in line for line in Path('/proc/self/mountinfo').read_text().splitlines())
    if result.returncode:
        text=log.read_text(errors='replace')
        if (folder/'run.log').is_file():text+='\n'+(folder/'run.log').read_text(errors='replace')
        errors=[line[:250] for line in text.splitlines() if any(word in line for word in
                ('RuntimeError:','AssertionError','Error:','SIGTERM','fatal error:'))]
        return dict(status='FAIL',exit_code=result.returncode,revision=PIN,variant='tokenmajor',
                    temporary_mounts=mounts,diagnostics=list(dict.fromkeys(errors))[-5:])
    assert mounts==0,'POD3_TEMPORARY_MOUNT_LEAK'
    return dict(validate(config),temporary_mounts=mounts)


def preflight(node):
    from preflight_check1217 import CHECK
    verify();assert set(occupancy().values())=={'idle'}
    log=ROOT/'pod3abba1217/ep16'/(f'device-preflight-node{node}.log')
    assert not log.exists(),'PREFLIGHT_ATTEMPT_NOT_REPLAYED'
    command='set -eo pipefail\nexec 9>'+str(ROOT/'eight-npu.lock')+'\nflock -n 9\n'
    program='set -eo pipefail\nsource '+shlex.quote(str(RECIPE/'run-env.sh'))+'\npython3 -u -c '+shlex.quote(CHECK)
    command+=shlex.join(['timeout','-k','20s','210s','bash',str(RECIPE/'run-image-pushonly1217.sh'),'/bin/bash','-c',program])
    with log.open('x') as stream:r=sp.run(['bash','-c',command],stdout=stream,stderr=sp.STDOUT,timeout=240)
    rows=[]
    for line in log.read_text(errors='replace').splitlines():
        if line.startswith('{'):
            try:rows.append(json.loads(line))
            except json.JSONDecodeError:pass
    exits=[row for row in rows if row.get('stage')=='ABBA_PREFLIGHT_CHILD_EXIT']
    cleanup=[row['image_cleanup'] for row in rows if 'image_cleanup' in row]
    passed=r.returncode==0 and len(exits)==8 and {row['device'] for row in exits}==set(range(8))
    passed=passed and all(row['return_code']==0 for row in exits) and len(cleanup)==1
    passed=passed and cleanup[0]['after']==0 and not cleanup[0].get('lazy_detached') and not cleanup[0].get('retain_directory')
    return dict(stage='POD3_DEVICE_PREFLIGHT',node=node,status='PASS' if passed else 'FAIL',exit_code=r.returncode,
        child_exits=[dict(device=row['device'],return_code=row['return_code']) for row in exits],
        cleanup=[{name:row.get(name) for name in ('after','lazy_detached','retain_directory')} for row in cleanup])


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--node',type=int,choices=range(57,65),required=True)
    parser.add_argument('--prepare',action='store_true');parser.add_argument('--idle',action='store_true')
    parser.add_argument('--preflight',action='store_true');parser.add_argument('--config-json');parser.add_argument('--verify-json')
    args=parser.parse_args()
    try:
        if args.prepare:result=prepare(args.node)
        elif args.idle:result=dict(node=args.node,occupancy=occupancy())
        elif args.preflight:result=preflight(args.node)
        else:
            config=json.loads(args.verify_json or args.config_json)
            assert args.node==config['nodes'][config['rank']]
            result=run(config,bool(args.verify_json))
        print(json.dumps(result,separators=(',',':')),flush=True)
        return result.get('exit_code',0)
    except Exception as error:
        print(json.dumps(dict(stage='POD3_NODE_ERROR',node=args.node,error=type(error).__name__,detail=str(error)[:250])),flush=True)
        return 1


if __name__=='__main__':raise SystemExit(main())

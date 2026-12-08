"""在指定节点准备、门禁、执行或清理固定提交的 Dispatch 批次；只清理带本次标签的进程。"""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import time

CONTAINER = 'deepep_test_zzy'
revision = CONFIG['revision']
run_id = CONFIG['run_id']
assert re.fullmatch('[0-9a-f]{40}', revision)
assert re.fullmatch('[A-Za-z0-9_.-]{1,64}', run_id)
root = Path('/workspace/tilexr-dispatch-86d5-' + revision[:12])
host_root = Path('/tmp/tilexr-dispatch-watch-' + run_id)
host_root.mkdir(exist_ok=True)
report = dict(node=CONFIG['node'], revision=revision, run_id=run_id, action=CONFIG['action'], status='FAIL')


def command(argv, timeout=20, source=None):
    result = subprocess.run(argv, input=source, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        (host_root / (CONFIG['action'] + '-command.log')).write_text(result.stdout + result.stderr)
        raise RuntimeError('COMMAND_EXIT_' + str(result.returncode))
    return result.stdout


def own_process(pid):
    try:
        proc = Path('/proc') / str(pid)
        tag = ('TILEXR_TEST_RUN_ID=' + run_id).encode()
        return tag in (proc / 'environ').read_bytes().split(b'\0') and str(root).encode() in (proc / 'cmdline').read_bytes()
    except OSError:
        return False


def owned_pids():
    return [int(p.name) for p in Path('/proc').glob('[0-9]*') if own_process(int(p.name))]


def cleanup():
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid in owned_pids():
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                pass
        time.sleep(1)
    return len(owned_pids())


def device_state(device):
    try:
        p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)],
                           capture_output=True, text=True, timeout=10)
        named = re.search(r'NPU ID\s*:\s*(\d+)', p.stdout)
        pids = [int(v) for v in re.findall(r'Process id:\s*(\d+)', p.stdout)]
        valid = p.returncode == 0 and named and int(named.group(1)) == device
        valid = valid and bool(pids or 'No process in device.' in p.stdout)
        own = sum(own_process(pid) for pid in pids)
        return dict(device=device, state=('busy' if pids else 'idle') if valid else 'unknown',
                    own=own, foreign=len(pids) - own)
    except (OSError, subprocess.TimeoutExpired):
        return dict(device=device, state='unknown', own=0, foreign=0)


def occupancy():
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(device_state, range(8)))


def container_python(source, timeout=30):
    return command(['docker', 'exec', '-i', CONTAINER, 'python3', '-'], timeout, source)


PREPARE = r'''
import hashlib,json,pathlib,subprocess
root=pathlib.Path(ROOT)
ready=json.loads((root/'cluster-ready-node.json').read_text())
assert ready['status']=='PASS' and ready['revision']==REVISION
assert ready['rounds']=={'warmup':5,'samples':5}
for item in ARTIFACTS:
 p=root/'build/urma_sgl'/item['name'];assert hashlib.sha256(p.read_bytes()).hexdigest()==item['sha256']
assert all(pathlib.Path('/dev/davinci'+str(i)).exists() for i in range(8))
assert pathlib.Path('/dev/uburma').exists()
versions={}
for name in ('/usr/local/Ascend/cann-9.3.0/aarch64-linux/ascend_toolkit_install.info','/usr/local/Ascend/driver/version.info'):
 versions[name]=[line.strip() for line in pathlib.Path(name).read_text().splitlines() if '=' in line and line.split('=',1)[0].strip().lower() in ('version','innerversion')]
assert versions['/usr/local/Ascend/cann-9.3.0/aarch64-linux/ascend_toolkit_install.info']==['version=9.3.0','innerversion=V100R001C13B076']
assert versions['/usr/local/Ascend/driver/version.info']==['Version=26.3.0.b061','Innerversion=V100R001C12SPC200B223']
info=json.loads((root/'rootinfo.watch.json').read_text())
assert int(info['rank_count'])==8 and len(info['rank_list'])==8
assert pathlib.Path(info['topo_file_path']).is_file()
assert {int(r['device_id']) for r in info['rank_list']}==set(range(8))
for target in ['urma_bench','/usr/lib64/libhrn5.so']:
 path=str(root/'build/urma_sgl'/target) if target=='urma_bench' else target
 p=subprocess.run(['bash','-c','source "$1" >/dev/null 2>&1; ldd "$2"','check',str(root/'env.sh'),path],capture_output=True,text=True,timeout=12)
 assert p.returncode==0 and 'not found' not in p.stdout
p=subprocess.run(['bash','-c','source "$1" >/dev/null 2>&1; exec python3 "$2" --build "$3" --output "$4" --nodes 8 --node-index "$5" --comm-ip "$6" --dry-run',
 'check',str(root/'env.sh'),str(root/'source/tools/urma_coalesce_bench/run_dispatch.py'),str(root/'build/urma_sgl'),str(root/'results/preflight'),str(NODE),SEED],capture_output=True,text=True,timeout=20)
assert p.returncode==0
matrix=[json.loads(line) for line in p.stdout.splitlines()]
assert len(matrix)==2 and all(len(batch['cases'])==36 for batch in matrix)
all_cases=[case for batch in matrix for case in batch['cases']]
assert {case['row_bytes'] for case in all_cases}=={5120,5280,10240}
assert {case['bs'] for case in all_cases}=={32,64,128,256,512,1024}
assert {(case['six'],case['two']) for case in all_cases}=={(8,8),(16,8)}
assert all(case['direction']=='write' for case in all_cases)
assert {case['mesh_transport'] for case in all_cases}=={'urma','mem'}
import sys
sys.path.insert(0,str(root/'source/tools/urma_coalesce_bench'))
import run as bench
assert bench.DISPATCH_WARMUP==5 and bench.DISPATCH_SAMPLES==5
print(json.dumps({'ready':True,'rootinfo_sha256':hashlib.sha256((root/'rootinfo.watch.json').read_bytes()).hexdigest(),
 'base_cases':72,'rounds':{'warmup':5,'samples':5},'matrix_dry_run':True,'versions':versions,'npu_initialized':False}))
'''

NIGHTLY_PREPARE = r'''
import json,pathlib,subprocess
root=pathlib.Path(ROOT)
p=subprocess.run(['bash','-c','source "$1" >/dev/null 2>&1; exec python3 "$2" --build "$3" --output "$4" --node-index "$5" --comm-ip "$6" --dry-run',
 'check',str(root/'env.sh'),str(root/'source/tools/urma_coalesce_bench/run_dispatch_nightly.py'),str(root/'build/urma_sgl'),str(root/'results/nightly-preflight'),str(NODE),SEED],capture_output=True,text=True,timeout=25)
assert p.returncode==0
plan=json.loads(p.stdout)
assert plan['total_cases']==258 and plan['warmup']==5 and plan['samples']==5 and plan['data_as_flag'] is False
assert [(p['phase'],p['nodes'],p['count']) for p in plan['phases']]==[('base',8,72),('groups32',4,36),('groups64',8,72),('ratio',8,54),('tails',8,24)]
assert sum(len(p.get('cases',[])) for p in plan['phases'])==(258 if NODE<4 else 222)
(root/'nightly-plan-node.json').write_text(json.dumps(plan,indent=2))
print(json.dumps({'nightly_cases':258,'local_cases':258 if NODE<4 else 222,'nightly_dry_run':True,'npu_initialized':False}))
'''

RUN = r'''
import json,os,pathlib,sys
root=pathlib.Path(ROOT);sys.path.insert(0,str(root/'source/tools/urma_coalesce_bench'))
import run as bench
argv=['--build',str(root/'build/urma_sgl'),'--output',OUTPUT,'--nodes',str(NODES),'--node-index',str(NODE),
      '--comm-ip',SEED,'--port',str(PORT),'--timeout','15','--qps',QPS]
_,args=bench.parse_args(argv,dispatch=True)
if PHASE:
 import run_dispatch_nightly as nightly
 candidates=nightly.build_matrix(PHASE)
else:candidates=list(dict.fromkeys(bench.cases(args)))
matrix=[c for c in candidates if (c.six,c.two)==tuple(map(int,QPS.split(':'))) and c.name not in SKIP]
if ONLY_CASE:
 matrix=[c for c in matrix if c.name==ONLY_CASE]
 assert len(matrix)==1
assert matrix and all(c.direction=='write' and c.mesh_transport in ['urma','mem','all_urma','all_mem','all_mixed50','all_tail4k','all_tail8k'] for c in matrix)
ranks=list(range(NODE*8,(NODE+1)*8))
code=bench.run_dispatch_batches(args,matrix,(args.build/'urma_bench').resolve(),(args.build/'urma_coalesce_kernel.o').resolve(),ranks)
summary={'exit':code,'cases':[c.name for c in matrix],'passed_cases':[],'failed_cases':[],'batch_complete':False}
for c in matrix:
 p=args.output/c.name/('node'+str(NODE)+'.json')
 data=json.loads(p.read_text()) if p.is_file() else {}
 summary['passed_cases' if data.get('passed') else 'failed_cases'].append(c.name)
p=args.output/'batches'/('qp'+QPS.replace(':','_'))/('node'+str(NODE)+'.json')
summary['batch_complete']=p.is_file() and json.loads(p.read_text()).get('completed',False)
(root/'watch-receipts'/RUN_ID).mkdir(parents=True,exist_ok=True)
(root/'watch-receipts'/RUN_ID/(ATTEMPT+'.json')).write_text(json.dumps(summary))
raise SystemExit(code)
'''

HARVEST = r'''
import json,pathlib,sys
root=pathlib.Path(ROOT);output=pathlib.Path(OUTPUT)
sys.path.insert(0,str(root/'source/tools/urma_coalesce_bench'))
import run as bench
_,args=bench.parse_args(['--build',str(root/'build/urma_sgl'),'--output',OUTPUT,'--nodes',str(NODES),
 '--node-index',str(NODE),'--comm-ip',SEED,'--qps',QPS],dispatch=True)
batch=output/'batches'/('qp'+QPS.replace(':','_'))
manifest=batch/'cases.tsv'
names={line.split('\t')[0] for line in manifest.read_text().splitlines()} if manifest.is_file() else set()
logs={rank:(batch/('rank'+str(rank)+'.log')).read_text(errors='replace').splitlines()
      if (batch/('rank'+str(rank)+'.log')).is_file() else [] for rank in range(NODE*8,(NODE+1)*8)}
summary={'cases':sorted(names),'passed_cases':[],'failed_cases':[],'pending_cases':[],'batch_complete':False}
summary['metrics']={}
state=batch/('node'+str(NODE)+'.json')
if state.is_file():summary['batch_complete']=json.loads(state.read_text()).get('completed',False)
blocks={};current=None
if NODE==0:
 for line in logs[0]:
  if line.startswith('URMA_CASE_BEGIN '):current=line.split(' ',1)[1];blocks[current]=[]
  if current is not None:blocks[current].append(line)
if PHASE:
 import run_dispatch_nightly as nightly
 candidates=nightly.build_matrix(PHASE)
else:candidates=list(dict.fromkeys(bench.cases(args)))
for case in candidates:
 if case.name not in names:continue
 valid=all('URMA_CASE_PASS key='+case.name+' rank='+str(rank)+' warmup=5 samples=5' in text for rank,text in logs.items())
 explicit_fail=any('URMA_CASE_FAIL key='+case.name+' rank='+str(rank)+' warmup=5 samples=5' in text for rank,text in logs.items())
 if valid and NODE==0:
  try:
   result=bench.read_result(None,NODES*8,case,lines=blocks.get(case.name,[]))
   bench.write_json(output/case.name/'result.json',result)
   summary['metrics'][case.name]={'p50_us':result['slowest_rank_us']['p50'],
    'bandwidth_gb_s_per_rank':result['bandwidth_gb_s_per_rank'],'payload_bytes':result['payload_bytes']}
  except (ValueError,OSError):valid=False
 summary['passed_cases' if valid else 'failed_cases' if explicit_fail else 'pending_cases'].append(case.name)
print(json.dumps(summary))
'''

try:
    action = CONFIG['action']
    if action in ('prepare', 'nightly_prepare'):
        canonical = Path('/etc/hccl_rootinfo.json')
        destination = host_root / 'rootinfo.json'
        if canonical.is_file():
            destination.write_bytes(canonical.read_bytes())
        else:
            import shutil
            generator = shutil.which('mindcluster-tools')
            if not generator:
                raise RuntimeError('ROOTINFO_AND_GENERATOR_MISSING')
            command([generator, 'rootinfo', '--output', str(destination)], 45)
        command(['docker', 'cp', str(destination), CONTAINER + ':' + str(root / 'rootinfo.watch.json')])
        fields = dict(ROOT=str(root), REVISION=revision, NODE=CONFIG['node'], SEED=CONFIG['seed'], ARTIFACTS=CONFIG['artifacts'])
        source = '\n'.join(key + '=' + repr(value) for key, value in fields.items()) + '\n' + PREPARE
        report.update(json.loads(container_python(source, 50)), status='PASS', npu_test_run=False)
        if action == 'nightly_prepare':
            report.update(json.loads(container_python('ROOT=' + repr(str(root)) + '\nNODE=' + repr(CONFIG['node']) + '\nSEED=' + repr(CONFIG['seed']) + '\n' + NIGHTLY_PREPARE, 40)))
    elif action == 'plan':
        source = 'import pathlib,sys,json\nroot=pathlib.Path(' + repr(str(root)) + ')\n'
        source += "sys.path.insert(0,str(root/'source/tools/urma_coalesce_bench'));import run as bench\n"
        source += "_,args=bench.parse_args(['--build',str(root/'build/urma_sgl'),'--output',str(root/'results/plan'),'--nodes','8','--comm-ip'," + repr(CONFIG['seed']) + ",'--qps','8:8','16:8'],dispatch=True)\n"
        source += "print(json.dumps({'groups':{q:[c.name for c in dict.fromkeys(bench.cases(args)) if (c.six,c.two)==tuple(map(int,q.split(':')))] for q in ['8:8','16:8']}}))\n"
        report.update(json.loads(container_python(source)), status='PASS', npu_test_run=False)
    elif action == 'nightly_plan':
        source = 'import pathlib,sys,json\nroot=pathlib.Path(' + repr(str(root)) + ')\n'
        source += "sys.path.insert(0,str(root/'source/tools/urma_coalesce_bench'));import run_dispatch_nightly as nightly\n"
        source += "print(json.dumps({'phases':{phase:{'nodes':meta['nodes'],'groups':{q:[c.name for c in nightly.build_matrix(phase) if (c.six,c.two)==tuple(map(int,q.split(':')))] for q in ['8:8','16:8'] if any((c.six,c.two)==tuple(map(int,q.split(':'))) for c in nightly.build_matrix(phase))}} for phase,meta in nightly.PHASES.items()}}))\n"
        report.update(json.loads(container_python(source)), status='PASS', npu_test_run=False)
    elif action == 'gate':
        rows = occupancy()
        report.update(status='OBSERVED', devices=rows, all_idle=all(x['state'] == 'idle' for x in rows))
    elif action in ('cleanup', 'stop'):
        if action == 'stop':
            assert re.fullmatch('[A-Za-z0-9_.-]{1,64}', CONFIG['attempt'])
            (host_root / ('stop-' + CONFIG['attempt'])).touch()
        remaining = cleanup()
        report.update(status='PASS' if remaining == 0 else 'FAIL', owned_remaining=remaining)
    elif action == 'run':
        assert CONFIG['qps'] in ('8:8', '16:8')
        rows = occupancy()
        if not all(x['state'] == 'idle' for x in rows):
            report.update(status='BUSY', devices=rows, npu_test_run=False)
        else:
            attempt = CONFIG['attempt']
            assert re.fullmatch('[A-Za-z0-9_.-]{1,64}', attempt)
            if (host_root / ('stop-' + attempt)).exists():
                raise RuntimeError('CLUSTER_STOP_REQUESTED')
            output = str(root / 'results/watch' / run_id / attempt)
            setup = 'source ' + shlex.quote(str(root / 'env.sh')) + '; '
            setup += 'export TILEXR_TEST_RUN_ID=' + shlex.quote(run_id) + ' TILEXR_UDMA_ROOTINFO_PATH=' + shlex.quote(str(root / 'rootinfo.watch.json')) + '; '
            setup += 'export TILEXR_WARMUP=5 TILEXR_SAMPLES=5; '
            params = dict(ROOT=str(root), NODE=CONFIG['node'], SEED=CONFIG['seed'], QPS=CONFIG['qps'],
                          SKIP=CONFIG.get('skip_cases', []), PORT=CONFIG['port'], OUTPUT=output,
                          RUN_ID=run_id, ATTEMPT=attempt, ONLY_CASE=CONFIG.get('case_name'),
                          PHASE=CONFIG.get('nightly_phase'), NODES=CONFIG.get('nodes', 8))
            if CONFIG.get('nightly_phase'):
                assert CONFIG['nightly_phase'] in ('base', 'groups32', 'groups64', 'ratio', 'tails')
                assert CONFIG.get('nightly_long_run') is True and 0 < CONFIG['batch_timeout_seconds'] <= 1800
            else:
                assert 0 < CONFIG['batch_timeout_seconds'] <= 210
            source = '\n'.join(key + '=' + repr(value) for key, value in params.items()) + '\n' + RUN
            source_path = host_root / (attempt + '.py')
            source_path.write_text(source)
            command(['docker', 'cp', str(source_path), CONTAINER + ':' + str(root / (attempt + '.py'))])
            setup += 'exec python3 ' + shlex.quote(str(root / (attempt + '.py')))
            deadline = time.monotonic() + CONFIG['batch_timeout_seconds']
            reason = None
            fields = dict(ROOT=str(root), OUTPUT=output, NODE=CONFIG['node'], SEED=CONFIG['seed'], QPS=CONFIG['qps'],
                          PHASE=CONFIG.get('nightly_phase'), NODES=CONFIG.get('nodes', 8))
            harvest_source = '\n'.join(key + '=' + repr(value) for key, value in fields.items()) + '\n' + HARVEST
            next_harvest = time.monotonic() + 15
            with (host_root / (attempt + '.log')).open('w') as log:
                process = subprocess.Popen(['docker', 'exec', CONTAINER, 'bash', '-c', setup], stdout=log, stderr=subprocess.STDOUT)
                report['npu_test_run'] = True
                try:
                    while process.poll() is None:
                        if (host_root / ('stop-' + attempt)).exists():
                            reason = 'CLUSTER_STOP_REQUESTED'
                            break
                        if time.monotonic() >= deadline:
                            reason = 'PHASE_TIMEOUT' if CONFIG.get('nightly_phase') else 'WINDOW_ENDED'
                            break
                        time.sleep(5)
                        if process.poll() is not None:
                            break
                        rows = occupancy()
                        if any(x['state'] == 'unknown' or x['foreign'] for x in rows):
                            reason = 'FOREIGN_PROCESS_OR_UNKNOWN_OCCUPANCY'
                            break
                        if time.monotonic() >= next_harvest:
                            # 正常输出已逐项刷新到 rank 日志；运行中也保存结构化结果。
                            progress = json.loads(container_python(harvest_source, 15))
                            (host_root / (attempt + '-progress.json')).write_text(json.dumps(progress))
                            next_harvest = time.monotonic() + 15
                finally:
                    remaining = cleanup()
                    if process.poll() is None:
                        process.terminate()
                        try:
                            process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait(timeout=5)
            saved = json.loads(container_python(harvest_source, 30))
            (host_root / (attempt + '-progress.json')).write_text(json.dumps(saved))
            report.update(saved, status='PASS' if saved.get('batch_complete') and not saved.get('failed_cases') and not reason and remaining == 0 else 'FAIL',
                          reason=reason, owned_remaining=remaining, output=output)
    else:
        raise ValueError('UNKNOWN_ACTION')
except Exception as exc:
    report.update(status='FAIL', error_type=type(exc).__name__, reason=str(exc)[:100] if isinstance(exc, RuntimeError) else None)
    if CONFIG['action'] == 'run':
        report['owned_remaining'] = cleanup()
print(json.dumps(report))
raise SystemExit(0 if report['status'] in ('PASS', 'OBSERVED', 'BUSY') else 2)

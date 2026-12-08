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
info=json.loads((root/'rootinfo.watch.json').read_text())
assert int(info['rank_count'])==8 and len(info['rank_list'])==8
assert pathlib.Path(info['topo_file_path']).is_file()
assert {int(r['device_id']) for r in info['rank_list']}==set(range(8))
for target in ['urma_bench','/usr/lib64/libhrn5.so']:
 path=str(root/'build/urma_sgl'/target) if target=='urma_bench' else target
 p=subprocess.run(['bash','-c','source "$1" >/dev/null 2>&1; ldd "$2"','check',str(root/'env.sh'),path],capture_output=True,text=True,timeout=12)
 assert p.returncode==0 and 'not found' not in p.stdout
print(json.dumps({'ready':True,'rootinfo_sha256':hashlib.sha256((root/'rootinfo.watch.json').read_bytes()).hexdigest()}))
'''

RUN = r'''
import json,os,pathlib,sys
root=pathlib.Path(ROOT);sys.path.insert(0,str(root/'source/tools/urma_coalesce_bench'))
import run as bench
argv=['--build',str(root/'build/urma_sgl'),'--output',OUTPUT,'--nodes','8','--node-index',str(NODE),
      '--comm-ip',SEED,'--port',str(PORT),'--timeout','15','--qps',QPS]
_,args=bench.parse_args(argv,dispatch=True)
matrix=[c for c in dict.fromkeys(bench.cases(args)) if c.name not in SKIP]
assert matrix and all(c.direction=='write' and c.mesh_transport in ['urma','mem'] for c in matrix)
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
_,args=bench.parse_args(['--build',str(root/'build/urma_sgl'),'--output',OUTPUT,'--nodes','8',
 '--node-index',str(NODE),'--comm-ip',SEED,'--qps',QPS],dispatch=True)
batch=output/'batches'/('qp'+QPS.replace(':','_'))
manifest=batch/'cases.tsv'
names={line.split('\t')[0] for line in manifest.read_text().splitlines()} if manifest.is_file() else set()
logs={rank:(batch/('rank'+str(rank)+'.log')).read_text(errors='replace').splitlines()
      if (batch/('rank'+str(rank)+'.log')).is_file() else [] for rank in range(NODE*8,(NODE+1)*8)}
summary={'cases':sorted(names),'passed_cases':[],'failed_cases':[],'batch_complete':False}
state=batch/('node'+str(NODE)+'.json')
if state.is_file():summary['batch_complete']=json.loads(state.read_text()).get('completed',False)
blocks={};current=None
if NODE==0:
 for line in logs[0]:
  if line.startswith('URMA_CASE_BEGIN '):current=line.split(' ',1)[1];blocks[current]=[]
  if current is not None:blocks[current].append(line)
for case in dict.fromkeys(bench.cases(args)):
 if case.name not in names:continue
 valid=all('URMA_CASE_PASS key='+case.name+' rank='+str(rank)+' warmup=5 samples=5' in text for rank,text in logs.items())
 if valid and NODE==0:
  try:bench.write_json(output/case.name/'result.json',bench.read_result(None,64,case,lines=blocks.get(case.name,[])))
  except (ValueError,OSError):valid=False
 summary['passed_cases' if valid else 'failed_cases'].append(case.name)
print(json.dumps(summary))
'''

try:
    action = CONFIG['action']
    if action == 'prepare':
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
        source = 'ROOT=' + repr(str(root)) + '\nREVISION=' + repr(revision) + '\nARTIFACTS=' + repr(CONFIG['artifacts']) + '\n' + PREPARE
        report.update(json.loads(container_python(source, 50)), status='PASS', npu_test_run=False)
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
                          RUN_ID=run_id, ATTEMPT=attempt)
            source = '\n'.join(key + '=' + repr(value) for key, value in params.items()) + '\n' + RUN
            source_path = host_root / (attempt + '.py')
            source_path.write_text(source)
            command(['docker', 'cp', str(source_path), CONTAINER + ':' + str(root / (attempt + '.py'))])
            setup += 'exec python3 ' + shlex.quote(str(root / (attempt + '.py')))
            deadline = time.monotonic() + CONFIG['batch_timeout_seconds']
            reason = None
            with (host_root / (attempt + '.log')).open('w') as log:
                process = subprocess.Popen(['docker', 'exec', CONTAINER, 'bash', '-c', setup], stdout=log, stderr=subprocess.STDOUT)
                report['npu_test_run'] = True
                try:
                    while process.poll() is None:
                        if (host_root / ('stop-' + attempt)).exists():
                            reason = 'CLUSTER_STOP_REQUESTED'
                            break
                        if time.monotonic() >= deadline:
                            reason = 'BATCH_TIMEOUT'
                            break
                        time.sleep(5)
                        if process.poll() is not None:
                            break
                        rows = occupancy()
                        if any(x['state'] == 'unknown' or x['foreign'] for x in rows):
                            reason = 'FOREIGN_PROCESS_OR_UNKNOWN_OCCUPANCY'
                            break
                finally:
                    remaining = cleanup()
                    if process.poll() is None:
                        process.terminate()
                        try:
                            process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait(timeout=5)
            fields = dict(ROOT=str(root), OUTPUT=output, NODE=CONFIG['node'], SEED=CONFIG['seed'], QPS=CONFIG['qps'])
            source = '\n'.join(key + '=' + repr(value) for key, value in fields.items()) + '\n' + HARVEST
            saved = json.loads(container_python(source, 30))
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

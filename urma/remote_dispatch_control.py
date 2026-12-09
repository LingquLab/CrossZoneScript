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
import shutil
import sys

CONTAINER = 'deepep_test_zzy'
suite=CONFIG.get('suite','dispatch');assert suite in ('dispatch','burst')
revision = CONFIG['revision']
run_id = CONFIG['run_id']
assert re.fullmatch('[0-9a-f]{40}', revision)
assert re.fullmatch('[A-Za-z0-9_.-]{1,64}', run_id)
runtime=CONFIG.get('runtime','container');assert runtime in ('host','container')
root = Path(((CONFIG.get('root_prefix') or '/tmp/tilexr-native-86d5-') if runtime=='host' else '/workspace/tilexr-dispatch-86d5-') + revision[:12])
host_root = Path('/tmp/tilexr-dispatch-watch-' + run_id)
host_root.mkdir(exist_ok=True)
report = dict(runtime=runtime,node=CONFIG['node'], revision=revision, run_id=run_id, action=CONFIG['action'], status='FAIL')
verified_processes={}


def process_state(pid):
    fields=(Path('/proc')/str(pid)/'stat').read_text().rsplit(')',1)[1].split()
    return fields[0],fields[19]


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
        started=process_state(pid)[1]
        owned=tag in (proc / 'environ').read_bytes().split(b'\0') and str(root).encode() in (proc / 'cmdline').read_bytes()
        state,after=process_state(pid)
        owned=owned and started==after and state!='Z'
        if owned:verified_processes[pid]=(started,time.monotonic())
        return owned
    except (OSError,IndexError):
        return False


def verified_task_exit(pid):
    previous=verified_processes.get(pid)
    if previous is None or time.monotonic()-previous[1]>15:return False
    try:
        state,started=process_state(pid)
        return state=='Z' and started==previous[0]
    except OSError:
        # 只处理先前已验证的、本次任务PID短暂留在设备查询结果中的情况。
        # 新的活进程必须重新匹配启动时间，下一批空闲检查也不会使用此缓存。
        return not (Path('/proc')/str(pid)).exists()
    except IndexError:return False


def owned_pids():
    return [int(p.name) for p in Path('/proc').glob('[0-9]*') if own_process(int(p.name))]


def cleanup():
    for sig in (signal.SIGTERM, signal.SIGKILL):
        pids=owned_pids()
        if not pids:return 0
        for pid in pids:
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
        ownership={pid:own_process(pid) for pid in pids}
        exits={pid:False if ownership[pid] else verified_task_exit(pid) for pid in pids}
        own=sum(ownership[pid] or exits[pid] for pid in pids)
        processes=[]
        for pid in pids:
            proc=Path('/proc')/str(pid)
            item=dict(pid=pid,exists=proc.exists(),verified_task_exit=exits[pid])
            try:
                argv=(proc/'cmdline').read_bytes().split(b'\0')
                env=(proc/'environ').read_bytes().split(b'\0')
                item.update(program=Path(argv[0].decode(errors='replace')).name if argv else '',
                            task_tag=('TILEXR_TEST_RUN_ID='+run_id).encode() in env,
                            test_path=any(str(root).encode() in part for part in argv))
            except OSError:item['metadata_read']='UNAVAILABLE'
            processes.append(item)
        return dict(device=device, state=('busy' if pids else 'idle') if valid else 'unknown',
                    own=own, foreign=len(pids) - own,processes=processes,probe_exit=p.returncode)
    except (OSError, subprocess.TimeoutExpired):
        return dict(device=device, state='unknown', own=0, foreign=0)


def occupancy():
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(device_state, range(8)))


def confirm_occupancy(rows):
    # 不把查询到的PID列表与随后已退出进程的空元数据直接判为外部任务。
    # 明确存活的外部进程立即阻止运行；不明确时只做一次新的设备查询。
    ambiguous=any(row['state']=='unknown' or row['foreign'] for row in rows)
    external=any(p.get('program') and not (p.get('task_tag') and p.get('test_path'))
                 for row in rows for p in row.get('processes',[]))
    if ambiguous and not external:
        time.sleep(0.5)
        return occupancy(),True
    return rows,False


def container_python(source, timeout=30):
    return command([sys.executable,'-'] if runtime=='host' else ['docker','exec','-i',CONTAINER,'python3','-'],timeout,source)

def target_copy(source,destination):
    if runtime=='host':shutil.copyfile(source,destination)
    else:command(['docker','cp',str(source),CONTAINER+':'+str(destination)])


PREPARE = r'''
import hashlib,json,pathlib,subprocess,shutil
root=pathlib.Path(ROOT)
free_gib=shutil.disk_usage(root).free/(1<<30)
assert free_gib>=5,'REMOTE_DISK_SPACE_LOW'
ready=json.loads((root/'cluster-ready-node.json').read_text())
assert ready.get('runtime','container')==RUNTIME
assert ready['root']==str(root)
assert ready['status']=='PASS' and ready['revision']==REVISION
assert ready['rounds']==({'warmup':10,'samples':10} if SUITE=='burst' else {'warmup':5,'samples':5})
for item in ARTIFACTS:
 p=root/'build/urma_sgl'/item['name'];assert hashlib.sha256(p.read_bytes()).hexdigest()==item['sha256']
for item in SDK_ARTIFACTS:
 p=pathlib.PurePosixPath(item['path']);assert not p.is_absolute() and '..' not in p.parts and p.parts[0]=='install'
 assert hashlib.sha256((root/p).read_bytes()).hexdigest()==item['sha256'],'SDK_ARTIFACT_MISMATCH'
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
if SUITE=='burst':
 import sys
 sys.path.insert(0,str(root))
 import burst_matrix as burst
 assert burst.REVISION==REVISION and len(burst.cases())==8
 assert hashlib.sha256((root/'burst_matrix.py').read_bytes()).hexdigest()==ADAPTER_SHA256
 for name in burst.cases():assert len(burst.commands(root,name,NODE,28900,SEED))==8
else:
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
 'workspace_free_gib':free_gib,'base_cases':8 if SUITE=='burst' else 72,'rounds':{'warmup':10,'samples':10} if SUITE=='burst' else {'warmup':5,'samples':5},'matrix_dry_run':True,'versions':versions,'npu_initialized':False}))
'''

NIGHTLY_PREPARE = r'''
import json,pathlib,subprocess
root=pathlib.Path(ROOT)
p=subprocess.run(['bash','-c','source "$1" >/dev/null 2>&1; exec python3 "$2" --build "$3" --output "$4" --node-index "$5" --comm-ip "$6" --dry-run',
 'check',str(root/'env.sh'),str(root/'source/tools/urma_coalesce_bench/run_dispatch_nightly.py'),str(root/'build/urma_sgl'),str(root/'results/nightly-preflight'),str(NODE),SEED],capture_output=True,text=True,timeout=25)
assert p.returncode==0
plan=json.loads(p.stdout)
assert plan['total_cases']==312 and plan['warmup']==5 and plan['samples']==5 and plan['data_as_flag'] is False
assert [(p['phase'],p['nodes'],p['count']) for p in plan['phases']]==[('base',8,72),('groups32',4,36),('groups64',8,72),('ratio',8,108),('tails',8,24)]
assert sum(len(p.get('cases',[])) for p in plan['phases'])==(312 if NODE<4 else 276)
(root/'nightly-plan-node.json').write_text(json.dumps(plan,indent=2))
print(json.dumps({'nightly_cases':312,'local_cases':312 if NODE<4 else 276,'nightly_dry_run':True,'npu_initialized':False}))
'''

RUN = r'''
import json,os,pathlib,sys
root=pathlib.Path(ROOT);sys.path.insert(0,str(root/'source/tools/urma_coalesce_bench'))
import run as bench
argv=['--build',str(root/'build/urma_sgl'),'--output',OUTPUT,'--nodes',str(NODES),'--node-index',str(NODE),
      '--comm-ip',SEED,'--port',str(PORT),'--timeout',str(CASE_TIMEOUT),'--qps',QPS]
_,args=bench.parse_args(argv,dispatch=True)
if PHASE:
 import run_dispatch_nightly as nightly
 candidates=nightly.build_matrix(PHASE)
else:candidates=list(dict.fromkeys(bench.cases(args)))
matrix=[c for c in candidates if (c.six,c.two)==tuple(map(int,QPS.split(':'))) and c.name not in SKIP]
if ONLY_CASE:
 matrix=[c for c in matrix if c.name==ONLY_CASE]
 assert len(matrix)==1
assert matrix and all(c.direction=='write' and c.mesh_transport in ['urma','mem','all_urma','all_mem','all_mixed20','all_mixed40','all_mixed50','all_mixed60','all_mixed80','all_tail4k','all_tail8k'] for c in matrix)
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
summary['errors']=[{'rank':rank,'message':line[:300]} for rank,lines in logs.items() for line in lines if line.startswith(('FAIL ','VALIDATION_FAIL '))][:16]
summary['common_environment_error']=any(__import__('re').search(r' code=-?\d+|peer memory.*未就绪|打开 AIV ELF|注册 AIV|aclInit|aclrtSetDevice',item['message']) for item in summary['errors'])
state=batch/('node'+str(NODE)+'.json')
if state.is_file():
 try:batch_state=json.loads(state.read_text())
 except ValueError:batch_state={}
 summary['batch_complete']=batch_state.get('completed',False)
 summary['inner_timeout']=any(code is None for code in batch_state.get('exit',[]))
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
 valid=all(text.count('URMA_CASE_PASS key='+case.name+' rank='+str(rank)+' warmup=5 samples=5')==1 for rank,text in logs.items())
 explicit_fail=all(text.count('URMA_CASE_FAIL key='+case.name+' rank='+str(rank)+' warmup=5 samples=5')==1 for rank,text in logs.items())
 if valid and NODE==0:
  try:
   result=bench.read_result(None,NODES*8,case,lines=blocks.get(case.name,[]))
   bench.write_json(output/case.name/'result.json',result)
   summary['metrics'][case.name]={'p50_us':result['slowest_rank_us']['p50'],
    'bandwidth_gb_s_per_rank':result['bandwidth_gb_s_per_rank'],'payload_bytes':result['payload_bytes'],
    'clos_transport_bytes':result.get('clos_transport_bytes',{}),'mesh_transport_bytes':result['mesh_transport_bytes'],
    'source_slots_min_rank':result['source_slots_min_rank'],'source_window_bytes_min_rank':result['source_window_bytes_min_rank']}
  except (ValueError,OSError):valid=False
 summary['passed_cases' if valid else 'failed_cases' if explicit_fail else 'pending_cases'].append(case.name)
print(json.dumps(summary))
'''

BURST_RUN = r'''
import json,os,pathlib,sys
root=pathlib.Path(ROOT);sys.path.insert(0,str(root));sys.path.insert(0,str(root/'source/tools/urma_coalesce_bench'))
import burst_matrix as burst
from run import launch
assert NODES==8 and QPS=='16:16' and ONLY_CASE in burst.cases()
output=pathlib.Path(OUTPUT);output.mkdir(parents=True,exist_ok=True)
env=dict(os.environ,TILEXR_ENABLE_UDMA='1',TILEXR_UDMA_USE_PEER_MEM='0',TILEXR_WRITE_FP8_SCALE='0',
 TILEXR_UDMA_SHARED_QP_COUNT='32',TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT='16',TILEXR_COMM_ID=SEED+':'+str(PORT))
codes=launch(burst.commands(root,ONLY_CASE,NODE,PORT,SEED),range(NODE*8,(NODE+1)*8),env,output,110)
try:
 result=burst.validate(root,output,ONLY_CASE,NODE)
except (AssertionError,ValueError,OSError) as exc:
 result=dict(cases=[ONLY_CASE],passed_cases=[],failed_cases=[ONLY_CASE],batch_complete=False,error=type(exc).__name__+':'+str(exc)[:100])
(root/'watch-receipts'/RUN_ID).mkdir(parents=True,exist_ok=True)
(root/'watch-receipts'/RUN_ID/(ATTEMPT+'.json')).write_text(json.dumps(result))
raise SystemExit(0 if all(c==0 for c in codes) and result['batch_complete'] else 2)
'''
BURST_HARVEST = r'''
import json,pathlib,sys,re
root=pathlib.Path(ROOT);sys.path.insert(0,str(root));import burst_matrix as burst
output=pathlib.Path(OUTPUT)
try:
 summary=burst.validate(root,output,ONLY_CASE,NODE)
except (AssertionError,ValueError,OSError) as exc:
 summary=dict(cases=[ONLY_CASE],passed_cases=[],failed_cases=[ONLY_CASE],batch_complete=False,validation_error=str(exc)[:150])
summary['errors']=[{'rank':rank,'message':line[:300]} for rank in range(NODE*8,(NODE+1)*8)
 for path in [output/('rank'+str(rank)+'.log')] if path.is_file()
 for line in path.read_text(errors='replace').splitlines() if line.startswith('FAIL ')][:16]
summary['common_environment_error']=any(re.search(r' code=-?\d+|peer memory.*未就绪|打开 AIV ELF|注册 AIV|aclInit|aclrtSetDevice',e['message']) for e in summary['errors'])
print(json.dumps(summary))
'''
if suite=='burst':
 RUN=BURST_RUN;HARVEST=BURST_HARVEST
 NIGHTLY_PREPARE="import json;print(json.dumps({'nightly_cases':8,'local_cases':8,'npu_initialized':False}))"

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
        target_copy(destination,root/'rootinfo.watch.json')
        fields = dict(RUNTIME=runtime,SUITE=suite, ROOT=str(root), REVISION=revision, NODE=CONFIG['node'], SEED=CONFIG['seed'], ARTIFACTS=CONFIG['artifacts'],ADAPTER_SHA256=CONFIG.get('adapter_sha256'),SDK_ARTIFACTS=CONFIG.get('sdk_artifacts',{}).get(suite,[]))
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
    elif action == 'nightly_plan' and suite=='burst':
        source='import sys,json;sys.path.insert(0,'+repr(str(root))+');import burst_matrix as b;print(json.dumps({"phases":{"burst":{"nodes":8,"specs":b.cases(),"groups":{"16:16":list(b.cases())}}}}))'
        report.update(json.loads(container_python(source)),status='PASS',npu_test_run=False)
    elif action == 'nightly_plan':
        source = 'import pathlib,sys,json\nroot=pathlib.Path(' + repr(str(root)) + ')\n'
        source += "sys.path.insert(0,str(root/'source/tools/urma_coalesce_bench'));import run_dispatch_nightly as nightly;from dataclasses import asdict\n"
        source += "print(json.dumps({'phases':{phase:{'nodes':meta['nodes'],'specs':{c.name:asdict(c) for c in nightly.build_matrix(phase)},'groups':{q:[c.name for c in nightly.build_matrix(phase) if (c.six,c.two)==tuple(map(int,q.split(':')))] for q in ['8:8','16:8'] if any((c.six,c.two)==tuple(map(int,q.split(':'))) for c in nightly.build_matrix(phase))}} for phase,meta in nightly.PHASES.items()}}))\n"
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
        assert CONFIG['qps'] in (('16:16',) if suite=='burst' else ('8:8','16:8'))
        grouped=CONFIG.get('grouped_batch',False)
        rows = occupancy()
        if not all(x['state'] == 'idle' for x in rows):
            report.update(status='BUSY', devices=rows, npu_test_run=False)
        else:
            attempt = CONFIG['attempt']
            assert re.fullmatch('[A-Za-z0-9_.-]{1,64}', attempt)
            if (host_root / ('stop-' + attempt)).exists():
                raise RuntimeError('CLUSTER_STOP_REQUESTED')
            output = str(root / 'results/watch' / run_id / attempt)
            if grouped:assert not Path(output).exists(),'BATCH_OUTPUT_ALREADY_EXISTS'
            setup = 'source ' + shlex.quote(str(root / 'env.sh')) + '; '
            setup += 'export TILEXR_TEST_RUN_ID=' + shlex.quote(run_id) + ' TILEXR_UDMA_ROOTINFO_PATH=' + shlex.quote(str(root / 'rootinfo.watch.json')) + '; '
            setup += 'export TILEXR_WARMUP=5 TILEXR_SAMPLES=5; '
            params = dict(ROOT=str(root), NODE=CONFIG['node'], SEED=CONFIG['seed'], QPS=CONFIG['qps'],
                          SKIP=CONFIG.get('skip_cases', []), PORT=CONFIG['port'], OUTPUT=output,
                          RUN_ID=run_id, ATTEMPT=attempt, ONLY_CASE=CONFIG.get('case_name'),
                          PHASE=CONFIG.get('nightly_phase'), NODES=CONFIG.get('nodes', 8),CASE_TIMEOUT=CONFIG['batch_timeout_seconds'])
            if CONFIG.get('nightly_phase'):
                assert CONFIG['nightly_phase'] in ('base', 'groups32', 'groups64', 'ratio', 'tails','burst')
                assert CONFIG.get('nightly_long_run') is True and 0 < CONFIG['batch_timeout_seconds'] <= 1800
            else:
                assert 0 < CONFIG['batch_timeout_seconds'] <= 210
            source = '\n'.join(key + '=' + repr(value) for key, value in params.items()) + '\n' + RUN
            source_path = host_root / (attempt + '.py')
            source_path.write_text(source)
            target_copy(source_path,root/(attempt+'.py'))
            setup += 'exec python3 ' + shlex.quote(str(root / (attempt + '.py')))
            deadline = time.monotonic() + CONFIG['batch_timeout_seconds']
            reason = None
            current_case=None;case_started=time.monotonic();last_marker=None
            fields = dict(ROOT=str(root), OUTPUT=output, NODE=CONFIG['node'], SEED=CONFIG['seed'], QPS=CONFIG['qps'],
                          PHASE=CONFIG.get('nightly_phase'), NODES=CONFIG.get('nodes', 8), ONLY_CASE=CONFIG.get('case_name'))
            harvest_source = '\n'.join(key + '=' + repr(value) for key, value in fields.items()) + '\n' + HARVEST
            next_harvest = time.monotonic() + 15
            with (host_root / (attempt + '.log')).open('w') as log:
                process = subprocess.Popen(['bash','-c',setup] if runtime=='host' else ['docker','exec',CONTAINER,'bash','-c',setup], stdout=log, stderr=subprocess.STDOUT)
                report['npu_test_run'] = True
                try:
                    while process.poll() is None:
                        if (host_root / ('stop-' + attempt)).exists():
                            reason = 'CLUSTER_STOP_REQUESTED'
                            break
                        if time.monotonic() >= deadline:
                            reason = 'BATCH_WINDOW_ENDED' if grouped else 'PHASE_TIMEOUT' if CONFIG.get('nightly_phase') else 'WINDOW_ENDED'
                            break
                        try:process.wait(timeout=min(5,max(0.1,deadline-time.monotonic())))
                        except subprocess.TimeoutExpired:pass
                        if process.poll() is not None:
                            break
                        rows = occupancy()
                        snapshot=dict(updated_at=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),devices=rows)
                        (host_root/(attempt+'-occupancy.json')).write_text(json.dumps(snapshot))
                        rows,rechecked=confirm_occupancy(rows)
                        if rechecked:
                            report['occupancy_recheck']=dict(first=snapshot,confirmed=rows)
                            (host_root/(attempt+'-occupancy-recheck.json')).write_text(json.dumps(report['occupancy_recheck']))
                        if any(x['state'] == 'unknown' or x['foreign'] for x in rows):
                            report['occupancy_at_stop']=dict(updated_at=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),devices=rows)
                            reason = 'FOREIGN_PROCESS_OR_UNKNOWN_OCCUPANCY'
                            break
                        if grouped:
                            # 运行中只读取轻量进度，不解析样本、字节账本或汇总结果。
                            ranklog=Path(output)/'batches'/('qp'+CONFIG['qps'].replace(':','_'))/'rank0.log'
                            if CONFIG['node']==0 and ranklog.is_file():
                                with ranklog.open('rb') as f:
                                    f.seek(max(0,ranklog.stat().st_size-262144));tail=f.read().decode(errors='replace').splitlines()
                                markers=[line for line in tail if line.startswith(('URMA_CASE_BEGIN ','URMA_CASE_PASS key=','URMA_CASE_FAIL key='))]
                                if markers and markers[-1]!=last_marker:
                                    last_marker=markers[-1];case_started=time.monotonic()
                                    current_case=last_marker.split(' ',1)[1] if last_marker.startswith('URMA_CASE_BEGIN ') else None
                                if time.monotonic()-case_started>=CONFIG.get('case_timeout_seconds',120):
                                    reason='CASE_TIMEOUT' if current_case else 'BATCH_INIT_TIMEOUT'
                                    break
                        elif time.monotonic() >= next_harvest:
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
            if grouped:
                report.update(status='PASS' if remaining==0 and reason in (None,'BATCH_WINDOW_ENDED') else 'FAIL',
                              reason=reason,owned_remaining=remaining,output=output,deferred_harvest=True,
                              current_case=current_case,process_exit=process.returncode,
                              npu_released_at=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()))
                print(json.dumps(report));raise SystemExit(0 if report['status']=='PASS' else 2)
            saved = json.loads(container_python(harvest_source, 30))
            (host_root / (attempt + '-progress.json')).write_text(json.dumps(saved))
            report.update(saved, status='PASS' if saved.get('batch_complete') and not saved.get('failed_cases') and not reason and remaining == 0 else 'FAIL',
                          reason=reason, owned_remaining=remaining, output=output)
    elif action == 'harvest':
        assert not owned_pids(),'HARVEST_REQUIRES_NPU_RELEASE'
        attempt=CONFIG['attempt'];assert re.fullmatch('[A-Za-z0-9_.-]{1,64}',attempt)
        fields=dict(ROOT=str(root),OUTPUT=str(root/'results/watch'/run_id/attempt),NODE=CONFIG['node'],
                    NODES=CONFIG.get('nodes',8),SEED=CONFIG['seed'],QPS=CONFIG['qps'],
                    PHASE=CONFIG['nightly_phase'],ONLY_CASE=CONFIG.get('case_name'))
        saved=json.loads(container_python('\n'.join(k+'='+repr(v) for k,v in fields.items())+'\n'+HARVEST,60))
        if suite=='burst' and CONFIG.get('grouped_batch') and not saved.get('batch_complete'):
            saved['pending_cases']=saved.get('failed_cases',[]);saved['failed_cases']=[]
        report.update(saved,status='PASS',npu_test_run=False)
    else:
        raise ValueError('UNKNOWN_ACTION')
except Exception as exc:
    report.update(status='FAIL', error_type=type(exc).__name__, reason=str(exc)[:100] if isinstance(exc, RuntimeError) else None)
    if CONFIG['action'] == 'run':
        report['owned_remaining'] = cleanup()
        report['common_environment_error'] = True
print(json.dumps(report))
raise SystemExit(0 if report['status'] in ('PASS', 'OBSERVED', 'BUSY') else 2)

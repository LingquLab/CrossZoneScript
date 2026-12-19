"""Session-pinned .61/.62 baseline rerun with unchanged BS256 timing method."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import sys
import uuid
import time
from combine_pod3_61_62_config import HOSTS,REVISION,SESSION,PORTS,SDK_SHA256,PREFLIGHT_FILE
import combine_deploy_ep16 as deploy
import combine_ep16_correctness as runner
import combine_ep16_wait as occupancy
from combine_ep16_perf_analyze import summarize

TARGET = r'''from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import hashlib, json, os, re, shlex, shutil, signal, socket, subprocess, sys
root=Path('/home/cyj/DeepGEMM-Ascend-combine-30734fba0783')
logs=Path('/home/cyj')/run_name/phase
logs.mkdir(parents=True,exist_ok=False)
expected={'combine.o':'440106ccff57711592faa0db9c2fc829673a89fae6f112fbf271194bae80c313',
          'combine_distributed_host':'c5e7a7aeb452dc52a3c8384ac5973e4da6479398bae3a069945b5df1ca578dd0'}
for name,digest in expected.items():
    assert hashlib.sha256((root/'.build/pooled_combine'/name).read_bytes()).hexdigest()==digest
assert shutil.disk_usage(logs).free > 2*1024**3
profile = phase=='profile'
count = 60 if profile else 2
port = 29853 if profile else 29852
with socket.socket() as port_probe:
    port_probe.bind(("0.0.0.0",port))
assert hashlib.sha256(Path("/home/cyj/combine32-compare/install/lib64/libtile-comm.so").read_bytes()).hexdigest()==sdk_sha256
build = root/'.build/pooled_combine'
cann=Path('/usr/local/Ascend/ascend-toolkit/latest')
if not (cann/'bin/bisheng').is_file():
    cann=Path('/usr/local/Ascend/cann')
setup=next(p for p in [cann/'set_env.sh',cann.parent/'set_env.sh'] if p.is_file())
profiler=cann/'tools/profiler/bin/msprof'
if profile:
    build=logs/'profile-build'
    build.mkdir()
    (build/'combine.o').symlink_to(root/'.build/pooled_combine/combine.o')
    wrapper = '#!'+sys.executable+'\nimport os,sys\nargs=sys.argv[1:]\nrank=int(args[args.index("--node-rank")+1])*8+int(args[args.index("--local-rank")+1])\n'
    wrapper += 'profiler='+repr(str(profiler))+'\nnative='+repr(str(root/'.build/pooled_combine/combine_distributed_host'))+'\n'
    wrapper += 'output='+repr(str(logs/'profiler'))+'+"/rank-"+str(rank)\n'
    wrapper += 'os.execv(profiler,[profiler,"--output="+output,"--task-time=on","--ai-core=off","--aicpu=off",native,*args])\n'
    script=build/'combine_distributed_host'
    script.write_text(wrapper)
    script.chmod(0o755)
command=[sys.executable,str(root/'tests/megamoe_pooled/run_combine_distributed.py'),
         '--nnodes','2','--node-rank',str(node),'--master-addr','7.248.102.61',
         '--master-port',str(port),'--domain','0','--tokens','256','--topk','6',
         '--hidden','5120','--aivs','16','--iterations',str(count),'--timeout','600',
         '--build-dir',str(build),'--log-dir',str(logs/'ranks')]
lines=['set -e','source '+shlex.quote(str(setup)),
       'export TILEXR_UDMA_ROOTINFO_PATH=/etc/hccl_rootinfo.json',
       'export LD_LIBRARY_PATH=/home/cyj/combine32-compare/install/lib64:"${LD_LIBRARY_PATH:-}"',
       'exec '+shlex.join(command)]
report={'host':host,'node_rank':node,'phase':phase,'log_root':str(logs),'status':'FAIL',
        'source_commit':'30734fba0783ca100ed870a3d8d99407ce8a6bc3','npu_launched':False}
try:
    info=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10)
    report['device_models']=sorted(set(re.findall(r'\b(?:Ascend\s*)?(?:910|950)[A-Za-z0-9_-]*\b',info.stdout)))
    freq=subprocess.run(['npu-smi','info','-t','freq','-i','0'],capture_output=True,text=True,timeout=10)
    report['frequency_device0']=[line.strip()[:120] for line in freq.stdout.splitlines()
                                 if re.search(r'aicore|aivector|ai_core',line,re.I)][:4]
except (OSError,subprocess.TimeoutExpired):
    report['device_metadata']='unavailable'
with (logs/'launcher.log').open('wb') as capture:
    process=subprocess.Popen(['bash','-lc','\n'.join(lines)],stdin=subprocess.DEVNULL,
                             stdout=capture,stderr=subprocess.STDOUT,start_new_session=True)
    report.update(npu_launched=True,launcher_pid=process.pid)
    (logs/'receipt.json').write_text(json.dumps(report,indent=2))
    try:
        code=process.wait(timeout=625)
    except subprocess.TimeoutExpired:
        process.send_signal(signal.SIGTERM)
        try:
            code=process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            code=process.wait(timeout=5)
            report['cleanup_indeterminate']=True
        report['outer_timeout']=True
report['launcher_exit_code']=code
results=list((logs/'ranks').glob('node*/result.json'))
passed=[]
rounds=0
errors=[]
if len(results)==1:
    result=json.loads(results[0].read_text())
    report['launcher_status']=result['status']
    report['log_dir']=str(results[0].parent)
    report['cleanup_errors']=result.get('cleanup_errors',[])
    if 'reason' in result:
        report['reason']=result['reason'][:180]
    for rank in range(node*8,node*8+8):
        path=results[0].parent/('rank_'+str(rank)+'.log')
        text=path.read_bytes()[-262144:].decode('utf-8',errors='replace') if path.is_file() else ''
        marker='POOLED_COMBINE_PASS rank='+str(rank)+' world=16 iterations='+str(count)
        if sum(line.strip()==marker for line in text.splitlines())==1:
            passed.append(rank)
        epochs=re.findall(r'^ROUND_PASS rank='+str(rank)+r' world=16 epoch=(\d+) blocks=\d+\r?$',text,re.M)
        if sorted(map(int,epochs))==list(range(1,count+1)):
            rounds+=count
        failures=[line[:200] for line in text.splitlines() if line.startswith('POOLED_COMBINE_FAIL')]
        if not failures and rank not in passed:
            failures=[line[:180] for line in text.splitlines() if re.search(r'\b(?:ERROR|Error|failed|errorCode)\b',line)]
        errors.extend(failures[:2])
report.update(passed_ranks=passed,round_passes=rounds,errors=errors[:3])
remaining=[]
native=str(root/'.build/pooled_combine/combine_distributed_host').encode()
for path in Path('/proc').glob('[0-9]*/cmdline'):
    try:
        parts=path.read_bytes().split(b'\0')
        if parts and ((parts[0]==native and str(port).encode() in parts) or any(run_name.encode() in part for part in parts)):
            remaining.append(int(path.parent.name))
    except OSError:
        pass
report['own_ranks_remaining']=remaining
ok=code==0 and len(passed)==8 and rounds==8*count and not errors and not remaining and not report.get('cleanup_errors') and not report.get('cleanup_indeterminate')
if profile and ok:
    def parse_rank(rank):
        directory=logs/'profiler'/('rank-'+str(rank))
        if not list(directory.rglob('op_summary*.csv')):
            export='source '+shlex.quote(str(setup))+'\n'+shlex.join([str(profiler),'--export=on','--output='+str(directory)])
            with (logs/('export-'+str(rank)+'.log')).open('wb') as capture:
                exported=subprocess.run(['bash','-lc',export],stdin=subprocess.DEVNULL,stdout=capture,stderr=subprocess.STDOUT,timeout=90)
            if exported.returncode:
                return {'rank':rank,'status':'FAIL','reason':'OFFICIAL_EXPORT_FAILED'}
        try:
            return read_rank(directory,rank)
        except (OSError,ValueError) as error:
            return {'rank':rank,'status':'FAIL','reason':type(error).__name__}
    with ThreadPoolExecutor(max_workers=2) as pool:
        report['profiles']=list(pool.map(parse_rank,range(node*8,node*8+8)))
    ok=all(item['status']=='PASS' for item in report['profiles'])
    if not ok:
        report['profile_failure']=[{key:value for key,value in item.items()
                                   if key in ['rank','reason','expected','actual','csv_files']}
                                  for item in report['profiles'] if item['status']!='PASS'][:1]
report['status']='PASS' if ok else 'FAIL'
(logs/'node-summary.json').write_text(json.dumps(report,indent=2))
print('CZD_EP16_PERF_NODE '+json.dumps(report,sort_keys=True))
'''

def emit(result):
    Path('combine-pod3-61-62-performance-summary.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    output=json.loads(json.dumps(result))
    for phase in ['correctness','profile']:
        for node in output.get(phase,[]):
            for item in node.get('profiles',[]):
                item.pop('samples_us',None)
    if result['status']!='PASS':
        for phase in ['correctness','profile']:
            for node in output.get(phase,[]):
                node.pop('profiles',None)
    print(json.dumps(output,sort_keys=True),file=sys.stdout if result['status']=='PASS' else sys.stderr)
    return 0 if result['status']=='PASS' else 1

def main():
    deploy.HOSTS=HOSTS
    result={'status':'BLOCKED','world':16,'tokens_per_rank':256,'hidden':5120,'topk':6,
            'dtype':'BF16','aivs':16,'shared':0,'rms':False,'warmup':10,'measured':50,
            'metric':'msprof Task Duration(us), per-iteration maximum over 16 ranks',
            'source_commit':'30734fba0783ca100ed870a3d8d99407ce8a6bc3'}
    preflight=json.loads(Path(PREFLIGHT_FILE).read_text(encoding='utf-8'))
    assert preflight['ready'] and preflight['status']=='PASS'
    assert preflight['source_commit']==REVISION and preflight['session']==SESSION
    assert [item['host'] for item in preflight['hosts']]==list(HOSTS)
    assert preflight['correctness_port']==PORTS[0] and preflight['profile_port']==PORTS[1]
    assert 0 <= time.time()-preflight['checked_at_unix'] <= 3600
    result.update(hosts=list(HOSTS),session=SESSION,correctness_port=PORTS[0],profile_port=PORTS[1])
    run_name='combine-ep16-bs256-rerun-79d46ef6-'+uuid.uuid4().hex[:12]
    result['run_name']=run_name
    analyzer=Path(__file__).with_name('combine_ep16_perf_analyze.py').read_text(encoding='utf-8')
    for phase in ['correctness','profile']:
        with ThreadPoolExecutor(max_workers=2) as pool:
            states=list(pool.map(occupancy.wait_host,deploy.HOSTS))
        if not all(item.get('safe_to_use') for item in states):
            result.update(reason='DEVICES_OCCUPIED',occupancy=states)
            return emit(result)
        def run(item):
            node,host=item
            code=('host='+repr(host)+'\nnode='+repr(node)+'\nphase='+repr(phase)+'\nrun_name='+repr(run_name)+'\nsdk_sha256='+repr(SDK_SHA256)+'\n'+analyzer+'\n'+TARGET)
            return runner.remote_program(host,code,'CZD_EP16_PERF_NODE ',1050)
        with ThreadPoolExecutor(max_workers=2) as pool:
            result[phase]=list(pool.map(run,enumerate(deploy.HOSTS)))
        if not all(item.get('status')=='PASS' for item in result[phase]):
            result.update(status='FAIL',reason=phase.upper()+'_FAILED')
            return emit(result)
    ranks=[item for node in result['profile'] for item in node['profiles']]
    assert sorted(item['rank'] for item in ranks)==list(range(16))
    critical=[max(item['samples_us'][iteration] for item in ranks) for iteration in range(50)]
    result['critical_rank_statistics']=summarize(critical)
    result['all_rank_statistics']=summarize([value for item in ranks for value in item['samples_us']])
    result['rank_median_range_us']=[min(item['statistics']['median_us'] for item in ranks),max(item['statistics']['median_us'] for item in ranks)]
    result['status']='PASS'
    return emit(result)

if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','category':type(error).__name__}),file=sys.stderr)
        sys.exit(1)

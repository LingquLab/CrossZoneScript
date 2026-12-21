"""Run the exact plain CLI after a joint idle gate; keep only accepted evidence."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse,json,math,statistics,sys,time,uuid
import combine_ep16_correctness as runner
import combine_ep16_wait as occupancy
from combine_b45a6f4_prepare import REVISION,HOSTS,DESTINATION,SETTINGS,SDK_HASH
from combine_each_clock_merge import phase_clocks
from combine_00d682d_light_analyze import summarize
SUMMARY=Path('combine-6162-b45a6f4-plain-summary.json')
RUN=r'''from pathlib import Path
import hashlib,json,os,re,shlex,shutil,signal,subprocess,sys,traceback
root=Path(destination);deployment=json.loads((root/'.combine-deployment.json').read_text())
assert deployment['commit']==revision
for relative in ('tests/megamoe_pooled/run_combine_profile.py','tests/megamoe_pooled/combine_occupancy.py','tests/megamoe_pooled/run_combine_distributed.py'):
    assert hashlib.sha256((root/relative).read_bytes()).hexdigest()==deployment['files'][relative]
sys.path.insert(0,str(root/'tests/megamoe_pooled'))
import run_combine_profile as profile
folder=profile.directory('plain')
assert json.loads((folder/'build.json').read_text())==expected
assert profile.hashes(folder)==expected['hashes']
logs=Path('/home/cyj')/run_name/('attempt'+str(attempt)+'-node'+str(node));logs.mkdir(parents=True,exist_ok=False)
assert shutil.disk_usage(logs).free>512*1024**2
cann=Path('/usr/local/Ascend/cann-9.2.0');sdk=Path('/home/cyj/combine32-compare/install')
assert hashlib.sha256((sdk/'lib64/libtile-comm.so').read_bytes()).hexdigest()==sdk_hash
setup=next(p for p in (cann/'set_env.sh',cann.parent/'set_env.sh') if p.is_file())
command=['set -e','source '+shlex.quote(str(setup)),'export TILEXR_PREFIX='+shlex.quote(str(sdk)),
    'export LD_LIBRARY_PATH='+shlex.quote(str(sdk/'lib64'))+':"${LD_LIBRARY_PATH:-}"',
    'export PATH='+shlex.quote(str(cann/'tools/profiler/bin'))+':"$PATH"',
    'export TILEXR_UDMA_ROOTINFO_PATH=/etc/hccl_rootinfo.json','export PYTHONDONTWRITEBYTECODE=1',
    'cd '+shlex.quote(str(root)),
    'exec '+shlex.join([sys.executable,'tests/megamoe_pooled/run_combine_profile.py','run',str(node),'7.248.102.61','--mode','plain'])]
report={'host':host,'node_rank':node,'revision':revision,'mode':'plain','attempt':attempt,'log_root':str(logs),'status':'FAIL','npu_launched':None}
with (logs/'native-cli.log').open('wb') as capture:
    process=subprocess.Popen(['bash','-lc','\n'.join(command)],stdin=subprocess.DEVNULL,stdout=capture,stderr=subprocess.STDOUT,start_new_session=True)
    report['launcher_pid']=process.pid;(logs/'receipt.json').write_text(json.dumps(report,indent=2))
    try:code=process.wait(timeout=790)
    except subprocess.TimeoutExpired:
        process.send_signal(signal.SIGTERM)
        try:code=process.wait(timeout=25)
        except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGKILL);code=process.wait(timeout=5);report['cleanup_indeterminate']=True
        report['outer_timeout']=True
report['exit_code']=code
text=(logs/'native-cli.log').read_text(encoding='utf-8',errors='replace')
roots=re.findall(r'^Logs (.+)\r?$',text,re.M)
if len(roots)==1:
    run_root=Path(roots[0].strip()).resolve();assert run_root.is_relative_to(profile.ROOT)
    report['run_root']=str(run_root)
    launches=list((run_root/'plain').glob('node*/launch.json'))
    report['npu_launched']=bool(launches)
    try:
        report.update(collect_plain_node(root,run_root,node,expected))
        assert code==(0 if report['status']=='PASS' else 1),'CLI_EXIT_CONTRACT'
    except Exception as error:
        (logs/'analysis-error.log').write_text(traceback.format_exc());report.update(status='FAIL',correctness_status='FAIL',analysis_error=type(error).__name__)
        paths=list((run_root/'plain').glob('node*/result.json'))
        if len(paths)==1:
            local=json.loads(paths[0].read_text());report['native_launcher_status']=local.get('status');report['cleanup_errors']=local.get('cleanup_errors',[])
else:report['failure_stage']='NATIVE_LOG_ROOT'
remaining=[];native=str(folder/'combine_distributed_host').encode()
for proc in Path('/proc').glob('[0-9]*/cmdline'):
    try:
        parts=proc.read_bytes().split(b'\0')
        if native in parts and b'29930' in parts:remaining.append(int(proc.parent.name))
    except OSError:pass
report['own_ranks_remaining']=remaining
if remaining or report.get('cleanup_indeterminate') or report.get('outer_timeout'):report['status']='FAIL'
(logs/'node-summary.json').write_text(json.dumps(report,indent=2))
print('CZD_CONSOLIDATED_NODE '+json.dumps(report,sort_keys=True))
'''
def program(host,node,prepared,run_name,attempt):
    clock=Path(__file__).with_name('combine_each_clock_analyze.py').read_text(encoding='utf-8')
    collect=Path(__file__).with_name('combine_b45a6f4_collect.py').read_text(encoding='utf-8')
    return ('host='+repr(host)+'\nnode='+repr(node)+'\nrevision='+repr(REVISION)+'\ndestination='+repr(DESTINATION)+
            '\nexpected='+repr(prepared['nodes'][node]['manifest'])+'\nsdk_hash='+repr(SDK_HASH)+
            '\nrun_name='+repr(run_name)+'\nattempt='+repr(attempt)+'\n'+clock+'\n'+collect+'\n'+RUN)

def native_summary(nodes,run_name):
    code=r'''from pathlib import Path
import json,subprocess,sys
root=Path(destination);assert json.loads((root/'.combine-deployment.json').read_text())['commit']==revision
folder=Path('/home/cyj')/run_name/'native-summary';folder.mkdir(parents=True,exist_ok=False)
paths=[]
for r in reports:
    p=folder/('node'+str(r['node'])+'.json');p.write_text(json.dumps(r,indent=2));paths.append(str(p))
p=subprocess.run([sys.executable,str(root/'tests/megamoe_pooled/run_combine_profile.py'),'summary',*paths],capture_output=True,text=True,timeout=90)
(folder/'summary.stdout').write_text(p.stdout);(folder/'summary.stderr').write_text(p.stderr)
assert p.returncode==0,'NATIVE_SUMMARY_FAILED'
print('CZD_CONSOLIDATED_SUMMARY '+json.dumps({'host':host,'status':'PASS','summary':json.loads(p.stdout),'log_dir':str(folder)}))
'''
    prelude='host='+repr(HOSTS[0])+'\nrevision='+repr(REVISION)+'\ndestination='+repr(DESTINATION)+'\nrun_name='+repr(run_name)+'\nreports='+repr([n['native_report'] for n in nodes])+'\n'
    data=runner.remote_program(HOSTS[0],prelude+code,'CZD_CONSOLIDATED_SUMMARY ',125);assert data['status']=='PASS'
    return data['summary']

def compact(node):
    return {k:v for k,v in node.items() if k not in ('native_report','clock_checks')}

def emit(result):
    SUMMARY.write_text(json.dumps(result,indent=2),encoding='utf-8')
    out={k:v for k,v in result.items() if k not in ('nodes','availability','attempts')}
    out['nodes']=[compact(n) for n in result.get('nodes',[])]
    out['attempts']=[{'attempt':r['attempt'],'accepted':r['accepted'],'nodes':[compact(n) for n in r['nodes']]} for r in result['attempts']]
    if result['status']!='PASS':
        out={k:out[k] for k in ('status','revision','run_name','launch_state','npu_launched','reason','nodes') if k in out}
        out['nodes']=[{k:n[k] for k in ('host','status','correctness_status','exit_code','log_root','analysis_error','native_launcher_status','cleanup_errors','monitor','own_ranks_remaining','outer_timeout','cleanup_indeterminate','reason') if k in n} for n in out.get('nodes',[])]
    text=json.dumps(out,sort_keys=True);assert len(text.encode())<(50000 if result['status']=='PASS' else 3800)
    print(text,file=sys.stdout if result['status']=='PASS' else sys.stderr)
    return 0 if result['status']=='PASS' else 1

def main():
    p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
    args=json.loads(p.parse_args().args_file.read_text(encoding='utf-8'));assert args['revision']==REVISION
    prepared=json.loads(Path('combine-6162-b45a6f4-profile-prepared.json').read_text(encoding='utf-8'))
    assert prepared['status']=='PASS' and prepared['revision']==REVISION and prepared['hosts']==list(HOSTS) and prepared['settings']==SETTINGS
    assert prepared['nodes'][0]['manifest']==prepared['nodes'][1]['manifest']
    result={'status':'BLOCKED','revision':REVISION,'hosts':list(HOSTS),'run_name':'combine-6162-b45a6f4-plain-'+uuid.uuid4().hex[:12],
        'implementation':'pooled-combine-v8','mode':'plain','settings':SETTINGS,'world':16,'tokens_per_rank':256,'hidden':5120,'topk':6,'dtype':'BF16',
        'aivs':16,'send_aivs':8,'reduce_aivs':8,'wqe_batch':32,'slice_channels':5120,'shared':0,'rms':False,
        'iterations':30,'warmup':10,'measured':20,'clock_align':1,'clock_align_mode':'each','kernel':'pooled_combine_snapshot',
        'metric':'Exact named Combine msprof Task Duration(us), per-epoch maximum over 16 ranks','launch_state':'PRELAUNCH','npu_launched':False,'availability':[],'attempts':[]}
    deadline=time.monotonic()+4800
    for attempt in range(1,4):
        if deadline-time.monotonic()<1100:result['reason']='BOUNDED_RUN_TIME_EXHAUSTED';return emit(result)
        while True:
            with ThreadPoolExecutor(max_workers=2) as pool:states=list(pool.map(occupancy.wait_host,HOSTS))
            result['availability'].append({'attempt':attempt,'hosts':states});SUMMARY.write_text(json.dumps(result,indent=2),encoding='utf-8')
            if all(s.get('safe_to_use') is True for s in states):break
            if any(s.get('status') not in ('idle','busy') for s in states):result['reason']='OCCUPANCY_INDETERMINATE';return emit(result)
            if deadline-time.monotonic()<1100:result['reason']='DEVICES_OCCUPIED';return emit(result)
        result.update(launch_state='PENDING_REMOTE_RESULTS',npu_launched=None);SUMMARY.write_text(json.dumps(result,indent=2),encoding='utf-8')
        def run(item):
            node,host=item
            return runner.remote_program(host,program(host,node,prepared,result['run_name'],attempt),'CZD_CONSOLIDATED_NODE ',880)
        with ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(run,enumerate(HOSTS)))
        result['nodes']=nodes;result['launch_state']='REMOTE_RESULTS_RECEIVED';result['npu_launched']=any(n.get('npu_launched') is True for n in nodes)
        accepted=all(n.get('status')=='PASS' and n.get('monitor',{}).get('performance_valid') is True for n in nodes)
        result['attempts'].append({'attempt':attempt,'accepted':accepted,'nodes':nodes});SUMMARY.write_text(json.dumps(result,indent=2),encoding='utf-8')
        if accepted:result.update(accepted_attempt=attempt,performance_valid=True);break
        if not all(n.get('status') in ('PASS','CONTAMINATED') and n.get('correctness_status')=='PASS' and not n.get('own_ranks_remaining') for n in nodes):
            result.update(status='FAIL',reason='NATIVE_RUN_OR_VALIDATION_FAILED');return emit(result)
        if attempt==3:result['reason']='REPEATED_CONTAMINATION';return emit(result)
    official=native_summary(nodes,result['run_name']);result['native_summary']=official
    samples={rank:nodes[rank//8]['native_report']['samples_us'][str(rank)] for rank in range(16)}
    maxima=[max(values[i] for values in samples.values()) for i in range(20)];st=summarize(maxima)
    assert official['epoch_maxima_us']==maxima
    for a,b in (('p50_us','median_us'),('mean_us','mean_us'),('p95_us','p95_us'),('min_us','min_us'),('max_us','max_us'),('stddev_us','stddev_us')):
        assert math.isclose(official[a],st[b],rel_tol=0,abs_tol=1e-10)
    clocks,_=phase_clocks(nodes,10,30);clocks.pop('release_skew_by_epoch',None)
    result.update(statistics=st,epoch_maxima_us=maxima,clock_alignment=clocks,rank_medians_us={str(r):statistics.median(v) for r,v in samples.items()},
        checked_rank_rounds=480,retained_rank_samples=320,binary_bytes=prepared['nodes'][0]['binary_bytes'])
    result['manifest']={k:prepared['nodes'][0]['manifest'][k] for k in ('implementation','mode','settings','hashes')}
    result['status']='PASS';return emit(result)

if __name__=='__main__':
    try:sys.exit(main())
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','category':type(error).__name__,'launch_state':'INSPECT_SAVED_RECEIPTS'}),file=sys.stderr);sys.exit(1)

"""Run the unmodified V0-V3 CLI on both nodes and its native summary command."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from pathlib import Path
import argparse
import contextlib
import io
import json
import math
import statistics
import sys
import time
import uuid
import combine_ep16_correctness as runner
import combine_ep16_wait as occupancy
from combine_a1c7be3_variants_prepare import REVISION,HOSTS,DESTINATION,VARIANTS,SDK_HASH
from combine_each_clock_merge import phase_clocks
from combine_00d682d_light_analyze import summarize

SUMMARY=Path('combine-6162-a1c7be3-variants-performance-summary.json')
RUN=r'''from pathlib import Path
import hashlib,json,os,re,shlex,shutil,signal,subprocess,sys,traceback
root=Path(destination)
deployment=json.loads((root/'.combine-deployment.json').read_text())
assert deployment['commit']==revision
for relative in ('tests/megamoe_pooled/run_combine_variants.py','tests/megamoe_pooled/run_combine_distributed.py'):
    assert hashlib.sha256((root/relative).read_bytes()).hexdigest()==deployment['files'][relative]
sys.path.insert(0,str(root/'tests/megamoe_pooled'))
import run_combine_variants as variants
assert {k:list(v) for k,v in variants.VARIANTS.items()}==expected
for name in expected:
    folder=variants.directory(name,False)
    assert variants.hashes(folder)==expected_builds[name]['hashes']
    assert json.loads((folder/'variant.json').read_text())=={
        'variant':name,'flags':expected[name],'light':False,'hashes':expected_builds[name]['hashes']}
logs=Path('/home/cyj')/run_name/('plain-node'+str(node))
logs.mkdir(parents=True,exist_ok=False)
assert shutil.disk_usage(logs).free>512*1024**2
cann=Path('/usr/local/Ascend/cann-9.2.0');sdk=Path('/home/cyj/combine32-compare/install')
assert hashlib.sha256((sdk/'lib64/libtile-comm.so').read_bytes()).hexdigest()==sdk_hash
setup=next(p for p in (cann/'set_env.sh',cann.parent/'set_env.sh') if p.is_file())
command=['set -e','source '+shlex.quote(str(setup)),
         'export TILEXR_PREFIX='+shlex.quote(str(sdk)),
         'export LD_LIBRARY_PATH='+shlex.quote(str(sdk/'lib64'))+':"${LD_LIBRARY_PATH:-}"',
         'export PATH='+shlex.quote(str(cann/'tools/profiler/bin'))+':"$PATH"',
         'export TILEXR_UDMA_ROOTINFO_PATH=/etc/hccl_rootinfo.json',
         'export PYTHONDONTWRITEBYTECODE=1','cd '+shlex.quote(str(root)),
         'exec '+shlex.join([sys.executable,'tests/megamoe_pooled/run_combine_variants.py','run',str(node),'7.248.102.61','--port','29930'])]
report={'host':host,'node_rank':node,'revision':revision,'log_root':str(logs),'npu_launched':False,'status':'FAIL'}
with (logs/'unified-run.log').open('wb') as capture:
    process=subprocess.Popen(['bash','-lc','\n'.join(command)],stdin=subprocess.DEVNULL,
                             stdout=capture,stderr=subprocess.STDOUT,start_new_session=True)
    report.update(npu_launched=True,launcher_pid=process.pid)
    (logs/'receipt.json').write_text(json.dumps(report,indent=2))
    try:code=process.wait(timeout=2700)
    except subprocess.TimeoutExpired:
        process.send_signal(signal.SIGTERM)
        try:code=process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill();code=process.wait(timeout=5);report['cleanup_indeterminate']=True
        report['outer_timeout']=True
report['exit_code']=code
text=(logs/'unified-run.log').read_text(encoding='utf-8',errors='replace')
report['started_variants']=re.findall(r'^Run (v[0-3]) on node '+str(node)+r' port \d+\r?$',text,re.M)
roots=re.findall(r'^Logs (.+)\r?$',text,re.M)
paths=re.findall(r'^Report (.+)\r?$',text,re.M)
if len(roots)==1:
    run_root=Path(roots[0].strip()).resolve()
    if run_root.is_relative_to(variants.ROOT):report['run_root']=str(run_root)
if code==0 and len(paths)==1 and 'run_root' in report:
    try:
        assert Path(paths[0].strip()).resolve()==Path(report['run_root'])/('node'+str(node)+'.json')
        report.update(collect_plain_node(root,Path(report['run_root']),node,expected_builds))
    except Exception as error:
        (logs/'analysis-error.log').write_text(traceback.format_exc())
        report.update(status='FAIL',analysis_error=type(error).__name__)
else:
    report['failure_stage']='UNIFIED_RUN_OR_REPORT'
    if 'run_root' in report:
        partial={}
        for name in variants.VARIANTS:
            found=list((Path(report['run_root'])/name).glob('node*/result.json'))
            if len(found)==1:
                item=json.loads(found[0].read_text())
                partial[name]={'native_launcher_status':item.get('status'),'log_dir':str(found[0].parent),
                               'cleanup_errors':item.get('cleanup_errors',[])}
        report['partial_phases']=partial
remaining=[]
natives={str(variants.directory(name,False)/'combine_distributed_host').encode() for name in variants.VARIANTS}
ports={str(p).encode() for p in range(29930,29934)}
for path in Path('/proc').glob('[0-9]*/cmdline'):
    try:
        parts=path.read_bytes().split(b'\0')
        if natives.intersection(parts) and ports.intersection(parts):remaining.append(int(path.parent.name))
    except OSError:pass
report['own_ranks_remaining']=remaining
if remaining or report.get('cleanup_indeterminate'):report['status']='FAIL'
(logs/'node-summary.json').write_text(json.dumps(report,indent=2))
print('CZD_VARIANTS_NODE '+json.dumps(report,sort_keys=True))
'''


def program(host,node,prepared,run_name):
    helper=Path(__file__).with_name('combine_a1c7be3_variants_collect.py').read_text(encoding='utf-8')
    clock=Path(__file__).with_name('combine_each_clock_analyze.py').read_text(encoding='utf-8')
    helper=helper.replace('    from combine_each_clock_analyze import read_clock_rank\n','')
    return ('host='+repr(host)+'\nnode='+repr(node)+'\nrevision='+repr(REVISION)+'\ndestination='+repr(DESTINATION)+
            '\nexpected='+repr(VARIANTS)+'\nexpected_builds='+repr(prepared['nodes'][node]['builds'])+
            '\nsdk_hash='+repr(SDK_HASH)+'\nrun_name='+repr(run_name)+'\n'+clock+'\n'+helper+'\n'+RUN)


def compact_node(node):
    output={k:node[k] for k in ('host','node_rank','status','revision','exit_code','log_root','run_root','report_path',
        'npu_launched','own_ranks_remaining','started_variants','partial_phases','failure_stage','analysis_error','outer_timeout','cleanup_indeterminate','reason') if k in node}
    output['checks']={name:{k:v for k,v in phase.items() if k!='clock_checks'} for name,phase in node.get('checks',{}).items()}
    return output


def emit(result):
    SUMMARY.write_text(json.dumps(result,indent=2),encoding='utf-8')
    output={k:v for k,v in result.items() if k not in ('nodes','availability')}
    output['nodes']=[compact_node(n) for n in result.get('nodes',[])]
    if result['status']!='PASS':
        output={k:output[k] for k in ('status','revision','run_name','npu_launched','launch_state','reason','nodes') if k in output}
    if result['status']!='PASS':
        for node in output.get('nodes',[]):
            node['checks']={name:row['status'] for name,row in node.get('checks',{}).items()}
            if 'partial_phases' in node:
                node['partial_phases']={name:row.get('native_launcher_status') for name,row in node['partial_phases'].items()}
    text=json.dumps(output,sort_keys=True)
    assert len(text.encode())<(60000 if result['status']=='PASS' else 3800)
    print(text,file=sys.stdout if result['status']=='PASS' else sys.stderr)
    return 0 if result['status']=='PASS' else 1


def compare_native_reports(nodes,run_name):
    """Copy both reports to node 0 and execute the exact candidate summary CLI."""
    code = """from pathlib import Path
import json,subprocess,sys
root=Path(destination)
assert json.loads((root/'.combine-deployment.json').read_text())['commit']==revision
folder=Path('/home/cyj')/run_name/'native-summary'
folder.mkdir(parents=True,exist_ok=False)
paths=[]
for report in reports:
    path=folder/('node'+str(report['node'])+'.json')
    path.write_text(json.dumps(report,indent=2));paths.append(path)
p=subprocess.run([sys.executable,str(root/'tests/megamoe_pooled/run_combine_variants.py'),'summary',*[str(p) for p in paths]],
                 capture_output=True,text=True,timeout=90)
(folder/'summary.stdout').write_text(p.stdout);(folder/'summary.stderr').write_text(p.stderr)
assert p.returncode==0, 'NATIVE_SUMMARY_FAILED'
summary=json.loads(p.stdout)
(folder/'summary.json').write_text(json.dumps(summary,indent=2))
print('CZD_VARIANTS_SUMMARY '+json.dumps({'host':host,'status':'PASS','summary':summary,'log_dir':str(folder)}))
"""
    prelude=('host='+repr(HOSTS[0])+'\nrevision='+repr(REVISION)+'\ndestination='+repr(DESTINATION)+
             '\nrun_name='+repr(run_name)+'\nreports='+repr([n['native_report'] for n in nodes])+'\n')
    out=runner.remote_program(HOSTS[0],prelude+code,'CZD_VARIANTS_SUMMARY ',125)
    assert out['status']=='PASS'
    return out['summary']


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    prepared=json.loads(Path('combine-6162-a1c7be3-variants-prepared.json').read_text(encoding='utf-8'))
    assert prepared['status']=='PASS' and prepared['revision']==args['revision']==REVISION
    assert prepared['hosts']==list(HOSTS) and prepared['variants']==VARIANTS and prepared['destination']==DESTINATION
    assert [n['host'] for n in prepared['nodes']]==list(HOSTS)
    for name in VARIANTS:
        assert prepared['nodes'][0]['builds'][name]['hashes']==prepared['nodes'][1]['builds'][name]['hashes']
    result={'status':'BLOCKED','revision':REVISION,'hosts':list(HOSTS),'variants':VARIANTS,
            'run_name':'combine-6162-a1c7be3-variants-'+uuid.uuid4().hex[:12],
            'world':16,'tokens_per_rank':256,'hidden':5120,'topk':6,'dtype':'BF16','aivs':16,'shared':0,'rms':False,
            'iterations':30,'warmup':10,'measured':20,'clock_align':1,'clock_align_mode':'each',
            'metric':'Exact named Combine msprof Task Duration(us), per-epoch maximum over 16 ranks',
            'availability_scope':'All sixteen devices idle before the unified four-variant benchmark batch',
            'npu_launched':False,'launch_state':'PRELAUNCH','availability':[]}
    for attempt in range(1,4):
        with ThreadPoolExecutor(max_workers=2) as pool:states=list(pool.map(occupancy.wait_host,HOSTS))
        result['availability'].append({'attempt':attempt,'utc':datetime.now(timezone.utc).isoformat(),'hosts':states})
        SUMMARY.write_text(json.dumps(result,indent=2),encoding='utf-8')
        if all(s.get('safe_to_use') is True for s in states):break
        if any(s.get('status') not in ('idle','busy') for s in states):
            result['reason']='OCCUPANCY_INDETERMINATE';return emit(result)
        if attempt==3:result['reason']='DEVICES_OCCUPIED';return emit(result)
        time.sleep(5)
    result.update(launch_state='PENDING_REMOTE_RESULTS',npu_launched=None);SUMMARY.write_text(json.dumps(result,indent=2),encoding='utf-8')
    def run(item):
        node,host=item
        return runner.remote_program(host,program(host,node,prepared,result['run_name']),'CZD_VARIANTS_NODE ',2820)
    with ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(run,enumerate(HOSTS)))
    result['nodes']=nodes;result['launch_state']='REMOTE_RESULTS_RECEIVED'
    result['npu_launched']=True if any(n.get('npu_launched') is True for n in nodes) else (False if all(n.get('npu_launched') is False for n in nodes) else None)
    SUMMARY.write_text(json.dumps(result,indent=2),encoding='utf-8')
    if not all(n.get('status')=='PASS' for n in nodes):
        result.update(status='FAIL',reason='UNIFIED_RUN_OR_NODE_VALIDATION_FAILED');return emit(result)
    native=compare_native_reports(nodes,result['run_name']);result['native_summary']=native
    phases={}
    for name,flags in VARIANTS.items():
        reports=[n['native_report']['phases'][name] for n in nodes]
        assert reports[0]['hashes']==reports[1]['hashes']
        samples={rank:reports[rank//8]['samples_us'][str(rank)] for rank in range(16)}
        maxima=[max(values[i] for values in samples.values()) for i in range(20)]
        stat=summarize(maxima);nstat=native['results'][name]
        for key,full in (('p50_us','median_us'),('mean_us','mean_us'),('p95_us','p95_us')):
            assert math.isclose(nstat[key],stat[full],rel_tol=0,abs_tol=1e-10)
        clocks,_=phase_clocks([n['checks'][name] for n in nodes],10,30)
        clocks.pop('release_skew_by_epoch',None)
        phases[name]={'status':'PASS','flags':flags,'hashes':reports[0]['hashes'],'statistics':stat,
            'epoch_maxima_us':maxima,'clock_alignment':clocks,'checked_rank_rounds':480,'retained_rank_samples':320,
            'rank_medians_us':{str(rank):statistics.median(values) for rank,values in samples.items()}}
    result['phases']=phases
    baseline=phases['v0']['statistics']
    for name,phase in phases.items():
        phase['change_pct_vs_v0']={key:100*(phase['statistics'][key]/baseline[key]-1) for key in ('median_us','mean_us','p95_us')}
        assert math.isclose(phase['change_pct_vs_v0']['median_us'],native['results'][name]['change_pct'],rel_tol=0,abs_tol=1e-10)
    result['fastest']=min(phases,key=lambda name:phases[name]['statistics']['median_us'])
    assert result['fastest']==native['fastest']
    result['status']='PASS';return emit(result)


if __name__=='__main__':
    try:sys.exit(main())
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','category':type(error).__name__,
                          'launch_state':'INSPECT_SAVED_RECEIPTS'}),file=sys.stderr)
        sys.exit(1)

"""Run I5 on/off on the prepared idle EP16 pair with native occupancy checks."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse,json,math,sys,uuid
from i5_common import REVISION,SDK_HASH,DESTINATION,MATRIX,PREPARED,prelude,remote_program

WAIT = r'''import json,socket,subprocess,sys
config={'version':1,'defaults':{'devices':list(range(8)),'probe_timeout_seconds':12},
        'environments':[{'name':'ep16-local','ssh':'local'}]}
p=subprocess.run([sys.executable,'-c',checker,'-','--wait-timeout','120','--interval','5'],
    input=json.dumps(config),capture_output=True,text=True,timeout=145)
report={'host':host,'status':'BLOCKED','npu_launched':False}
try:
    data=json.loads(p.stdout)
    report.update(occupancy=data['status'],safe_to_use=data['safe_to_use'])
    assert p.returncode==0 and data['safe_to_use'],'DEVICES_NOT_CONFIRMED_IDLE'
    with socket.socket() as sock:sock.bind(('0.0.0.0',port))
    report.update(status='PASS',port=port,port_free=True)
except Exception as error:
    report['error_category']=type(error).__name__
    if isinstance(error,AssertionError):report['reason']=str(error)
print('EP16_IDLE '+json.dumps(report,separators=(',',':')))
'''

COLLECT = r'''def collect_node(root,run_root,node,expected,mode,send,port):
    import run_combine_profile as profile
    import combine_occupancy as occupancy
    config=profile.MODES[mode];iterations=config['iterations'];warmup=config['warmup']
    kernel=profile.kernel_name(mode,expected['settings'])
    folder=profile.directory(mode)
    assert run_root.is_dir() and run_root.is_relative_to(profile.ROOT),'RUN_ROOT_BINDING'
    assert json.loads((folder/'build.json').read_text())==expected,'BUILD_MANIFEST_CHANGED'
    assert expected=={'implementation':'pooled-combine-v8','mode':mode,
        'settings':({'send_workers':send,'slice_channels':0,'i5':1} if i5 else {'send_workers':send,'slice_channels':0}),'hashes':profile.hashes(folder)},'BUILD_HASH_MISMATCH'
    observed=json.loads((run_root/mode/'occupancy.json').read_text())
    monitor=occupancy.watch_summary(observed['samples'])
    assert observed['summary']==monitor,'MONITOR_RECOMPUTE'
    preflight=observed['preflight'];assert preflight,'MISSING_IDLE_GATE'
    assert [r['device'] for r in preflight[-1]['devices']]==list(range(8)),'IDLE_GATE_DEVICES'
    assert all(r['state']=='idle' for r in preflight[-1]['devices']),'IDLE_GATE_FAILED'
    paths=list((run_root/mode).glob('node*/result.json'));assert len(paths)==1,'LOCAL_RESULT_COUNT'
    logdir=paths[0].parent;native=json.loads(paths[0].read_text())
    ranks=list(range(node*8,node*8+8))
    assert native['status']=='PASS' and native['scope']=='local_node' and native['node_rank']==node,'LOCAL_CORRECTNESS'
    assert native['world_size']==16 and native['iterations']==iterations and native['ranks']==ranks,'LOCAL_RANK_COVERAGE'
    assert not native.get('cleanup_errors'),'NATIVE_CLEANUP_ERRORS'
    plan=json.loads((logdir/'launch.json').read_text())
    for key,value in {'nnodes':2,'node_rank':node,'world_size':16,'master_addr':master,'master_port':port,
        'domain':0,'iterations':iterations,'warmup':warmup,'clock_align':1,'clock_align_mode':'each'}.items():
        assert plan[key]==value,'PLAN_'+key
    assert [p['rank'] for p in plan['processes']]==ranks,'PLAN_RANKS'
    clocks=[];trace_bytes=[]
    for item in plan['processes']:
        rank=item['rank'];argv=item['argv']
        assert argv[0]=='msprof' and '--task-time=on' in argv and '--aicpu=off' in argv,'PROFILER_CONTRACT'
        assert ('--ai-core=off' if mode=='plain' else '--ai-core=on') in argv,'PROFILER_CORE_MODE'
        assert str(folder/'combine_distributed_host') in argv and argv[argv.index('--binary')+1]==str(folder/'combine.o'),'PLAN_BINARY'
        for key,value in {'tokens':'256','topk':'6','hidden':'5120','aivs':'16','shared':'0','nnodes':'2',
            'node-rank':str(node),'local-rank':str(rank%8),'iterations':str(iterations),'warmup':str(warmup),
            'clock-align':'1','clock-align-mode':'each','master-port':str(port)}.items():
            assert argv[argv.index('--'+key)+1]==value,'ARG_'+key
        assert '--rms' not in argv and '--fp32' not in argv,'CASE_DTYPE'
        path=logdir/('rank_'+str(rank)+'.log');text=path.read_text(encoding='utf-8')
        marker='POOLED_COMBINE_PASS rank='+str(rank)+' world=16 iterations='+str(iterations)
        assert sum(line.strip()==marker for line in text.splitlines())==1,'FINAL_PASS_MARKER'
        assert not re.search(r'^POOLED_COMBINE_FAIL|^COMBINE_(?:D7|TRACE).*INVALID',text,re.M),'NATIVE_INVALID_RECORD'
        builds=re.findall(r'^COMBINE_BUILD rank=(\d+) wqe=(\d+) send=(\d+) reduce=(\d+) slice=(\d+) trace_bytes=(\d+)\r?$',text,re.M)
        assert len(builds)==1 and builds[0][:5]==(str(rank),'32',str(send),str(16-send),'5120'),'NATIVE_BUILD_SETTINGS'
        trace_bytes.append(int(builds[0][5]))
        assert (int(builds[0][5])==0) == (mode=='plain'),'NATIVE_TRACE_MODE'
        epochs=re.findall(r'^ROUND_PASS rank='+str(rank)+r' world=16 epoch=(\d+) blocks=\d+\r?$',text,re.M)
        assert list(map(int,epochs))==list(range(1,iterations+1)),'ROUND_COVERAGE'
        clocks.append(read_clock_rank(path,rank,warmup,iterations,mode!='plain'))
        if mode=='plain':assert not re.search(r'^COMBINE_(?:D7|TRACE)',text,re.M),'PLAIN_HAS_TRACE'
        else:
            assert len(re.findall(r'^COMBINE_D7 ',text,re.M))==iterations*16,'D7_RECORD_COUNT'
    assert len(set(trace_bytes))==1,'TRACE_LAYOUT_DISAGREEMENT'
    output={'correctness_status':'PASS','passed_ranks':ranks,'round_passes':8*iterations,
        'log_dir':str(logdir),'run_root':str(run_root),'clock_checks':clocks,'monitor':monitor,'trace_bytes':trace_bytes[0]}
    if not monitor['performance_valid']:return {**output,'status':'CONTAMINATED'}
    path=run_root/('node'+str(node)+'.json');report=json.loads(path.read_text())
    for key,value in {**expected,'node':node,'master':master,'port':port,'kernel':kernel,
        'iterations':iterations,'warmup':warmup,'monitor':monitor}.items():assert report[key]==value,'REPORT_'+key
    assert set(report['samples_us'])==set(map(str,ranks)),'SAMPLE_RANK_COVERAGE'
    for rank in ranks:
        values=profile.durations(run_root/mode/('prof_'+str(rank)),kernel,iterations,0)
        assert values[warmup:]==report['samples_us'][str(rank)],'SAVED_SAMPLE_MISMATCH'
        assert values[0]==report['first_us'][str(rank)],'FIRST_LAUNCH_RECOMPUTE'
        if i5:
            assert profile.setup_host_us(run_root/mode,rank)==report['setup_host_us'][str(rank)],'SETUP_HOST_RECOMPUTE'
            setup=profile.durations(run_root/mode/('prof_'+str(rank)),'pooled_combine_prepare_peers',1,0)[0]
            assert setup==report['setup_device_us'][str(rank)],'SETUP_DEVICE_RECOMPUTE'
        else:
            assert 'setup_host_us' not in report and 'setup_device_us' not in report,'UNEXPECTED_OFF_SETUP_METRICS'
    if mode.startswith('d7'):
        timeline=profile.combine_timeline.collect(run_root/mode,ranks,warmup,iterations)
        assert timeline==report['timeline'] and len(timeline)==8*(iterations-warmup),'TIMELINE_RECOMPUTE'
    return {**output,'status':'PASS','native_report':report,'report_path':str(path)}
'''

RUN = r'''from pathlib import Path
import hashlib,json,os,re,shlex,shutil,signal,subprocess,sys,traceback
os.environ['COMBINE_I5']=str(i5)
os.environ['COMBINE_SEND_WORKERS']='8'
os.environ['COMBINE_SLICE_CHANNELS']='0'
root=Path(destination)
logs=Path('/home/cyj')/run_name/('attempt'+str(attempt)+'-node'+str(node))
logs.mkdir(parents=True,exist_ok=False)
report={'host':host,'node_rank':node,'revision':revision,'mode':mode,'i5':i5,'send':send,'reduce':16-send,
    'attempt':attempt,'log_root':str(logs),'status':'FAIL','npu_launched':False}
process=None
try:
    deployment=json.loads((root/'.combine-deployment.json').read_text())
    assert deployment['commit']==revision,'SOURCE_COMMIT_CHANGED'
    for relative,digest in deployment['files'].items():
        assert hashlib.sha256((root/relative).read_bytes()).hexdigest()==digest,'SOURCE_CONTENT_CHANGED'
    sys.path.insert(0,str(root/'tests/megamoe_pooled'))
    import run_combine_profile as profile
    folder=profile.directory(mode)
    assert json.loads((folder/'build.json').read_text())==expected,'PREPARED_MANIFEST_CHANGED'
    assert profile.hashes(folder)==expected['hashes'],'PREPARED_BINARIES_CHANGED'
    assert shutil.disk_usage(logs).free>512*1024**2,'INSUFFICIENT_FREE_DISK'
    cann=Path('/usr/local/Ascend/cann-9.2.0');sdk=Path('/home/cyj/combine32-compare/install')
    assert hashlib.sha256((sdk/'lib64/libtile-comm.so').read_bytes()).hexdigest()==sdk_hash,'SDK_CHANGED'
    setup=next(p for p in (cann/'set_env.sh',cann.parent/'set_env.sh') if p.is_file())
    command=['set -e','source '+shlex.quote(str(setup)),'export TILEXR_PREFIX='+shlex.quote(str(sdk)),
        'export LD_LIBRARY_PATH='+shlex.quote(str(sdk/'lib64'))+':"${LD_LIBRARY_PATH:-}"',
        'export PATH='+shlex.quote(str(cann/'tools/profiler/bin'))+':"$PATH"',
        'export TILEXR_UDMA_ROOTINFO_PATH=/etc/hccl_rootinfo.json','export PYTHONDONTWRITEBYTECODE=1',
        'export COMBINE_I5='+str(i5)+' COMBINE_SEND_WORKERS=8 COMBINE_SLICE_CHANNELS=0',
        'cd '+shlex.quote(str(root)),
        'exec '+shlex.join([sys.executable,'tests/megamoe_pooled/run_combine_profile.py','run',str(node),master,'--mode',mode,'--port',str(base_port)])]
    with (logs/'native-cli.log').open('wb') as capture:
        process=subprocess.Popen(['bash','-lc','\n'.join(command)],stdin=subprocess.DEVNULL,stdout=capture,stderr=subprocess.STDOUT,start_new_session=True)
        report['launcher_pid']=process.pid
        (logs/'receipt.json').write_text(json.dumps(report,indent=2))
        try:code=process.wait(timeout=805)
        except subprocess.TimeoutExpired:
            process.send_signal(signal.SIGTERM)
            try:code=process.wait(timeout=25)
            except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGKILL);code=process.wait(timeout=5);report['cleanup_indeterminate']=True
            report['outer_timeout']=True
    report['exit_code']=code
    text=(logs/'native-cli.log').read_text(encoding='utf-8',errors='replace')
    roots=re.findall(r'^Logs (.+)\r?$',text,re.M);assert len(roots)==1,'NATIVE_LOG_ROOT'
    run_root=Path(roots[0].strip()).resolve();assert run_root.is_relative_to(profile.ROOT),'LOG_ROOT_ESCAPE'
    report['run_root']=str(run_root)
    report['npu_launched']=bool(list((run_root/mode).glob('node*/launch.json')))
    report.update(collect_node(root,run_root,node,expected,mode,send,port))
    assert code==(0 if report['status']=='PASS' else 1),'CLI_EXIT_CONTRACT'
except Exception as error:
    (logs/'failure.log').write_text(traceback.format_exc())
    report.update(status='FAIL',error_category=type(error).__name__)
    if isinstance(error,AssertionError):report['reason']=str(error)[:100]
    elif isinstance(error,(ValueError,KeyError)):report['analysis_stage']='NATIVE_REPORT_OR_CLOCK_VALIDATION'
remaining=[]
native=str(root/'.build/pooled_combine_profile'/(mode+('_i5' if i5 else ''))/'combine_distributed_host').encode()
for path in Path('/proc').glob('[0-9]*/cmdline'):
    try:
        parts=path.read_bytes().split(b'\0')
        if native in parts and str(port).encode() in parts:remaining.append(int(path.parent.name))
    except OSError:pass
report['own_ranks_remaining']=remaining
if remaining or report.get('cleanup_indeterminate') or report.get('outer_timeout'):report['status']='FAIL'
(logs/'node-summary.json').write_text(json.dumps(report,indent=2))
print('EP16_NODE '+json.dumps(report,separators=(',',':')))
'''

MERGE = r'''from pathlib import Path
import json,math,os,statistics,sys
root=Path(destination);assert json.loads((root/'.combine-deployment.json').read_text())['commit']==revision
sys.path.insert(0,str(root/'tests/megamoe_pooled'))
os.environ['COMBINE_I5']=str(i5)
import run_combine_profile as profile
folder=Path('/home/cyj')/run_name/('summary-attempt'+str(attempt));folder.mkdir(parents=True,exist_ok=False)
paths=[]
for report in reports:
    path=folder/('node'+str(report['node'])+'.json');path.write_text(json.dumps(report,indent=2));paths.append(path)
summary=profile.summarize(paths)
count=summary['samples']
maxima=[max(report['samples_us'][str(rank)][i] for report in reports for rank in map(int,report['samples_us'])) for i in range(count)]
assert summary['epoch_maxima_us']==maxima,'EPOCH_MAXIMA_RECOMPUTE'
assert math.isclose(summary['p50_us'],statistics.median(maxima),rel_tol=0,abs_tol=1e-10),'MEDIAN_RECOMPUTE'
assert math.isclose(summary['mean_us'],statistics.mean(maxima),rel_tol=0,abs_tol=1e-10),'MEAN_RECOMPUTE'
for metric in (('first_us','setup_host_us','setup_device_us') if i5 else ('first_us',)):
    value=max(max(report[metric].values()) for report in reports)
    assert math.isclose(summary[metric],value,rel_tol=0,abs_tol=1e-10),'I5_COST_RECOMPUTE'
(folder/'summary.json').write_text(json.dumps(summary,indent=2))
print('EP16_MERGED '+json.dumps({'host':host,'status':'PASS','summary':summary,'summary_dir':str(folder)},separators=(',',':')))
'''


def compact(node):
    return {key:value for key,value in node.items() if key not in ('native_report','clock_checks')}


def phase_path(i5,mode):
    return Path('i5-18067c4-ep16-i5'+str(i5)+'-'+mode+'.json')


def run_phase(i5,mode,base_port,prepared,resume_prelaunch=False):
    hosts=prepared['hosts'];master=hosts[0]
    index=MATRIX.index((i5,mode,base_port))
    for previous_i5,previous_mode,_ in MATRIX[:index]:
        prior=json.loads(phase_path(previous_i5,previous_mode).read_text(encoding='utf-8'))
        assert prior['status']=='PASS' and prior['revision']==REVISION and prior['hosts']==hosts,'PREVIOUS_PHASE_NOT_ACCEPTED'
    saved=phase_path(i5,mode)
    recovered=None
    if resume_prelaunch:
        assert (i5,mode)==(0,'plain'),'RECOVERY_SCOPE'
        previous=json.loads(saved.read_text(encoding='utf-8'))
        assert previous['revision']==REVISION and previous['hosts']==hosts,'RECOVERY_BINDING'
        assert previous['status']=='BLOCKED' and previous['launch_state']=='PRELAUNCH' and previous['npu_launched'] is False,'RECOVERY_EFFECTS_UNKNOWN'
        assert previous['reason']=='JOINT_IDLE_OR_PORT_GATE_FAILED' and not previous.get('nodes') and not previous.get('attempts'),'RECOVERY_NOT_PRELAUNCH_ONLY'
        recovered=saved.with_name(saved.stem+'-prelaunch-'+uuid.uuid4().hex[:10]+'.json')
        assert not recovered.exists(),'RECOVERY_ARCHIVE_EXISTS'
        saved.rename(recovered)
    assert not saved.exists(),'PHASE_ALREADY_RECORDED_INSPECT_BEFORE_RETRY'
    port=base_port+(3 if mode=='d7' else 0)
    result={'status':'BLOCKED','revision':REVISION,'hosts':hosts,'destination':DESTINATION,'send':8,'reduce':8,'mode':mode,'i5':i5,
        'world':16,'tokens_per_rank':256,'hidden':5120,'topk':6,'dtype':'BF16','aivs':16,'wqe_batch':32,
        'clock_align_mode':'each','metric':'msprof exact named Combine Task Duration; each epoch maximum over 16 ranks',
        'run_name':'i5-18067c4-e8dd1c22-'+str(i5)+'-'+mode+'-'+uuid.uuid4().hex[:10],
        'launch_state':'PRELAUNCH','npu_launched':False,'base_port':base_port,'attempts':[]}
    if recovered is not None:result['prior_prelaunch_report']=str(recovered)
    saved.write_text(json.dumps(result,indent=2),encoding='utf-8')
    try:
        for attempt in (1,2):
            checker=Path(__file__).with_name('combine_npu_status.py').read_text(encoding='utf-8')
            with ThreadPoolExecutor(max_workers=2) as pool:
                idle=list(pool.map(lambda h:remote_program(h,prelude(host=h,port=port,checker=checker)+WAIT,'EP16_IDLE ',175),hosts))
            result['availability']=idle
            assert all(row.get('status')=='PASS' for row in idle),'JOINT_IDLE_OR_PORT_GATE_FAILED'
            result.update(launch_state='PENDING_REMOTE_RESULTS',npu_launched=None)
            saved.write_text(json.dumps(result,indent=2),encoding='utf-8')
            clocks=Path(__file__).with_name('ep16_clock.py').read_text(encoding='utf-8')
            def run(item):
                node,host=item
                matches=[b for b in prepared['nodes'][node]['builds'] if b['i5']==i5 and b['mode']==mode]
                assert len(matches)==1 and matches[0]['status']=='PASS','MISSING_PREPARED_BUILD'
                program=prelude(host=host,node=node,revision=REVISION,sdk_hash=SDK_HASH,destination=DESTINATION,
                    master=master,i5=i5,mode=mode,send=8,port=port,base_port=base_port,expected=matches[0]['manifest'],
                    run_name=result['run_name'],attempt=attempt)+clocks+'\n'+COLLECT+'\n'+RUN
                return remote_program(host,program,'EP16_NODE ',890)
            with ThreadPoolExecutor(max_workers=2) as pool:
                nodes=list(pool.map(run,enumerate(hosts)))
            launches=[n.get('npu_launched') for n in nodes]
            launched=True if True in launches else (None if None in launches else False)
            result.update(nodes=nodes,launch_state='REMOTE_RESULTS_RECEIVED',npu_launched=launched)
            accepted=all(n.get('status')=='PASS' and n.get('monitor',{}).get('performance_valid') is True for n in nodes)
            result['attempts'].append({'attempt':attempt,'accepted':accepted,'nodes':nodes})
            saved.write_text(json.dumps(result,indent=2),encoding='utf-8')
            if accepted:
                result['accepted_attempt']=attempt
                break
            assert all(n.get('status') in ('PASS','CONTAMINATED') and n.get('correctness_status')=='PASS' and
                not n.get('own_ranks_remaining') and n.get('exit_code') in (0,1) for n in nodes),'NATIVE_RUN_OR_VALIDATION_FAILED'
            assert attempt<2,'REPEATED_OCCUPANCY_CONTAMINATION'
        merged=remote_program(master,prelude(host=master,revision=REVISION,destination=DESTINATION,i5=i5,
            run_name=result['run_name'],attempt=result['accepted_attempt'],reports=[n['native_report'] for n in nodes])+MERGE,'EP16_MERGED ',140)
        assert merged.get('status')=='PASS','NATIVE_SUMMARY_FAILED'
        summary=merged['summary']
        references={}
        for node in nodes:
            for rank in node['clock_checks']:
                for calibration in rank['calibrations']:
                    references.setdefault(calibration['epoch'],set()).add(calibration['reference_tick'])
        assert len(references)==summary['samples'] and all(len(v)==1 for v in references.values()),'CLOCK_REFERENCES_DISAGREE'
        result.update(status='PASS',summary=summary,summary_dir=merged['summary_dir'],performance_valid=True,
            checked_rank_rounds=16*(30 if mode=='plain' else 13),retained_rank_samples=16*summary['samples'],
            clock_calibrations=sum(len(r['calibrations']) for n in nodes for r in n['clock_checks']),
            max_clock_error_us=max(c['error_tick']/1000 for n in nodes for r in n['clock_checks'] for c in r['calibrations']),
            max_release_skew_us=max(c['release_skew_tick']/1000 for n in nodes for r in n['clock_checks'] for c in r['calibrations']))
    except Exception as error:
        result['error_category']=type(error).__name__
        if isinstance(error,AssertionError):result['reason']=str(error)[:120]
    saved.write_text(json.dumps(result,indent=2),encoding='utf-8')
    output={k:v for k,v in result.items() if k not in ('nodes','attempts')}
    output['nodes']=[compact(n) for n in result.get('nodes',[])]
    output['attempts']=[{'attempt':a['attempt'],'accepted':a['accepted'],'nodes':[compact(n) for n in a['nodes']]} for a in result['attempts']]
    return output


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args['revision']==REVISION,'REQUEST_BINDING'
    prepared=json.loads(PREPARED.read_text(encoding='utf-8'))
    assert prepared['status']=='PASS' and prepared['revision']==REVISION and len(prepared['hosts'])==2,'PREPARATION_NOT_ACCEPTED'
    assert [node['host'] for node in prepared['nodes']]==prepared['hosts'],'PREPARED_HOST_BINDING'
    phases=[]
    for config in args['phases']:
        matching=[row for row in MATRIX if row[:2]==(config['i5'],config['mode'])]
        assert len(matching)==1,'UNREQUESTED_CONFIGURATION'
        phases.append(matching[0])
    indexes=[MATRIX.index(p) for p in phases]
    assert indexes and indexes==list(range(indexes[0],indexes[0]+len(indexes))),'PHASE_ORDER'
    result={'status':'PASS','revision':REVISION,'phases':[],'next':'Generalize expert count, EP and BS after EP16; then test EP32 E192 BS1024'}
    for config,(i5,mode,base_port) in zip(args['phases'],phases):
        phase=run_phase(i5,mode,base_port,prepared,resume_prelaunch=config.get('resume_prelaunch',False))
        result['phases'].append(phase)
        if phase['status']!='PASS':result['status']='BLOCKED';break
    text=json.dumps(result,separators=(',',':'))
    if len(text.encode('utf-8'))>60000:
        for phase in result['phases']:phase.pop('attempts',None)
        text=json.dumps(result,separators=(',',':'))
    assert len(text.encode('utf-8'))<64000,'RESULT_SUMMARY_TOO_LARGE'
    print(text)
    return 0 if result['status']=='PASS' else 1


if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception as error:
        report={'status':'BLOCKED','revision':REVISION,'category':type(error).__name__,'stage':'INSPECT_SAVED_PHASE_STATE'}
        if isinstance(error,AssertionError):report['reason']=str(error)[:120]
        print(json.dumps(report,separators=(',',':')))
        sys.exit(1)

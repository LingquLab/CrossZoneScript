"""Run independent BS sessions, retaining every validated variant as soon as it finishes."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import time

from plan import MAIN, REV, SIZES, choose_combination, matrix

PREPARE_CPU=r'''
import hashlib,json,pathlib
root=pathlib.Path('/dev/shm/combine-slice-e5b6781b-node'+str(NODE))
for p in pathlib.Path('/proc').glob('[0-9]*/environ'):
 try:env=p.read_bytes().split(b'\0')
 except OSError:continue
 assert ('MEGAMOE_TEST_ROOT='+str(root)).encode() not in env,'OWN_WORKER_STILL_ACTIVE'
assert hashlib.sha256((root/'worker_slice.py').read_bytes()).hexdigest()=='b02fe57474f50072a3764196c5ddac60c89448bbaae8c31b16d5aa73ae1df307'
for package in PACKAGES:
 folder=root/(package['label']+'-'+package['revision'][:7])
 assert (folder/'revision.txt').read_text().strip()==package['revision']
 libs=list((folder/'src/deep_gemm').glob('_C*.so'));assert len(libs)==1 and hashlib.sha256(libs[0].read_bytes()).hexdigest()==package['binary_sha256']
 for name,want in package['source_hashes'].items():
  p=folder/'src'/name
  assert (not p.exists()) if want is None else hashlib.sha256(p.read_bytes()).hexdigest()==want
target=root/'worker_split.py';compile(WORKER,'worker_split.py','exec')
if target.exists():assert hashlib.sha256(target.read_bytes()).hexdigest()==hashlib.sha256(WORKER.encode()).hexdigest(),'SPLIT_WORKER_VERSION_CHANGED'
else:target.write_text(WORKER)
print(json.dumps(dict(node=NODE,ready=True,worker_sha256=hashlib.sha256(WORKER.encode()).hexdigest())))
'''
PREPARE_REMOTE=r'''
import concurrent.futures,json,subprocess
def one(node):
 code='NODE='+str(node)+'\nPACKAGES='+repr(PACKAGES)+'\nWORKER='+repr(WORKER)+'\n'+CPU
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+node),'docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -B -'],input=code,text=True,capture_output=True,timeout=40)
 assert p.returncode==0,'SPLIT_WORKER_PREPARE_FAILED_NODE_'+str(node)
 return json.loads(p.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,range(8)))
print(json.dumps(dict(ready=len(nodes)==8,nodes=nodes,npu_started=False)))
'''
COLLECT=r'''
import json,pathlib,re
base=pathlib.Path('/dev/shm')/(RUN+'-node'+str(NODE))/LABEL
records=[json.loads(p.read_text()) for p in base.glob('rank*.json')]
log=base/'worker.log';text=log.read_text(errors='replace') if log.exists() else ''
errors=[s[:450] for s in text.splitlines() if any(word in s for word in ['RuntimeError:','AssertionError:','ProcessExitedException:','count timeout'])]
print(json.dumps(dict(node=NODE,records=records,stages=sorted(set(r.get('stage','unknown') for r in records)),first_errors=errors[:2])))
'''


def jobs(kind):
    result=[]
    for bs in SIZES if kind=='candidate' else [32,64,128,1024]:
        variants=[dict(group=group,env=env) for group,env,values in matrix('candidate' if kind=='candidate' else 'main_after') if bs in values]
        result.append(dict(id=kind+'_bs'+str(bs),kind=kind,revision=REV if kind=='candidate' else MAIN,bs=bs,variants=variants))
    return result


def missing_jobs(kind, completed_keys):
    done=set(completed_keys)
    return [dict(job,id=v['group']+'_bs'+str(job['bs'])+'_isolated',variants=[v])
            for job in jobs(kind) for v in job['variants'] if v['group']+'/bs'+str(job['bs']) not in done]


def combination_jobs(selection, completed_keys):
    done=set(completed_keys)
    return [dict(id='G5_bs'+str(bs),kind='candidate',revision=REV,bs=bs,variants=[dict(group='G5',env=selection['env'])])
            for bs in SIZES if selection['run'] and 'G5/bs'+str(bs) not in done]


def source(here):
    original=(here/'runtime.py').read_text();marker="else:\n    report['started_npu'] = True"
    assert original.count(marker)==1
    return original.split(marker,1)[0]+(here/'split_runtime_tail.txt').read_text()


def compact(report):
    fields=['group','bs','p50_us','p95_us','batch_mean_max_rank_us','correctness','bitwise_reference','max_diff','urma_rows_correct','interference_detected','clock_align_lead_us']
    return dict(state=report['state'],execution_mode='one_bs_one_moe_root',stable_idle_seconds=5,
                monitor_policy='record_only_after_launch',results=[{k:r[k] for k in fields if k in r} for r in report['results']],
                completed_keys=report['completed_keys'],failed_jobs=report['failed_jobs'],selection=report.get('selection'),
                gates=report.get('gates'),last_attempts=report['attempts'][-6:],timer1='deferred',
                pending_jobs=[job['id'] for job in report.get('pending_jobs',[])],
                candidate_source_modified=False,all_finished_owned_remaining_zero=report['all_finished_owned_remaining_zero'])


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True);args=json.loads(Path(parser.parse_args().args_file).read_text())
    root=Path.cwd();here=Path(__file__).resolve().parent
    resuming=args.get('resume_split',False);assert isinstance(resuming,bool)
    if resuming:
        old=root/'runs/combine-slice-split-run/1/execution'
        assert json.loads((old/'script-source.json').read_text())['commit']=='aa6d98dd1053a631aa4d91505ab9215dfa7ecdcc'
        stopped=json.loads((old/'execution.json').read_text());assert stopped['status']=='EXITED' and stopped['exit_code']==1
        resumed=json.loads((root/'combine-slice-split-full.json').read_text())
        assert resumed['state'] in ['PARTIAL_COMPLETE','AUTO_BUDGET_ENDED'] and resumed['all_finished_owned_remaining_zero']
        assert len(resumed['completed_keys'])==len(set(resumed['completed_keys']))
        assert set(resumed['completed_keys'])=={r['group']+'/bs'+str(r['bs']) for r in resumed['results'] if r['group']!='G0'}
        assert all(r['correctness'] and r['bitwise_reference'] and r['max_diff']==0 and r['urma_rows_correct'] for r in resumed['results'])
        assert not (root/'combine-slice-split-resume1-audit').exists(),'SPLIT_RESUME_ALREADY_ATTEMPTED'
    else:
        assert not (root/'combine-slice-split-full.json').exists(),'SPLIT_ALREADY_STARTED_INSPECT_STATE'
    execution=root/'runs/combine-slice-run/9/execution'
    assert json.loads((execution/'script-source.json').read_text())['commit']=='3f001ea6332e5ed60e75a6d7854c0fe5b3557f54'
    driver=json.loads((execution/'execution.json').read_text());assert driver['status']=='EXITED' and driver['exit_code']==1
    previous=json.loads((root/'combine-slice-full.json').read_text())
    assert previous['completed_sessions']==['main_before'] and [(r['group'],r['bs']) for r in previous['results']]==[('G0',bs) for bs in SIZES]
    assert all(r['correctness'] and r['bitwise_reference'] and r['max_diff']==0 and r['urma_rows_correct'] for r in previous['results'])
    assert all(n['owned_remaining']==0 for n in previous['last_attempt']['workers'][-1]['nodes'])
    sys.path.insert(0,str(here));spec=importlib.util.spec_from_file_location('slice_split_helpers',here/'run.py');base=importlib.util.module_from_spec(spec);spec.loader.exec_module(base)
    prepared=base.invoke(args,'PACKAGES='+repr(json.loads((here/'packages.json').read_text()))+'\nWORKER='+repr((here/'split_worker.py').read_text())+'\nCPU='+repr(PREPARE_CPU)+'\n'+PREPARE_REMOTE,80)
    digest=hashlib.sha256((here/'split_worker.py').read_bytes()).hexdigest()
    assert prepared['ready'] and len(prepared['nodes'])==8 and all(n['worker_sha256']==digest for n in prepared['nodes'])
    (root/'combine-slice-split-prepared.json').write_text(json.dumps(prepared))
    engine=base.load('slice_split_engine',here.parent/'hybrid_bench/run.py');policy=base.load('slice_split_policy',here/'monitor_policy.py')
    supervisor=engine.SUPERVISOR.replace("str(root/'worker.py')","str(root/'worker_split.py')").replace("str(root/'jit'/CFG['label'])","str(root/'jit'/CFG['kind'])")
    supervisor=supervisor.replace("env.update(CFG.get('experiment_env',{}))","env.update(CFG.get('experiment_env',{}))\nenv.update(TMPDIR=str(root/'tmp'),TMP=str(root/'tmp'),TEMP=str(root/'tmp'))")
    supervisor=supervisor.replace('if owned():cleanup()','for _ in range(3):\n  if not owned():break\n  cleanup()')
    host=policy.record_only_host(engine.HOST);compile(supervisor,'split-supervisor','exec')
    runtime=source(here);compile(runtime,'split-controller','exec')
    report=resumed if resuming else dict(state='STARTING',results=previous['results'][:],completed_keys=[],failed_jobs=[],attempts=[],all_finished_owned_remaining_zero=True)
    audit=root/('combine-slice-split-resume1-audit' if resuming else 'combine-slice-split-audit');audit.mkdir(exist_ok=True)
    if resuming:
        (audit/'previous-report.json').write_text(json.dumps(resumed))
        report['historical_failed_jobs']=report.get('historical_failed_jobs',[])+report['failed_jobs']
        report['failed_jobs']=[]
    deadline=time.monotonic()+3600

    def save(state):
        report['state']=state;(root/'combine-slice-split-full.json').write_text(json.dumps(report))
        summary=json.dumps(compact(report),separators=(',',':'));assert len(summary.encode())<16000
        (root/'combine-slice-split-summary.json').write_text(summary);return summary

    queue=missing_jobs('candidate',report['completed_keys']) if resuming else jobs('candidate')
    post=missing_jobs('main',report['completed_keys']) if resuming else jobs('main')
    attempt=0;selection_done=False
    if not queue:
        report['selection']=choose_combination(report['results'])
        queue=combination_jobs(report['selection'],report['completed_keys'])+post;post=[];selection_done=True
    report['pending_jobs']=queue[:];save('WAITING_IDLE')
    while queue:
        remaining=int(deadline-time.monotonic())
        if remaining<520:print(save('AUTO_BUDGET_ENDED'));raise SystemExit(1)
        job=queue.pop(0);attempt+=1;run='combine-slice-e5b6781b-20261215-split'+('-r1' if resuming else '')+'-a'+str(attempt)
        report['pending_jobs']=[job]+queue;save('WAITING_IDLE')
        (audit/'active.json').write_text(json.dumps(dict(run_id=run,job=job,attempt=attempt)))
        code='RUN_ID='+repr(run)+'\nATTEMPT='+str(attempt)+'\nPORT_BASE='+str(60900 if resuming else 60700)+'\nWAIT_BUDGET='+str(remaining-500)+'\nPLAN_SOURCE='+repr((here/'plan.py').read_text())+'\nNPU_SOURCE='+repr(engine.NPU_SOURCE)+'\nSUPERVISOR='+repr(supervisor)+'\nHOST='+repr(host)+'\nCOLLECT='+repr(COLLECT)+'\nJOB='+repr(job)+'\n'+runtime
        current=base.invoke(args,code,min(remaining+60,4200),run)
        (audit/(run+'.json')).write_text(json.dumps(current));report['last_attempt']=current
        report['attempts'].append(dict(job=job['id'],run_id=run,state=current['state'],bs=job['bs'],npu_window_seconds=current.get('npu_window_seconds'),result_count=len(current['results'])))
        if current['state']=='CLEANUP_UNCONFIRMED':
            report['all_finished_owned_remaining_zero']=False;print(save('CLEANUP_UNCONFIRMED'));raise SystemExit(1)
        if current['state'] in ['FRESH_GATE_NOT_IDLE','WAITING_IDLE_WINDOW_ENDED']:
            queue.insert(0,job);report['pending_jobs']=queue[:];save('WAITING_IDLE');continue
        for row in current['results']:
            key=row['group']+'/bs'+str(row['bs']);assert key not in report['completed_keys']
            report['results'].append(row);report['completed_keys'].append(key)
        if current['state']!='JOB_COMPLETE':
            report['failed_jobs'].append(dict(job=job['id'],state=current['state']))
        save('CONTINUING')
        if not queue and not selection_done:
            required={(g,bs) for g,_,values in matrix('candidate') for bs in values}
            present={(r['group'],r['bs']) for r in report['results']}
            if required<=present:
                report['selection']=choose_combination(report['results'])
                if report['selection']['run']:
                    queue.extend(combination_jobs(report['selection'],report['completed_keys']))
            else:report['selection']=dict(run=False,reason='missing_candidate_cases')
            queue.extend(post);selection_done=True
        report['pending_jobs']=queue[:];save('CONTINUING')
    required={(g,bs) for session in ['candidate','main_after'] for g,_,values in matrix(session) for bs in values}
    present={(r['group'],r['bs']) for r in report['results']}
    if required<=present:
        report['gates']=base.gates(report['results']);print(save('BATCH_COMPLETE' if not report['failed_jobs'] else 'PERFORMANCE_COMPLETE_WITH_WORKER_FAILURES'))
        if report['failed_jobs']:raise SystemExit(1)
    else:print(save('PARTIAL_COMPLETE'));raise SystemExit(1)


if __name__=='__main__':main()

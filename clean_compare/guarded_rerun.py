"""Repeat the fixed 12-case comparison within the user's allocated slot, with bounded guardians."""
import argparse,contextlib,hashlib,io,json,sys
from pathlib import Path

FAMILY='small-bs-guarded-e5b6781b-20261218'


def build(here):
    source=(here/'run.py').read_text()
    assert hashlib.sha256(source.encode()).hexdigest()=='8bd9416a6cd8ceded9b22ad95d2db0d9aa493511d85c28c90ef9301fcb065c18'
    source=source.replace("'small-bs-clean-20261218-full.json'","'small-bs-guarded-20261218-full.json'")
    source=source.replace("'small-bs-clean-20261218-audit'","'small-bs-guarded-20261218-audit'")
    source=source.replace("'small-bs-clean-e5b6781b-20261218-a'",repr(FAMILY+'-a')).replace('PORT_BASE=63000','PORT_BASE=63600')
    old="verified=invoke(args,'WORKER_HASH='+repr(worker_hash)+'\\nHELPER_HASHES='+repr(helpers)+'\\nPACKAGES='+repr(packages)+'\\n'+VERIFY,100)"
    assert source.count(old)==1;source=source.replace(old,'verified=dict(ready=True)  # Verified immediately before guardians were started.')
    source=source.replace("repr((here/'host.py').read_text())","repr(guard_host(here))")
    source=source.replace("(here/'runtime.py').read_text()","guard_runtime(here)")
    compile(source,'guarded-rerun','exec');return source


def guard_runtime(here):
    text=(here/'runtime.py').read_text().replace('/tmp/small-bs-clean-e5b6781b-run','/tmp/small-bs-guarded-e5b6781b-run')
    return text.replace('report.update(started_npu=True,job=JOB', 'report.update(started_npu=False,job=JOB')


def guard_host(here):
    text=(here/'host.py').read_text()
    text=text.replace("code='CFG='+repr(CFG)","guard_start=time.time()\ncode='CFG='+repr(CFG)")
    old='print(json.dumps(r))'
    assert text.count(old)==1
    extra="""guard_log=pathlib.Path('/tmp')/('small-bs-guarded-e5b6781b-20261218-node'+str(CFG['node']))/'events.jsonl'
interventions=[]
if guard_log.exists():
 for line in guard_log.read_text().splitlines():
  event=json.loads(line)
  if guard_start<=event['epoch']<=time.time():interventions.append(event)
r['guardian_interventions_during_batch']=len(interventions)
if interventions:r['interference_events'].append(dict(guardian_interventions=len(interventions),states=['external_preempted']))
"""
    text=text.replace(old,extra+old);compile(text,'guarded-host','exec');return text


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True);args_path=parser.parse_args().args_file;args=json.loads(Path(args_path).read_text())
    assert args.get('exclusive_slot_authorized') is True,'EXCLUSIVE_SLOT_NOT_AUTHORIZED'
    root=Path.cwd();here=Path(__file__).resolve().parent;sys.path.insert(0,str(here));sys.path.insert(0,str(here.parent/'mega_env'))
    import run,guard_control
    previous=root/'runs/small-bs-clean-resume1/1/execution'
    assert json.loads((previous/'script-source.json').read_text())['commit']=='38ac90d815f54fe3b43853c96168a081c312d2f8'
    driver=json.loads((previous/'execution.json').read_text());assert driver['status']=='EXITED' and driver['exit_code']==0
    report=json.loads((root/'small-bs-clean-20261218-full.json').read_text());assert report['state']=='BATCH_COMPLETE' and len(report['completed_keys'])==12 and report['all_finished_owned_remaining_zero']
    archive=root/'small-bs-guarded-20261218-control.json';assert not archive.exists(),'GUARDED_RUN_ALREADY_ATTEMPTED'
    prepared=json.loads((root/'small-bs-clean-20261218-prepare-deploy.json').read_text());assert prepared['ready']
    worker_hash=hashlib.sha256((here/'worker.py').read_bytes()).hexdigest()
    helpers={name:hashlib.sha256((here/name).read_bytes()).hexdigest() for name in ['plan.py','runtime.py','supervisor.py','host.py','lock_holder.py']}
    verified=run.invoke(args,'WORKER_HASH='+repr(worker_hash)+'\nHELPER_HASHES='+repr(helpers)+'\nPACKAGES='+repr(prepared['packages'])+'\n'+run.VERIFY,100);assert verified['ready']
    guardian=(here/'slot_guard.py').read_text();control=dict(phase='GUARD_STARTING',exclusive_slot_authorized=True,guard_family=FAMILY,new_npu_work=False)
    archive.write_text(json.dumps(control));failure=None
    try:
        start=run.invoke(args,guard_control.code('start',FAMILY,guardian),70);control['start']=start;archive.write_text(json.dumps(control))
        assert start['ready'] and len(start['nodes'])==8,'GUARD_START_INCOMPLETE'
        sys.argv=[str(here/'run.py'),'--args-file',args_path]
        with contextlib.redirect_stdout(io.StringIO()):
            namespace=dict(__name__='__main__',__file__=str(here/'run.py'),guard_host=guard_host,guard_runtime=guard_runtime)
            exec(compile(build(here),'guarded-rerun','exec'),namespace)
    except (Exception,SystemExit) as error:failure=type(error).__name__
    finally:
        control['stop']=run.invoke(args,guard_control.code('stop',FAMILY,guardian),100)
        control['phase']='STOPPED' if control['stop']['ready'] else 'CLEANUP_UNCONFIRMED'
        archive.write_text(json.dumps(control))
    p=root/'small-bs-guarded-20261218-full.json';final=json.loads(p.read_text()) if p.exists() else dict(state='NOT_STARTED',results=[],completed_keys=[])
    keep=['group','bs','p50_us','p95_us','batch_mean_max_rank_us','correctness','bitwise_reference','max_diff','urma_rows_correct','interference_detected']
    result=dict(state=final['state'],main=run.MAIN,revision=run.REV,completed_keys=final['completed_keys'],results=[{k:r[k] for k in keep if k in r} for r in final['results']],failed_jobs=final.get('failed_jobs',[]),guardians=control['stop']['nodes'],owned_resources_released=control['stop']['ready'],exclusive_slot_authorized=True,error_type=failure)
    (root/'small-bs-guarded-20261218-summary.json').write_text(json.dumps(result))
    encoded=json.dumps(result,separators=(',',':'));assert len(encoded.encode())<16000;print(encoded)
    if failure or not control['stop']['ready'] or result['state']!='BATCH_COMPLETE':raise SystemExit(1)


if __name__=='__main__':main()

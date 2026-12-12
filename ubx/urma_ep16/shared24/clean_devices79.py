"""Build a fixed Shared24 candidate, release verified NPU/NIC holders before launch, and run one BS512 batch."""
import argparse
import ast
import json
from pathlib import Path
import subprocess
import sys

REVISION='0693b9d0d2f93fa62edaf4cc15bb24bad0cc3c3f'
TASK='ep16-server79-shared24-clean-npu-nic-bs512'
LABEL='bs512-full-nda32p5-urma-shared24-clean-npu-nic-1'


def replace_once(text,old,new):
    assert text.count(old)==1,'source changed: '+old
    return text.replace(old,new)


def prepare(here):
    entry=(here/'run79.py').read_text()
    remote=(here/'remote.py').read_text()
    release=(here/'release_devices79.py').read_text()
    for old,new in (("REVISION='a0d48abe47dfba53aef0ada4269cbfc5d060629e'",'REVISION='+repr(REVISION)),
                    ("TASK='ep16-urma3sge-bs512-server79-shared24'",'TASK='+repr(TASK))):
        entry=replace_once(entry,old,new)
    old='bs512-urma-nda32p5-shared24-1';assert entry.count(old)==3
    entry=entry.replace(old,'bs512-urma-nda32p5-shared24-clean-npu-nic-1')
    entry=replace_once(entry,'bs512-full-nda32p5-urma-shared24-1',LABEL)
    entry=replace_once(entry,"'queues_per_rank','analysis_complete','first_doorbell_analysis')",
                       "'queues_per_rank','analysis_complete','first_doorbell_analysis','resource_prechecks','trace_milestones')")
    remote=replace_once(remote,"PROFILE_REVISION='a0d48abe47dfba53aef0ada4269cbfc5d060629e'",'PROFILE_REVISION='+repr(REVISION))
    remote=replace_once(remote,"if diagnostic:label='bs512-full-nda32p5-urma-shared24-1'",'if diagnostic:label='+repr(LABEL))
    remote=replace_once(remote,"    if post_reboot:\n        assert (bs,percent,attempt)==(512,32.5,1)",
                       "    assert boot_id==config['expected_boot_id'],'unexpected reboot since resource check'\n    if post_reboot:\n        assert (bs,percent,attempt)==(512,32.5,1)")
    # The user's cleanup authority covers both NPU holders and user RDMA owners.
    # Keep a separate immutable journal for each calibration boundary.
    tree=ast.parse(remote);function=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='clear_occupants')
    lines=remote.splitlines(keepends=True)
    replacement='''def clear_occupants(root,label):
    command=[sys.executable,'-I','-','resource-'+root.name+'-'+label]
    run=subprocess.run(command,input=RESOURCE_RELEASE_SOURCE.encode(),capture_output=True,timeout=160)
    (root/(label+'-resource-cleanup.stdout.json')).write_bytes(run.stdout)
    (root/(label+'-resource-cleanup.stderr.log')).write_bytes(run.stderr)
    assert run.returncode==0,'NPU/NIC cleanup failed; inspect saved journal; test not launched'
    receipt=json.loads(run.stdout)
    assert receipt['ready'] and receipt['phase']=='complete'
'''
    remote=''.join(lines[:function.lineno-1])+replacement+''.join(lines[function.end_lineno:])
    remote=remote.replace("PROFILE_REVISION="+repr(REVISION),"PROFILE_REVISION="+repr(REVISION)+'\nRESOURCE_RELEASE_SOURCE='+repr(release),1)
    marker="    result['idle_prechecks']={}"
    remote=replace_once(remote,marker,"""    result['resource_prechecks']={}
    for boundary in ('before-calibration','after-calibration'):
        report=root/(case.name+'-'+boundary+'-resource-cleanup.stdout.json')
        if report.is_file():
            value=json.loads(report.read_text())
            result['resource_prechecks'][boundary]={
                'ready':value['ready'],'signal_count':len(value['signals']),
                'signaled_pid_count':len({s['pid'] for s in value['signals']}),
                'before_npu_busy_devices':[d['device'] for d in value['before']['npu_busy']],
                'before_nic_owner_entries':value['before']['resource_owner_entries'],
                'before_handle_holder_count':value['before']['handle_holder_count'],
                'before_process_count':value['before']['process_count'],
                'after_process_count':value['after']['process_count'],
                'after_handle_holder_count':value['after']['handle_holder_count']}
"""+marker)
    marker="            result['analysis_complete']=True"
    remote=replace_once(remote,marker,"""            points=[event for event in json.loads(data)['traceEvents'] if event.get('ph')=='i']
            assert points and not any(event['name'].startswith('event_') for event in points),'unnamed trace markers'
            result['trace_milestones']=dict(Counter(event['name'] for event in points))
"""+marker)
    ast.parse(entry);ast.parse(remote)
    return entry,remote


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    config=json.loads(parser.parse_args().args_file.read_text())
    assert config['revision']==REVISION and config['host']=='root@90.90.93.79'
    assert (config['bs'],config['rdma_percent'],config['attempt'],config['post_reboot'])==(512,32.5,1,False)
    here=Path(__file__).resolve().parent
    entry,remote=prepare(here)
    work=Path.cwd()/'ep16-server79-shared24-clean-npu-nic-bs512-1'
    assert not work.exists(),'case already attempted; inspect saved effects, do not replay'
    work.mkdir()
    for name,text in (('run79.py',entry),('remote.py',remote),('stage.py',(here/'stage.py').read_text()),('build.sh',(here/'build.sh').read_text())):
        (work/name).write_text(text,encoding='utf-8')
    arguments=work/'args.json';arguments.write_text(json.dumps(config))
    run=subprocess.run([sys.executable,str(work/'run79.py'),'--args-file',str(arguments)],cwd=work,capture_output=True,timeout=3100)
    (work/'entry.stdout.log').write_bytes(run.stdout);(work/'entry.stderr.log').write_bytes(run.stderr)
    assert len(run.stdout)<9000,'compact output budget exceeded; retain green-local'
    if run.stdout:
        row=json.loads(run.stdout);assert row['revision']==REVISION
    else:row=dict(host=config['host'],revision=REVISION,test_passed=False,phase='entry',exit_code=run.returncode,error='entry produced no receipt; inspect saved logs',stop_after_failure=True)
    output=json.dumps(row,separators=(',',':'),ensure_ascii=True)
    envelope=dict(protocol='cross-zone/v3',type='RESULT',task_id=TASK,iteration=1,event_id='green-'+'0'*64,
                  status='PASS',execution=dict(exit_code=run.returncode,status='EXITED'),summary='Direct EXEC (no AI review):\n'+output)
    assert len(json.dumps(envelope,ensure_ascii=True).encode())<30000
    print(output);return run.returncode


if __name__=='__main__':raise SystemExit(main())

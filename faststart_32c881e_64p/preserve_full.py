"""Stream all retained result files to green PC, without an in-memory archive cap."""
from datetime import datetime,timezone
import json
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

import common
sys.path.append(str(common.REPO/'podc_dataflag_compare'))
from stream_fault import ssh_command,directory_probe,directory_stream,check_archive,file_sha


def main():
    raise RuntimeError('Disabled by user: do not pull raw server data or profiling through full result archives.')
    state=common.jump('import pathlib;print((pathlib.Path('+repr(common.ROOT)+')/"benchmark-state.json").read_text())',30)
    assert state['commits']==common.COMMITS and state['stage']=='stopped_case_failure'
    active=state['active_case'];assert active['stage']=='failed_or_incomplete'
    assert len(active['cleanup'])==8 and all(not n['active_task_processes'] for n in active['cleanup'])
    hosts=list(dict.fromkeys([h for case in state['cases'] for h in case['selected_hosts']]+state['selected_hosts']))
    target=common.WORK/'full-evidence';target.mkdir(parents=True,exist_ok=True)
    result=dict(stage='full_evidence_streaming',pass_=False,test_relaunched=False,
        remote_files_written=False,files_deleted=0,commits=common.COMMITS,components=[])
    def save():
        result['observed_at_utc']=datetime.now(timezone.utc).isoformat()
        (target/'manifest.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    save()
    try:
        folder=common.ROOT+'/runtime/results'
        for host in hosts:
            argv=['docker','exec',common.CONTAINERS[host],'python3','-B','-c',directory_probe(folder)]
            p=subprocess.run(ssh_command(host,argv),capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=50)
            assert p.returncode==0,host+': source metadata query failed: '+p.stderr[-700:]
            metadata=json.loads(p.stdout)
            path=target/(host+'-results.tar.gz')
            if not path.exists():
                # Reserve a conservative uncompressed bound for the single active stream.
                assert shutil.disk_usage(target).free>metadata['bytes']+1024**3,'Insufficient green PC space; originals retained'
                part=target/(path.name+'.'+uuid.uuid4().hex+'.part')
                argv=['docker','exec',common.CONTAINERS[host],'python3','-B','-c',directory_stream(folder)]
                with part.open('xb') as stream:
                    p=subprocess.run(ssh_command(host,argv),stdout=stream,stderr=subprocess.PIPE,timeout=600)
                assert p.returncode==0,host+': stream failed; partial archive and originals retained'
                check_archive(part,metadata,None);part.replace(path)
            item=check_archive(path,metadata,None);item.update(host=host,source_bytes=metadata['bytes'])
            result['components'].append(item);save()
        # Keep the exact controller state locally; export only compact validated facts.
        (target/'benchmark-state.json').write_text(json.dumps(state,indent=2),encoding='utf-8')
        for name in ['offline-state.json','benchmark-result.json','bs512-first-errors-and-storage.json','profile-collection.json']:
            p=common.WORK/name
            if p.is_file():shutil.copyfile(p,target/name)
        verification=common.jump(r'''import json,pathlib,statistics
root=pathlib.Path(ROOT_VALUE);state=json.loads((root/'benchmark-state.json').read_text());assert state['commits']==COMMITS_VALUE
assert len(state['cases'])==3 and state['completed_bs']==[256]
verified=[]
for case in state['cases']:
 nodes=json.loads(pathlib.Path(case['rank_records']).read_text());rows=[r for node in nodes for r in node['rows']]
 assert len(rows)==64 and {r['rank'] for r in rows}==set(range(64))
 assert all(r['pass_'] and r['stage']=='complete' and r['commit']==case['commit'] and len(r['durations_us'])==50 for r in rows)
 maxima=[max(r['durations_us'][i] for r in rows) for i in range(50)]
 assert abs(statistics.mean(maxima)-case['metrics']['mean_us'])<1e-9
 polls=json.loads((root/'runtime'/(case['run_id']+'-resource-polls.json')).read_text())
 assert polls and all(p['summary']['devices']==128 and p['summary']['environments']==16 for p in polls)
 verified.append(dict(branch=case['branch'],bs=case['bs'],mode=case['mode'],run_id=case['run_id'],validated_rank_count=64,mean_us=case['metrics']['mean_us'],resource_polls=len(polls),every_resource_poll_devices=128))
active=state['active_case'];assert len(active['cleanup'])==8 and all(not n['active_task_processes'] for n in active['cleanup'])
print(json.dumps(dict(stage='saved_records_verified',pass_=True,test_relaunched=False,cases=verified,own_processes_remaining=0,failed_bs=512,failed_stage='create_case',kernel_launch_requested=active['classification']['kernel_launch_requested'])))
'''.replace('ROOT_VALUE',repr(common.ROOT)).replace('COMMITS_VALUE',repr(common.COMMITS)),40)
        common.save('final-record-verification.json',verification)
        result.update(stage='all_retained_results_preserved',pass_=True,
            archives_verified=len(result['components']),files=sum(x['file_count'] for x in result['components']),
            source_bytes=sum(x['source_bytes'] for x in result['components']),
            archive_bytes=sum(x['bytes'] for x in result['components']),verification=verification,
            manifest=str(target/'manifest.json'),tmpfs_retained=True)
        save();print(json.dumps(result));return 0
    except Exception as exc:
        result.update(stage='full_evidence_preservation_failed',error_type=type(exc).__name__,error=str(exc)[-1400:]);save()
        print(json.dumps(result));return 1


if __name__=='__main__':raise SystemExit(main())

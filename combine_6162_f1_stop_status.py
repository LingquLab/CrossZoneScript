"""Read-only process check for the superseded .61/.62 request; never launch NPU work."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse,json,sys
import combine_ep16_correctness as runner
REVISION='378ec1bc55bc253fca10970147e1fc6cdd053d17'
TASK='combine-6162-378ec1b-f1-combinations-profile-20261221'
HOSTS=('7.248.102.61','7.248.102.62')
REMOTE=r'''from pathlib import Path
import json
root=Path('/home/cyj/DeepGEMM-Ascend-combine-378ec1bc55bc-6162-f1-combinations-lf')
assert json.loads((root/'.combine-deployment.json').read_text())['commit']==revision
natives={str(root/'.build/pooled_combine/variants'/name/'combine_distributed_host').encode() for name in ('v4','v8','v9','v7')}
matching=[];workers=[];unknown=[]
for proc in Path('/proc').glob('[0-9]*/cmdline'):
    try:
        parts=proc.read_bytes().split(b'\0')
        if natives.intersection(parts):matching.append(int(proc.parent.name))
        if run_name and any(part.startswith(('/home/cyj/'+run_name+'/').encode()) and part.endswith(b'/phase-worker.py') for part in parts):
            workers.append(int(proc.parent.name))
    except FileNotFoundError:pass
    except (OSError,ValueError):unknown.append(int(proc.parent.name))
print('CZD_F1_STOP_STATUS '+json.dumps({'host':host,'matching_candidate_native_pids':matching,'matching_phase_worker_pids':workers,'unreadable_processes':len(unknown),'read_only':True,'npu_launched_by_check':False},sort_keys=True))
'''
def program(host,run_name):
    return 'host='+repr(host)+'\nrevision='+repr(REVISION)+'\nrun_name='+repr(run_name)+'\n'+REMOTE

def main():
    p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
    args=json.loads(p.parse_args().args_file.read_text(encoding='utf-8'))
    assert args['revision']==REVISION and args['subject_task']==TASK
    path=Path('combine-6162-f1_combinations-variants-clean-summary.json')
    result={'subject_task':TASK,'revision':REVISION,'read_only':True,'npu_launched_by_check':False}
    run_name=None
    if path.is_file():
        saved=json.loads(path.read_text(encoding='utf-8'))
        assert saved['revision']==REVISION and saved['hosts']==list(HOSTS)
        run_name=saved['run_name']
        result['saved_summary']={k:saved[k] for k in ('status','run_name','launch_state','npu_launched','completed_variants','reason') if k in saved}
    with ThreadPoolExecutor(max_workers=2) as pool:
        nodes=list(pool.map(lambda h:runner.remote_program(h,program(h,run_name),'CZD_F1_STOP_STATUS ',75),HOSTS))
    result['nodes']=nodes
    ok=all(n.get('read_only') is True and n.get('unreadable_processes')==0 and not n.get('matching_candidate_native_pids') and not n.get('matching_phase_worker_pids') for n in nodes)
    result['status']='PASS' if ok else 'BLOCKED'
    Path('combine-6162-f1-combinations-stop-status.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result,sort_keys=True),file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1
if __name__=='__main__':sys.exit(main())

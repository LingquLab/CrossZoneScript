"""Resume only approved stopped test containers with a verified idle entrypoint, then run EP64."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path

from transport import WORK, CONTAINER, COMMIT, HOSTS, rpc
import run

REMOTE = r'''import hashlib,json,pathlib,subprocess
name=NAME
p=subprocess.run(['docker','inspect',name],capture_output=True,text=True,timeout=10)
assert p.returncode==0,'approved test container not found'
c=json.loads(p.stdout)[0];cfg=c['Config'];state=c['State']
exe=pathlib.PurePosixPath(c['Path']).name;args=c.get('Args') or []
idle_shell=(exe in ('bash','sh') and args in ([],['-i'],['-l'],['--login'],['-il'],['-li']))
idle_sleep=(exe=='sleep' and args in (['infinity'],['inf']))
idle_tail=(exe=='tail' and args in (['-f','/dev/null'],['-F','/dev/null']))
idle_shell_keepalive=(exe in ('bash','sh') and len(args)==2 and args[0]=='-c' and args[1] in (
    'sleep infinity','exec sleep infinity','tail -f /dev/null','exec tail -f /dev/null'))
kind='idle_shell' if idle_shell else 'idle_sleep' if idle_sleep else 'idle_tail' if idle_tail else 'idle_shell_keepalive' if idle_shell_keepalive else 'unrecognized_entrypoint'
health=cfg.get('Healthcheck');env_names={v.split('=',1)[0] for v in cfg.get('Env',[])}
safe=(kind!='unrecognized_entrypoint' and (not health or health.get('Test')==['NONE'])
      and not env_names.intersection({'BASH_ENV','ENV'})
      and c.get('HostConfig',{}).get('RestartPolicy',{}).get('Name')=='no'
      and (not idle_shell or cfg.get('OpenStdin') and cfg.get('Tty'))
      and state['Status']=='exited' and not state.get('OOMKilled'))
row=dict(container_id=c['Id'],container_running=state['Running'],container_status=state['Status'],
         entrypoint_kind=kind,entrypoint_executable=c['Path'],argument_count=len(args),
         argument_sha256=hashlib.sha256(json.dumps(args).encode()).hexdigest(),safe_to_resume=safe,
         container_started=False,npu_operator_launched=False)
if START:
    assert c['Id']==EXPECTED_ID,'approved container identity changed'
    if not state['Running']:
        assert safe,'entrypoint is not a verified idle process'
        q=subprocess.run(['docker','start',c['Id']],capture_output=True,text=True,timeout=30)
        assert q.returncode==0,'docker start failed'
        q=subprocess.run(['docker','inspect','--format','{{.State.Running}}',c['Id']],capture_output=True,text=True,timeout=10)
        assert q.returncode==0 and q.stdout.strip()=='true','test container did not stay running'
        row.update(container_started=True,container_running=True,container_status='running')
print(json.dumps(row))
'''


def inspect(host, start=False, expected_id=''):
    source=REMOTE.replace('EXPECTED_ID',repr(expected_id)).replace('NAME',repr(CONTAINER)).replace('START',repr(start))
    return dict(host=host,**rpc(host,source,65 if start else 25))


def main():
    path=WORK/'environment-resume-state.json'
    state=dict(stage='entrypoint_inspection',pass_=False,test_started=False,commit=COMMIT,
               pr_source_modified=False,state_path=str(path),npu_operator_launched=False)
    def save():
        state['observed_at_utc']=datetime.now(timezone.utc).isoformat()
        path.write_text(json.dumps(state,indent=2))
    try:
        ready=json.loads((WORK/'prepare-state.json').read_text())
        assert ready['pass_'] and ready['commit']==COMMIT
        assert ready['build_result']['prepared_cache']['runtime_compile_guard_verified']
        with ThreadPoolExecutor(max_workers=8) as pool:
            nodes=list(pool.map(inspect,HOSTS))
        state['before']=nodes;save()
        assert all(n['container_running'] or n['safe_to_resume'] for n in nodes), 'Stopped container entrypoint requires inspection; no container started'
        state['stage']='resume_verified_idle_containers';save()
        def resume(node):
            return inspect(node['host'],True,node['container_id']) if not node['container_running'] else node
        with ThreadPoolExecutor(max_workers=8) as pool:
            after=list(pool.map(resume,nodes))
        state.update(stage='all_eight_existing_environments_ready',pass_=True,after=after,
                     resumed_hosts=[n['host'] for n in after if n['container_started']])
        assert all(n['container_running'] for n in after)
        save()
    except Exception as exc:
        state.update(stage='environment_resume_incomplete',error_type=type(exc).__name__,error=str(exc)[-1200:])
        save();print(json.dumps(state));return 1
    return run.main()


if __name__=='__main__':
    raise SystemExit(main())

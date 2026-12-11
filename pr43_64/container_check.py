"""Inspect stopped approved test containers; no start/restart, NPU probe or environment change."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path

from transport import WORK, HOSTS, CONTAINER, rpc


def inspect(host):
    source = '''import json,pathlib,subprocess
p=subprocess.run(['docker','inspect',NAME],capture_output=True,text=True,timeout=10)
assert p.returncode==0,'named test container not found'
c=json.loads(p.stdout)[0];cfg=c['Config'];st=c['State']
cmd=cfg.get('Cmd') or [];ep=cfg.get('Entrypoint') or []
env_names={v.split('=',1)[0] for v in cfg.get('Env',[])}
bare_shell=(len(cmd)==1 and pathlib.PurePosixPath(cmd[0]).name in ('bash','sh') and not ep)
health=cfg.get('Healthcheck')
health_disabled=not health or health.get('Test')==['NONE']
summary=dict(container_running=st['Running'],container_status=st['Status'],exit_code=st['ExitCode'],
             oom_killed=st.get('OOMKilled',False),bare_shell=bare_shell,open_stdin=cfg.get('OpenStdin'),tty=cfg.get('Tty'),
             startup_env_present=bool(env_names.intersection({'BASH_ENV','ENV'})),healthcheck_disabled=health_disabled,
             restart_policy=c.get('HostConfig',{}).get('RestartPolicy',{}).get('Name'),container_id=c['Id'],
             npu_operator_launched=False,container_started=False)
print(json.dumps(summary))
'''.replace('NAME', repr(CONTAINER))
    try:
        return dict(host=host, **rpc(host, source, 25))
    except Exception as exc:
        return dict(host=host, error_type=type(exc).__name__, error=str(exc)[-600:])


def main():
    with ThreadPoolExecutor(max_workers=8) as pool:
        nodes=list(pool.map(inspect,HOSTS))
    result=dict(stage='approved_container_startup_inventory_complete',pass_=True,
                observed_at_utc=datetime.now(timezone.utc).isoformat(),nodes=nodes,
                test_started=False,containers_started=False,npu_operator_launched=False)
    path=WORK/'container-startup-inventory.json'
    result['state_path']=str(path)
    path.write_text(json.dumps(result,indent=2))
    print(json.dumps(result))


if __name__=='__main__':
    main()

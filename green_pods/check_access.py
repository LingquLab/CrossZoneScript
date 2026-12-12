"""Green-controller SSH authentication checks through the user-specified bastion."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import time


def failure_kind(stderr):
    lower=stderr.lower()
    for token,kind in (
        ('permission denied','authentication_failed'),('host key verification failed','host_key_verification_failed'),
        ('remote host identification has changed','host_key_changed'),('connection refused','connection_refused'),
        ('timed out','connection_timeout'),('no route to host','no_route'),('could not resolve','name_resolution_failed'),
        ('administratively prohibited','forwarding_denied'),('connection closed','connection_closed')):
        if token in lower:return kind
    return 'ssh_or_remote_command_failed'


def main():
    inventory=json.loads(Path(__file__).with_name('inventory.json').read_text(encoding='utf-8'))
    hosts=inventory['hosts'];jump=inventory['jump']
    assert len(hosts)==16 and len({h['host'] for h in hosts})==16
    assert all(h['port']==(2222 if h['host']=='7.248.102.53' else 22) for h in hosts)
    work=Path('D:/7_server_check/crose-zone/pod-access-948612e9')/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    work.mkdir(parents=True,exist_ok=True)
    candidate=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(candidate) if candidate.is_file() else shutil.which('ssh')
    assert ssh,'OpenSSH client not found'
    config=work/'ssh_config'
    # Use real IP Host patterns so existing per-host identity rules continue to match.
    lines=['Host *','  BatchMode yes','  UpdateHostKeys no','  ConnectTimeout 8','  ConnectionAttempts 1',
           '  StrictHostKeyChecking accept-new','  ServerAliveInterval 5','  ServerAliveCountMax 1',
           'Host '+jump['host'],'  User root','  Port '+str(jump['port']),'  ProxyJump none']
    for host in hosts:
        lines+=['Host '+host['host'],'  User root','  Port '+str(host['port']),
                '  ProxyJump root@'+jump['host']+':'+str(jump['port'])]
    existing=Path.home()/'.ssh/config'
    if existing.is_file():lines+=['Host *','  Include "'+existing.as_posix()+'"']
    config.write_text('\n'.join(lines)+'\n',encoding='utf-8')
    def probe(host):
        began=time.monotonic()
        argv=[ssh,'-F',str(config),'-T','-p',str(host['port']),host['user']+'@'+host['host'],
              'id -un\nhostname\nuname -m']
        result=dict(host=host['host'],port=host['port'],user=host['user'],pod=host.get('pod','bastion'),
                    accessible=False,via_jump=host['host']!=jump['host'])
        try:
            p=subprocess.run(argv,stdin=subprocess.DEVNULL,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=28)
            (work/(host['host']+'.stderr.log')).write_text(p.stderr,encoding='utf-8')
            result['ssh_exit_code']=p.returncode
            output=p.stdout.splitlines()
            if p.returncode==0 and len(output)>=3:
                username,hostname,arch=output[-3:]
                assert len(username)<=32 and len(hostname)<=128 and len(arch)<=40,'Unexpected identity output'
                result.update(accessible=username=='root',authenticated=True,remote_user=username,hostname=hostname,architecture=arch)
                if username!='root':result['failure_kind']='unexpected_remote_user'
            else:result['failure_kind']=failure_kind(p.stderr)
        except subprocess.TimeoutExpired:
            result.update(failure_kind='probe_timeout',ssh_exit_code=None)
        except Exception as exc:
            result.update(failure_kind=type(exc).__name__,ssh_exit_code=None)
        result['elapsed_seconds']=round(time.monotonic()-began,3)
        return result
    jump_result=probe(jump)
    with ThreadPoolExecutor(max_workers=4) as pool:nodes=list(pool.map(probe,hosts))
    result=dict(stage='new_green_pods_ssh_access_checked',pass_=True,observed_at_utc=datetime.now(timezone.utc).isoformat(),
        perspective='green controller through root@7.221.134.132:8120',jump_probe=jump_result,
        total_hosts=16,accessible_count=sum(n['accessible'] for n in nodes),all_targets_accessible=all(n['accessible'] for n in nodes),
        nodes=nodes,npu_operator_launched=False,benchmark_started=False,remote_configuration_changed=False)
    path=work/'access-results.json';result['state_path']=str(path)
    path.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':main()

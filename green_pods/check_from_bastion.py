"""Check existing bastion-local SSH authentication; copy no keys and change no SSH config."""
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import shutil
import subprocess

REMOTE=r'''from concurrent.futures import ThreadPoolExecutor
import json,pathlib,shutil,subprocess,tempfile,time
HOSTS=HOSTS_VALUE

def failure(stderr):
    s=stderr.lower()
    for token,label in (('permission denied','authentication_failed'),('host key verification failed','host_key_verification_failed'),('remote host identification has changed','host_key_changed'),('connection refused','connection_refused'),('timed out','connection_timeout'),('no route to host','no_route')):
        if token in s:return label
    return 'ssh_or_remote_command_failed'
with tempfile.TemporaryDirectory(prefix='codex-pod-access-948612e9-') as directory:
    known=pathlib.Path(directory)/'known_hosts'
    original=pathlib.Path.home()/'.ssh/known_hosts'
    if original.is_file():shutil.copyfile(original,known)
    else:known.touch()
    def probe(host):
        row=dict(host=host['host'],port=host['port'],pod=host['pod'],accessible=False)
        argv=['ssh','-T','-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8',
              '-o','ConnectionAttempts=1','-o','StrictHostKeyChecking=accept-new',
              '-o','UserKnownHostsFile='+str(known),'-o','ProxyCommand=none','-o','ProxyJump=none',
              '-p',str(host['port']),'root@'+host['host'],'id -un\nhostname\nuname -m']
        began=time.monotonic()
        try:
            p=subprocess.run(argv,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=20)
            row['ssh_exit_code']=p.returncode;lines=p.stdout.splitlines()
            if p.returncode==0 and len(lines)>=3:
                user,name,arch=lines[-3:]
                assert len(name)<=128 and len(arch)<=40
                row.update(accessible=user=='root',remote_user=user,hostname=name,architecture=arch)
            else:row['failure_kind']=failure(p.stderr)
        except subprocess.TimeoutExpired:row.update(ssh_exit_code=None,failure_kind='probe_timeout')
        except Exception as exc:row.update(ssh_exit_code=None,failure_kind=type(exc).__name__)
        row['elapsed_seconds']=round(time.monotonic()-began,3)
        return row
    with ThreadPoolExecutor(max_workers=4) as pool:nodes=list(pool.map(probe,HOSTS))
print(json.dumps(dict(nodes=nodes,accessible_count=sum(n['accessible'] for n in nodes),all_targets_accessible=all(n['accessible'] for n in nodes))))
'''


def main():
    inventory=json.loads(Path(__file__).with_name('inventory.json').read_text())
    work=Path('D:/7_server_check/crose-zone/pod-access-948612e9/20261212T144651Z')
    assert (work/'access-results.json').is_file() and (work/'ssh_config').is_file()
    candidate=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(candidate) if candidate.is_file() else shutil.which('ssh')
    source=REMOTE.replace('HOSTS_VALUE',repr(inventory['hosts']));compile(source,'bastion_probe','exec')
    p=subprocess.run([ssh,'-F',str(work/'ssh_config'),'-T','-p','8120','root@7.221.134.132','python3 -'],
                     input=source,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=115)
    (work/'bastion-origin.stderr.log').write_text(p.stderr,encoding='utf-8')
    assert p.returncode==0,'Bastion-side probe failed; see green-local stderr log'
    result=json.loads(p.stdout)
    result.update(stage='bastion_origin_ssh_access_checked',pass_=True,observed_at_utc=datetime.now(timezone.utc).isoformat(),
        perspective='SSH client running on root@7.221.134.132:8120 with its existing authentication',
        npu_operator_launched=False,remote_ssh_configuration_changed=False,credentials_copied=False)
    path=work/'bastion-origin-results.json';result['state_path']=str(path)
    path.write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result))


if __name__=='__main__':main()

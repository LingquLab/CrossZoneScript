"""Reboot the explicitly authorized server188 once and verify recovery by boot ID and NPU queries."""
import argparse
import ast
import json
import os
from pathlib import Path
import re
import runpy
import shlex
import shutil
import subprocess
import time

IDENTITY='''import json,os,pathlib,socket
assert socket.gethostname()=='root-188' and os.geteuid()==0
print(json.dumps({'hostname':socket.gethostname(),'boot_id':pathlib.Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
 'uptime_seconds':float(pathlib.Path('/proc/uptime').read_text().split()[0])}))
'''
RECOVERY='''
from pathlib import Path
import socket
assert socket.gethostname()=='root-188'
info=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=20)
current=sample()
result={'hostname':socket.gethostname(),'boot_id':Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
 'uptime_seconds':float(Path('/proc/uptime').read_text().split()[0]),'npu_smi_exit_code':info.returncode,
 'visible_devices':[row['device'] for row in current['devices'] if row['state']!='unknown'],
 'busy':[[row['device'],row.get('pids',[])] for row in current['devices'] if row['state']=='busy'],
 'unknown':[row['device'] for row in current['devices'] if row['state']=='unknown'],'retained_builds':{}}
for revision in ('416c2a3473c5',):
 root=Path('/root/ubx-ep16-urma-'+revision)
 result['retained_builds'][revision]={name:(root/name).read_text().strip() if (root/name).is_file() else None
  for name in ('build-revision','build-status.txt')}
version=Path('/usr/local/Ascend/driver/version.info')
result['driver_version']=[line for line in version.read_text().splitlines() if line.startswith(('Version=','ascendhal_version='))] if version.is_file() else []
result['nic_ports']=[]
for nic in sorted(Path('/sys/class/infiniband').glob('*')):
 port=nic/'ports/1/state'
 result['nic_ports'].append({'nic':nic.name,'state':port.read_text().strip() if port.is_file() else None})
print(json.dumps(result,separators=(',',':')))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args=={'host':'root@90.90.93.188','request_id':'server188-reboot-relay5recv20-1'}
    receipt=Path(args['request_id']+'.green.json')
    assert not receipt.exists(),'reboot journal exists; recover by read-only boot-ID checks, never replay the reboot'
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh');assert ssh
    options=['-o','BatchMode=yes','-o','ConnectTimeout=4','-o','StrictHostKeyChecking=yes',
             '-o','ServerAliveInterval=4','-o','ServerAliveCountMax=1']
    def remote(source,timeout=15):
        return subprocess.run([ssh,*options,args['host'],shlex.join(['python3','-I','-'])],
                              input=source.encode(),capture_output=True,timeout=timeout)
    pre=remote(IDENTITY);Path(args['request_id']+'-before.green.log').write_bytes(pre.stdout+pre.stderr)
    assert pre.returncode==0,'cannot verify authorized root-188 identity; reboot not issued'
    before=json.loads(pre.stdout);assert re.fullmatch('[0-9a-f-]{36}',before['boot_id'])
    state={'host':args['host'],'request_id':args['request_id'],'authorization':'user explicitly requested server188 reboot',
           'phase':'prepared','before':before,'reboot_command_started':False,'restart_confirmed':False,'ssh_restored':False}
    def save():
        temporary=receipt.with_suffix('.tmp')
        with temporary.open('w',encoding='utf-8') as stream:
            json.dump(state,stream,separators=(',',':'));stream.flush();os.fsync(stream.fileno())
        temporary.replace(receipt)
    save()
    started=time.monotonic();state.update(phase='issuing reboot',reboot_command_started=True,
                                        issued_epoch_ms=round(time.time()*1000));save()
    try:
        command=subprocess.run([ssh,*options,args['host'],'systemctl','reboot'],capture_output=True,timeout=30)
        Path(args['request_id']+'-command.green.log').write_bytes(command.stdout+command.stderr)
        state['command_returncode']=command.returncode
        if command.returncode not in (0,255):
            state['command_error']=re.sub(r'[\x00-\x1f\x7f]',' ',command.stderr.decode(errors='replace'))[-400:]
    except subprocess.TimeoutExpired as error:
        state['command_returncode']=None;state['command_timed_out']=True
        Path(args['request_id']+'-command.green.log').write_bytes((error.stdout or b'')+(error.stderr or b''))
    # A disconnected SSH command is an ambiguous command result. Poll boot ID;
    # never send another reboot merely because the command returned nonzero.
    state['phase']='waiting for new boot';save()
    helper=runpy.run_path(str(Path(__file__).with_name('occupancy.py')))
    parts=helper['REMOTE'].split('first=sample();');assert len(parts)==2
    recovery=parts[0]+RECOVERY;ast.parse(recovery)
    deadline=started+600;attempts=0;after=None
    while time.monotonic()<deadline:
        attempts+=1
        try:
            probe=remote(IDENTITY)
            if probe.returncode==0:
                identity=json.loads(probe.stdout)
                if identity['boot_id']!=before['boot_id']:
                    state.update(restart_confirmed=True,ssh_restored=True,after_identity=identity,
                                 phase='checking NPU recovery');save()
                    check=remote(recovery,timeout=85)
                    Path(args['request_id']+'-recovery.green.log').write_bytes(check.stdout+check.stderr)
                    if check.returncode==0:
                        after=json.loads(check.stdout);state['after']=after
                        if after['boot_id']==identity['boot_id'] and after['npu_smi_exit_code']==0 and (after['visible_devices']==list(range(16)) and {x['nic'] for x in after['nic_ports']}=={'rocep5s0f0','rocep53s0f0','rocep165s0f0','rocep213s0f0','roceP1p5s0f0','roceP1p53s0f0','roceP1p165s0f0','roceP1p213s0f0'} and all(x['state']=='4: ACTIVE' for x in after['nic_ports']) and after['retained_builds']['416c2a3473c5']=={'build-revision':'416c2a3473c500fe40fb096ee57807ba634ab1c3','build-status.txt':'complete 0'}):
                            break
                    state['last_probe']='new boot reachable; NPU query not ready'
                else:state['last_probe']='original boot still reachable'
            else:state['last_probe']='SSH unavailable'
        except (subprocess.TimeoutExpired,ValueError,OSError) as error:
            state['last_probe']=type(error).__name__
        state['poll_attempts']=attempts;state['elapsed_seconds']=round(time.monotonic()-started,1);save()
        time.sleep(5)
    complete=bool(state['restart_confirmed'] and after and after['boot_id']==state['after_identity']['boot_id']
                  and after['boot_id']!=before['boot_id'] and after['npu_smi_exit_code']==0 and (after['visible_devices']==list(range(16)) and {x['nic'] for x in after['nic_ports']}=={'rocep5s0f0','rocep53s0f0','rocep165s0f0','rocep213s0f0','roceP1p5s0f0','roceP1p53s0f0','roceP1p165s0f0','roceP1p213s0f0'} and all(x['state']=='4: ACTIVE' for x in after['nic_ports']) and after['retained_builds']['416c2a3473c5']=={'build-revision':'416c2a3473c500fe40fb096ee57807ba634ab1c3','build-status.txt':'complete 0'}))
    state.update(phase='complete' if complete else 'recovery not confirmed within bounded window',
                 reboot_completed=complete,poll_attempts=attempts,elapsed_seconds=round(time.monotonic()-started,1))
    save()
    output=json.dumps(state,separators=(',',':'));assert len(output.encode())<10000
    print(output)
    if not complete:raise SystemExit(10)


if __name__=='__main__':main()

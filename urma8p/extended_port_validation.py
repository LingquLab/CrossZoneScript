# Copyright (c) 2026 TileXR Project.
# 保留短窗口失败结果，使用更长的连续传输完成逐端口首次覆盖；复用已通过的资格及回归。
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
revision=args['revision'];job=args['job_id']
assert revision=='5f16f81befb34e08111852e2a9532929a0f0db4b' and job=='738a007a-b3ad-4b23-99a3-18e2ae06ef1f'
trial=int(args.get('trial',1));assert trial in (1,2)
folder=Path.cwd()/('job-738a007a-extended-ports-'+revision[:12]+('-r'+str(trial) if trial>1 else ''));folder.mkdir()
def readonly(label,action):
    child=dict(revision=revision,job_id=job,ssh_port=31587,run_tag=label,action=action,timeout=45)
    request=folder/(label+'-request.json');request.write_text(json.dumps(child),encoding='utf-8')
    result=subprocess.run([sys.executable,str(Path(__file__).with_name('bridge.py')),'--args-file',str(request)],capture_output=True,text=True,timeout=90)
    (folder/(label+'-stdout.log')).write_text(result.stdout,encoding='utf-8')
    (folder/(label+'-stderr.log')).write_text(result.stderr,encoding='utf-8')
    values=[]
    for line in result.stdout.splitlines():
        try:value=json.loads(line)
        except ValueError:continue
        if isinstance(value,dict) and value.get('task')=='urma8p':values.append(value)
    if result.returncode or not values:
        print(json.dumps(dict(stage='extended_port_wait',status='UNKNOWN',case=label)),flush=True)
        raise SystemExit(0)
    return values[-1]

if trial==2:
    print(json.dumps(readonly('partial-fullmesh-read','inspect_partial_port_measurements')),flush=True)
    deadline=time.monotonic()+120
    probe=0
    while True:
        probe+=1
        state=readonly('idle-wait-'+str(probe),'inspect_device_availability')
        if state.get('idle_device_count')==8 and not state.get('processes'):
            print(json.dumps(dict(stage='extended_port_wait',status='IDLE',probes=probe)),flush=True);break
        if time.monotonic()>=deadline:
            print(json.dumps(dict(stage='extended_port_wait',status='BUSY',test_started=False,latest_occupancy=state)),flush=True)
            raise SystemExit(0)
        time.sleep(min(5,max(0,deadline-time.monotonic())))

for mode in ('fullmesh','hybrid'):
    tag='j738-extended-'+mode+('-r'+str(trial) if trial>1 else '')
    child=dict(revision=revision,job_id=job,ssh_port=31587,run_tag=tag,action='run_port_screen',operator_mode=mode,
               screen_iterations=100000,screen_samples=1,screen_workers=16,screen_timeout=600,timeout=720)
    request=folder/(tag+'-request.json');request.write_text(json.dumps(child),encoding='utf-8')
    try:
        result=subprocess.run([sys.executable,str(Path(__file__).with_name('bridge.py')),'--args-file',str(request)],
                              capture_output=True,text=True,timeout=790)
    except subprocess.TimeoutExpired:
        print(json.dumps(dict(stage='extended_port_stop',case=tag,status='UNKNOWN',reason='bridge_timeout')),flush=True);break
    (folder/(tag+'-stdout.log')).write_text(result.stdout,encoding='utf-8')
    (folder/(tag+'-stderr.log')).write_text(result.stderr,encoding='utf-8')
    values=[]
    for line in result.stdout.splitlines():
        try:value=json.loads(line)
        except ValueError:continue
        if isinstance(value,dict) and value.get('task')=='urma8p':values.append(value)
    for value in values:print(json.dumps(value),flush=True)
    if result.returncode:
        remote=Path.cwd()/('operations-'+revision[:12])/('run_port_screen-meta-'+tag)/'remote-stderr.log'
        error=remote.read_text(encoding='utf-8',errors='replace')[-1200:] if remote.is_file() else result.stderr[-900:]
        print(json.dumps(dict(task='urma8p',revision=revision,stage='extended_port_stop',case=tag,status='FAIL',
            exit_code=result.returncode,error_excerpt=error,saved_folder=str(folder))),flush=True);break

# Copyright (c) 2026 TileXR Project.
# 复用新主机已通过的资格记录，先验证两个算子和控制面，再分别采集全部物理端口。
import argparse
import json
from pathlib import Path
import subprocess
import sys

parser=argparse.ArgumentParser()
parser.add_argument('--args-file',required=True)
args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
revision=args['revision']
assert revision=='5f16f81befb34e08111852e2a9532929a0f0db4b'
trial=int(args.get('trial',1));assert trial in (1,2)
folder=Path.cwd()/('new-job-5a55207d-validation-'+revision[:12]+('-r'+str(trial) if trial>1 else ''));folder.mkdir()
stages=[]
for tag,mode,size in [('pure-small','fullmesh',512),('hybrid-small','hybrid',65540),('control-small','control',65540)]:
    stages.append((tag,dict(action='run_smoke',operator_mode=mode,peer_bytes=size,checks=8,warmup=2,
         iterations=3,batches=1,run_seconds=120,chunk_kib=2048,payload_batch=8 if mode=='fullmesh' else 4,
         require_device_status=True,timeout=180)))
for mode in ('fullmesh','hybrid'):
    stages.append(('all-ports-'+mode,dict(action='run_port_screen',operator_mode=mode,timeout=440)))
for tag,fields in stages:
    if trial>1: tag+='-r'+str(trial)
    child=dict(revision=revision,job_id='5a55207d-e8dd-4581-b653-43a93bb43019',ssh_port=32532,run_tag=tag,**fields)
    request=folder/(tag+'-request.json');request.write_text(json.dumps(child),encoding='utf-8')
    result=subprocess.run([sys.executable,str(Path(__file__).with_name('bridge.py')),'--args-file',str(request)],
                         capture_output=True,text=True,timeout=child['timeout']+60)
    (folder/(tag+'-stdout.log')).write_text(result.stdout,encoding='utf-8')
    (folder/(tag+'-stderr.log')).write_text(result.stderr,encoding='utf-8')
    values=[]
    for line in result.stdout.splitlines():
        try: value=json.loads(line)
        except ValueError: continue
        if isinstance(value,dict) and value.get('task')=='urma8p': values.append(value)
    for value in values:
        if value.get('stage')=='candidate_smoke':
            value=dict(task='urma8p',revision=revision,stage='new_job_small_regression',case=tag,status=value['status'],
                validated_ranks=sum(r['validated'] for r in value['ranks']),errors=value.get('errors',[]),report=value['report'])
        print(json.dumps(value),flush=True)
    if result.returncode:
        print(json.dumps(dict(task='urma8p',revision=revision,stage='new_job_validation_stop',case=tag,status='FAIL',
            exit_code=result.returncode,had_structured_result=bool(values),saved_folder=str(folder))),flush=True)
        break

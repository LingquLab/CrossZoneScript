# Copyright (c) 2026 TileXR Project.
# 在替换作业核验保留产物，完成一次性环境资格、小数据回归与全部端口采样；失败即停止。
import argparse
import json
from pathlib import Path
import subprocess
import sys

parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
revision=args['revision'];job=args['job_id']
assert revision=='5f16f81befb34e08111852e2a9532929a0f0db4b' and job=='738a007a-b3ad-4b23-99a3-18e2ae06ef1f'
trial=int(args.get('trial',1));assert trial in (1,2)
folder=Path.cwd()/('job-738a007a-validation-'+revision[:12]+('-r'+str(trial) if trial>1 else ''));folder.mkdir()
stages=[('j738-reuse-build',dict(action='reuse_existing_build',timeout=60,
         archive_sha256='a6118117a8802b54feb47d0633b079bd59bafb7300d65835d4191db61a0dc195')),
        ('j738-qualification',dict(action='qualify_new_job',timeout=510))]
if trial==2:
    stages=[('j738-executable-modes',dict(action='restore_test_executable_modes',timeout=60))]
for tag,mode,size in [('j738-pure-small','fullmesh',512),('j738-hybrid-small','hybrid',65540),('j738-control-small','control',65540)]:
    stages.append((tag,dict(action='run_smoke',operator_mode=mode,peer_bytes=size,checks=8,warmup=2,
          iterations=3,batches=1,run_seconds=120,chunk_kib=2048,payload_batch=8 if mode=='fullmesh' else 4,
          require_device_status=True,timeout=180)))
for mode in ('fullmesh','hybrid'):
    stages.append(('j738-ports-'+mode,dict(action='run_port_screen',operator_mode=mode,timeout=440)))
for tag,fields in stages:
    if trial>1: tag+='-r'+str(trial)
    child=dict(revision=revision,job_id=job,ssh_port=31587,run_tag=tag,**fields)
    request=folder/(tag+'-request.json');request.write_text(json.dumps(child),encoding='utf-8')
    try:
        result=subprocess.run([sys.executable,str(Path(__file__).with_name('bridge.py')),'--args-file',str(request)],
                              capture_output=True,text=True,timeout=child['timeout']+60)
    except subprocess.TimeoutExpired:
        print(json.dumps(dict(stage='replacement_validation_stop',case=tag,status='UNKNOWN',reason='bridge_timeout')),flush=True)
        break
    (folder/(tag+'-stdout.log')).write_text(result.stdout,encoding='utf-8')
    (folder/(tag+'-stderr.log')).write_text(result.stderr,encoding='utf-8')
    values=[]
    for line in result.stdout.splitlines():
        try:value=json.loads(line)
        except ValueError:continue
        if isinstance(value,dict) and value.get('task')=='urma8p':values.append(value)
    for value in values:
        if value.get('stage')=='candidate_smoke':
            value=dict(task='urma8p',revision=revision,stage='replacement_small_regression',case=tag,status=value['status'],
                validated_ranks=sum(r['validated'] for r in value['ranks']),errors=value.get('errors',[]),report=value['report'])
        print(json.dumps(value),flush=True)
    if result.returncode:
        log_tag=child['action']+'-'+str(child.get('peer_bytes','meta'))+'-'+tag
        remote=Path.cwd()/('operations-'+revision[:12])/log_tag/'remote-stderr.log'
        excerpt=remote.read_text(encoding='utf-8',errors='replace')[-1200:] if remote.is_file() else result.stderr[-900:]
        print(json.dumps(dict(task='urma8p',revision=revision,stage='replacement_validation_stop',case=tag,status='FAIL',
            exit_code=result.returncode,had_structured_result=bool(values),error_excerpt=excerpt,saved_folder=str(folder))),flush=True)
        break

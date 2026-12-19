# Copyright (c) 2026 TileXR Project.
# 恢复固定源码包并在新作业编译，通过后仅执行一次该环境的官方 HCCL 资格检查。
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
folder=Path.cwd()/('new-job-5a55207d-prepare-'+revision[:12])
folder.mkdir()
stages=[('build',dict(action='restore_saved_archive_build',hybrid_build=True,
         archive_sha256='a6118117a8802b54feb47d0633b079bd59bafb7300d65835d4191db61a0dc195',timeout=720)),
        ('qualification',dict(action='qualify_new_job',timeout=510))]
for label,fields in stages:
    child=dict(revision=revision,job_id='5a55207d-e8dd-4581-b653-43a93bb43019',ssh_port=32532,run_tag='new-job-5a55207d',**fields)
    request=folder/(label+'-request.json');request.write_text(json.dumps(child),encoding='utf-8')
    result=subprocess.run([sys.executable,str(Path(__file__).with_name('bridge.py')),'--args-file',str(request)],
                          capture_output=True,text=True,timeout=child['timeout']+250)
    (folder/(label+'-stdout.log')).write_text(result.stdout,encoding='utf-8')
    (folder/(label+'-stderr.log')).write_text(result.stderr,encoding='utf-8')
    records=[]
    for line in result.stdout.splitlines():
        try: value=json.loads(line)
        except ValueError: continue
        if isinstance(value,dict) and 'stage' in value: records.append(value)
    for value in records: print(json.dumps(value),flush=True)
    print(json.dumps(dict(stage='new_job_preparation_step',case=label,revision=revision,
        status='PASS' if result.returncode==0 else 'FAIL',exit_code=result.returncode,saved_folder=str(folder))),flush=True)
    if result.returncode: break

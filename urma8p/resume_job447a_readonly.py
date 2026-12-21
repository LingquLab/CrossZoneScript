# Copyright (c) 2026 TileXR Project.
# 桥接恢复后合并执行可重复的只读环境与 AllGather 工具检查，不启动或重复任何 NPU 测试。
import argparse
import datetime
import json
from pathlib import Path
import subprocess
import sys

parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
assert args['job_id']=='447a1b93-5793-4e51-9ee3-e2ed3d0a3af5'
stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
folder=Path.cwd()/('job447a-readonly-'+stamp);folder.mkdir()
request=folder/'request.json';request.write_text(json.dumps(args),encoding='utf-8')
for name in ('new_environment.py','inspect_allgather_tool.py'):
    result=subprocess.run([sys.executable,str(Path(__file__).with_name(name)),'--args-file',str(request)],
                          capture_output=True,text=True,timeout=65)
    (folder/(name+'-stdout.log')).write_text(result.stdout,encoding='utf-8')
    (folder/(name+'-stderr.log')).write_text(result.stderr,encoding='utf-8')
    values=[]
    for line in result.stdout.splitlines():
        try:value=json.loads(line)
        except ValueError:continue
        if isinstance(value,dict) and 'stage' in value:values.append(value)
    for value in values:print(json.dumps(value),flush=True)
    if result.returncode:
        print(json.dumps(dict(stage='readonly_resume_stop',case=name,status='FAIL',exit_code=result.returncode,
              error_excerpt=result.stderr[-1000:],saved_folder=str(folder))),flush=True)
        break

# Copyright (c) 2026 TileXR Project.
# 先将旧失败证据保存到绿区，再运行并保存官方 AllGather；回传摘要而非完整原始日志。
import argparse
import datetime
import hashlib
import json
from pathlib import Path
import re
import subprocess

parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
assert args['job_id']=='447a1b93-5793-4e51-9ee3-e2ed3d0a3af5'
stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
local=Path('D:/work/TileXR-results')/args['job_id']/('allgather-'+stamp);local.mkdir(parents=True)
key=Path('D:/work/盘古训练关键问题/pem/public_huabei3_fp8.pem');assert key.is_file()
ssh=['ssh','-T','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=10',
     '-i',str(key),'-p','30784','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com']
worker=Path(__file__).with_name('job447a_allgather_remote.py').read_text(encoding='utf-8')

def remote(action,timeout):
    import shlex
    payload=dict(job_id=args['job_id'],action=action)
    result=subprocess.run(ssh+['python3 - '+shlex.quote(json.dumps(payload))],input=worker,
                          capture_output=True,text=True,timeout=timeout)
    (local/(action+'-stdout.log')).write_text(result.stdout,encoding='utf-8')
    (local/(action+'-stderr.log')).write_text(result.stderr,encoding='utf-8')
    values=[]
    for line in result.stdout.splitlines():
        try:value=json.loads(line)
        except ValueError:continue
        if isinstance(value,dict) and value.get('task')=='urma8p':values.append(value)
    if result.returncode or not values:
        print(json.dumps(dict(stage='allgather_workflow_stop',case=action,status='FAIL',exit_code=result.returncode,
              error_excerpt=result.stderr[-1600:],green_directory=str(local))),flush=True)
        return None
    return values[-1]

snapshot=remote('snapshot_old_failure',60)
if snapshot is None:raise SystemExit(0)
old=local/'old-b842-evidence';old.mkdir()
for name,content in snapshot['files'].items():
    relative=Path(name);assert not relative.is_absolute() and '..' not in relative.parts
    path=old/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(content,encoding='utf-8')
first=[]
for name,content in snapshot['files'].items():
    if re.search(r'rank[0-7]\.log$',name):
        rows=[line[:600] for line in content.splitlines() if ' FAIL ' in line or 'device status ret=' in line]
        if rows:first.append(dict(file=Path(name).name,errors=rows[:1]))
print(json.dumps(dict(stage='old_failure_evidence_saved',green_directory=str(old),saved_files=len(snapshot['files']),
      truncated_files=len(snapshot['truncated_files']),first_rank_errors=first)),flush=True)
result=remote('allgather',730)
if result is None:raise SystemExit(0)
print(json.dumps(result),flush=True)
download=remote('download_allgather',60)
if download is None:raise SystemExit(0)
folder=local/'official-allgather';folder.mkdir()
index=[]
for name,content in download['files'].items():
    assert Path(name).name==name
    data=content.encode('utf-8');(folder/name).write_bytes(data)
    index.append(dict(file=name,bytes=len(data),sha256=hashlib.sha256(data).hexdigest()))
manifest=dict(job_id=args['job_id'],allgather_status=result.get('status') or result.get('state'),files=index,
              old_evidence_files=len(snapshot['files']),raw_data_pushed_to_tilexr=False)
(local/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(dict(stage='allgather_green_local_saved',green_directory=str(local),files=index,
      raw_data_pushed_to_tilexr=False)),flush=True)

# Copyright (c) 2026 TileXR Project.
# 只读定位当前 SDK 的官方 AllGather 测试源码、可执行文件及数据量和带宽公式，不启动 NPU。
import argparse
import json
from pathlib import Path
import subprocess

parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
assert args['job_id']=='447a1b93-5793-4e51-9ee3-e2ed3d0a3af5'
key=Path('D:/work/盘古训练关键问题/pem/public_huabei3_fp8.pem');assert key.is_file()
code=r'''import json,re,shutil
from pathlib import Path
base=Path('/usr/local/Ascend/ascend-toolkit/latest/tools/hccl_test').resolve()
assert base.is_dir()
files=[];hits=[]
for path in sorted(base.rglob('*')):
 if not path.is_file() or len(path.relative_to(base).parts)>5:continue
 name=path.name.lower();is_gather='allgather' in name or 'all_gather' in name
 if is_gather:files.append(dict(file=str(path.relative_to(base)),bytes=path.stat().st_size,executable=bool(path.stat().st_mode&0o111)))
 if not is_gather or path.suffix not in ('.cc','.cpp','.h','.hpp'):continue
 if path.stat().st_size>256*1024:continue
 lines=path.read_text(errors='replace').splitlines()
 for index,line in enumerate(lines):
  if any(word in line for word in ('HcclAllGather(', 'bandwidth', 'Bandwidth', 'GetDataCount', 'dataCount', 'recvCount','sendCount')):
   hits.append(dict(file=str(path.relative_to(base)),line=index+1,excerpt=line.strip()[:200]))
# 限制回传源码片段总数，避免输出完整实现。
selected=[]
for keyword in ('HcclAllGather(', 'bandwidth', 'Bandwidth', 'recvCount', 'sendCount', 'dataCount'):
 match=next((row for row in hits if keyword in row['excerpt'] and row not in selected),None)
 if match:selected.append(match)
readme=[]
for name in ('README.md','README_en.md'):
 path=base/name
 if not path.is_file():continue
 for line in path.read_text(errors='replace').splitlines():
  if 'all_gather_test' in line or 'allgather_test' in line:readme.append(line[:250])
print(json.dumps(dict(stage='allgather_tool_inspection',source_root=str(base),matching_files=files[:30],formula_and_count_excerpts=selected[:7],readme_references=readme[:2],
 tools={name:shutil.which(name) for name in ('mpirun','mpicxx','make')})))
'''
argv=['ssh','-T','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10',
      '-i',str(key),'-p','30784','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com','python3 -']
result=subprocess.run(argv,input=code,capture_output=True,text=True,timeout=40)
values=[]
for line in result.stdout.splitlines():
 try:value=json.loads(line)
 except ValueError:continue
 if isinstance(value,dict) and value.get('stage')=='allgather_tool_inspection':values.append(value)
for value in values:print(json.dumps(value),flush=True)
print(json.dumps(dict(stage='allgather_tool_ssh',exit_code=result.returncode,error_excerpt=result.stderr[-1000:] if result.returncode else '')),flush=True)

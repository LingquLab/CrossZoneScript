# Copyright (c) 2026 TileXR Project.
# 仅汇总已完成用例并读取本次生命周期进程的设备日志，不重跑、不清理其他任务。
from remote_preflight import ns,root
from pathlib import Path
import argparse,json,re,shlex,concurrent.futures,hashlib
p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True);args=json.loads(p.parse_args().args_file.read_text())
base='/cache/grouped-validation-d6ed91a6';out=root/'final-evidence';out.mkdir(exist_ok=True)
cases=[]
for path in sorted((root/'case-evidence').glob('*-summary.json')):
 d=json.loads(path.read_text());cases.append({k:d[k] for k in ['case','status','returncode','validated_rounds_per_rank','max_rank_event_us','max_rank_wall_us','steady_event_us','steady_wall_us','failure_excerpt','output_directory'] if k in d})
life=[]
for path in sorted((root/'lifecycle-evidence').glob('*/summary.json')):life.append(json.loads(path.read_text()))
summary={'cases':cases,'lifecycle':life,'profile':json.loads((root/'profile-evidence/summary.json').read_text()) if (root/'profile-evidence/summary.json').exists() else None,'sdk_boundaries':json.loads((root/'sdk-boundary-evidence/summary.json').read_text())}
(out/'summary.json').write_text(json.dumps(summary,indent=2))
if not args.get('remote_only',False):
 exported=dict(summary)
 if exported['profile']:
  exported['profile']=[{k:v for k,v in row.items() if k not in ['stage_latency','clock_wait_end_minus_target']} for row in exported['profile']]
 print(json.dumps(exported),flush=True)
if args.get('inspect_remote',False):
 def query(i):
  code=r'''from pathlib import Path
import json,re,subprocess,hashlib
base=Path('/cache/grouped-validation-d6ed91a6');rows=[];pids=[]
for d in base.glob('results/*lifecycle*'):
 for f in d.glob('rank*.log'):pids+=re.findall(r'LIFECYCLE_PID rank=\d+ pid=(\d+)',f.read_text(errors='replace'))
for pid in pids:
 files=list(Path('/root/ascend/log').glob('**/plog-'+pid+'_*.log'));errors=[]
 for f in files:
  for line in f.read_text(errors='replace').splitlines():
   if '[ERROR]' in line:errors.append(line)
 rows.append({'pid':int(pid),'log_files':len(files),'error_count':len(errors),'ret_minus93_count':sum(bool(re.search(r'ret\(?-93\)?|ret\[-93\]',s)) for s in errors),'error_excerpt':list(dict.fromkeys(re.sub(r'2026-\d\d-\d\d-[\d:. ]+','<time>',s)[:350] for s in errors))[:8]})
processes=subprocess.check_output(['ps','-eo','pid,comm,args'],text=True)
active=[line[:300] for line in processes.splitlines() if re.search(r'\b(alltoall_verify|lifecycle|mpirun|orted)\b',line.split(None,2)[1] if len(line.split(None,2))>1 else '')]
smi=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=30)
identity={}
for d in ['baseline-fixed/off-v2','candidate-fixed/off-v2','candidate-fixed/on-v2','candidate-v3/off-v2','candidate-v3/on-v2']:
 f=base/d/'artifact-sha256.txt'
 if f.exists():identity[d]=f.read_text()
print(json.dumps({'active_test_processes':active,'npu_code':smi.returncode,'npu_process_lines':[s.strip() for s in smi.stdout.splitlines() if 'running processes' in s or ('Process' in s and 'memory' in s)],'rootinfo_sha256':hashlib.sha256(Path('/etc/hccl_rootinfo.json').read_bytes()).hexdigest(),'lifecycle_raw_logs':rows,'artifact_hashes':identity}))
'''
  q=ns['cloud'](i,'python3 -c '+shlex.quote(code),capture_output=True,timeout=100)
  (out/('node%d.out'%i)).write_bytes(q.stdout);(out/('node%d.err'%i)).write_bytes(q.stderr);assert q.returncode==0
  d=json.loads(q.stdout.decode(errors='replace').splitlines()[-1]);d['node']=i
  assert not d['active_test_processes'] and d['npu_code']==0
  return d
 with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(query,range(4)))
 (out/'remote.json').write_text(json.dumps(rows,indent=2))
 compact=[]
 for d in rows:
  e=dict(d);logs=e.pop('lifecycle_raw_logs');artifacts=e.pop('artifact_hashes')
  e['lifecycle_raw_logs']=[{k:v for k,v in row.items() if k!='error_excerpt'} for row in logs]
  e['raw_error_examples']=list(dict.fromkeys(s for row in logs for s in row['error_excerpt']))[:8]
  e['artifact_identity']={k:{'sha256_file_digest':hashlib.sha256(v.encode()).hexdigest(),'lines':len(v.splitlines())} for k,v in artifacts.items()}
  compact.append(e)
 print(json.dumps({'remote':compact}))

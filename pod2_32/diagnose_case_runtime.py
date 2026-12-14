"""只读核对失败时间、NPU 进程归属和本任务的设备错误。"""
import concurrent.futures
import json
from pathlib import Path
import shutil
import subprocess as sp

STAGE = Path('D:/1-code/261209_mega/sentinel32-compare')
CASE = 'pr3-32p-bs64-matrix01-perf-mte'
OPTS = ['-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes', '-o', 'UpdateHostKeys=no', '-o', 'ForwardAgent=no', '-o', 'ConnectTimeout=8']

NODE = r'''import datetime,json,os,pathlib,re,subprocess as sp,time
root=pathlib.Path('/home/cyj/combine32-compare')
case='pr3-32p-bs64-matrix01-perf-mte'
out={'node':node,'checked_at':datetime.datetime.now(datetime.timezone.utc).isoformat()}
out['case_files']=[]
for path in sorted((root/'logs').glob(case+'-node*.log')):
 text=path.read_text(errors='replace')
 selected=[row[:400] for row in text.splitlines() if row.startswith(('Starting ','Finished ')) or any(x in row for x in ('timed out','Terminating process','Sending process','timeout:'))]
 out['case_files'].append(dict(name=path.name,mtime=path.stat().st_mtime,timeline=selected[:8]))
for path in sorted((root/case).glob('node*/run.log')):
 text=path.read_text(errors='replace')
 pids=sorted({int(p) for p in re.findall(r'(?:PID[:=]\s*|Terminating process\s+)(\d+)',text)})
 out.setdefault('run',[]).append(dict(node=path.parent.name,mtime=path.stat().st_mtime,pids=pids,
   last_messages=[r[:350] for r in text.splitlines() if re.search(r'\b(rank|round)\b',r) and not r.lstrip().startswith('File ')][-4:]))
out['device_states']=[]
device_pids=set()
for device in range(8):
 try:
  r=sp.run(['timeout','5','npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=7)
  pids={int(p) for p in re.findall(r'Process id\s*:\s*(\d+)',r.stdout)}
  device_pids.update(pids)
  state='busy' if pids else 'idle' if r.returncode==0 and 'No process in device.' in r.stdout else 'unknown'
 except sp.TimeoutExpired:state='unknown'
 out['device_states'].append(state)
out['device_holders']=[]
out['task_root_processes']=[]
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 pid=int(proc.name)
 try:
  procroot=os.readlink(proc/'root');cwd=os.readlink(proc/'cwd');comm=(proc/'comm').read_text().strip()
  own_root=procroot.startswith('/home/cyj/verified32-sentinel/.image-run.')
  own_cwd=cwd.startswith(str(root)) or cwd.startswith('/home/cyj/verified32-sentinel/.image-run.')
  if pid not in device_pids and not own_root and not own_cwd:continue
  status=(proc/'status').read_text().splitlines()
  fields={r.split(':',1)[0]:r.split(':',1)[1].strip() for r in status if ':' in r}
  item=dict(pid=pid,ppid=fields.get('PPid'),state=fields.get('State'),comm=comm,task_root=own_root,task_cwd=own_cwd)
  if own_root:item['root']=procroot
  if pid in device_pids:out['device_holders'].append(item)
  if own_root:out['task_root_processes'].append(item)
 except (OSError,PermissionError):continue
out['jit_cache']={}
for variant in ('original','sentinel'):
 cache=root/(variant+'-work')/'jit'
 files=[p for p in cache.rglob('*') if p.is_file()] if cache.is_dir() else []
 out['jit_cache'][variant]={'files':len(files),'recent':[dict(name=p.name,bytes=p.stat().st_size,mtime=p.stat().st_mtime) for p in sorted(files,key=lambda p:p.stat().st_mtime,reverse=True)[:5]]}
# 只读本任务目录中的最近设备日志，返回错误类别和短摘录。
logs=[]
for base in (root/'home',pathlib.Path('/home/cyj/verified32-sentinel/home')):
 if base.is_dir():logs.extend(p for p in base.rglob('plog-*.log') if p.is_file())
logs=sorted(set(logs),key=lambda p:p.stat().st_mtime,reverse=True)[:48]
out['recent_plog_errors']=[]
for path in logs:
 with path.open('rb') as stream:
  stream.seek(max(0,path.stat().st_size-131072));lines=stream.read().decode(errors='replace').splitlines()
 errors=[r[:450] for r in lines if '[ERROR]' in r and any(t in r.lower() for t in ('timeout','exception','failed','busy','abort','signal','device error'))]
 if errors:out['recent_plog_errors'].append(dict(name=path.name,mtime=path.stat().st_mtime,errors=errors[:2]))
 if len(out['recent_plog_errors'])==4:break
out['visible_task_mounts']=sum('/home/cyj/verified32-sentinel/.image-run.' in r for r in pathlib.Path('/proc/self/mountinfo').read_text().splitlines())
print(json.dumps(out))
'''


def main():
    compile(NODE, '<node-read-only>', 'exec')
    remote = 'import concurrent.futures as cf,json,subprocess as sp\nopts=' + repr(OPTS) + '\nprogram=' + repr(NODE) + '\n'
    remote += '''def one(node):
 code='node='+str(node)+'\\n'+program
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c "import sys;exec(sys.stdin.read())"'],input=code,capture_output=True,text=True,timeout=150)
 return dict(node=node,exit_code=r.returncode,evidence=json.loads(r.stdout) if r.returncode==0 else {'error':r.stderr[-250:]})
with cf.ThreadPoolExecutor(max_workers=4) as pool:
 for row in pool.map(one,[65,66,67,68]):print(json.dumps(row),flush=True)
'''
    compile(remote, '<bastion-read-only>', 'exec')
    ssh = shutil.which('ssh.exe') or shutil.which('ssh')
    result = sp.run([ssh, '-i', 'C:/Users/c00838614/.ssh/codex_tilexr_ep_demo_ed25519', '-p', '8120', *OPTS, 'root@7.221.134.132', 'python3 -c "import sys;exec(sys.stdin.read())"'], input=remote, capture_output=True, text=True, timeout=175)
    (STAGE/'case-runtime16-diagnostic.log').write_text(result.stdout+'\n'+result.stderr, encoding='utf-8')
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    for row in rows:
        print(json.dumps(row, separators=(',', ':')))
    assert result.returncode == 0 and len(rows) == 4 and all(row['exit_code'] == 0 for row in rows), 'READ_ONLY_NODE_DIAGNOSTIC_FAILED'
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

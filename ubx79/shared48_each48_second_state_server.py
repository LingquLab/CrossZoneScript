"""只读确认第二次中断是否进入建 attempt/占卡阶段，检查相关任务，不发信号。"""
import json,os,pathlib,re,subprocess
root=pathlib.Path('/root/ubx79-shared48-each48-e730d83-tCvcPdMf')
matrix=root/'shared-jetty48-each48-wqe16-across-matrix'
assert json.loads((root/'deployment.json').read_text())['revision']=='e730d837f5d93eb9431901a3469c071ad6ec3921'
out={'read_only':True,'workspace':str(root)}
for name in ['phase-state.json','current-attempt.json','verified-results.json']:
 f=matrix/name;out[name]=json.loads(f.read_text()) if f.exists() else None
case=matrix/'same_zone_across_4p/wqe16/tokens2304'
out['attempts']=[]
for attempt in sorted(case.glob('attempt-*'))[-3:]:
 receipt=attempt/'receipt.json';out['attempts'].append(dict(name=attempt.name,receipt=json.loads(receipt.read_text()) if receipt.exists() else None,timing_files=len(list(attempt.rglob('*.timings.jsonl'))),summary_files=len(list(attempt.rglob('summary.json')))))
def proc_info(pid):
 p=pathlib.Path('/proc',str(pid));fields=(p/'stat').read_text().rsplit(')',1)[1].split()
 return dict(pid=pid,parent=int(fields[1]),state=fields[0],exe=os.readlink(p/'exe'),cwd=os.readlink(p/'cwd'))
out['task_processes']=[]
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 try:
  args=(proc/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
  if any(str(root) in v for v in args):out['task_processes'].append(proc_info(int(proc.name)))
 except (FileNotFoundError,ProcessLookupError,PermissionError):pass
out['devices']=[]
for device in [0,4,8,12]:
 p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=12)
 assert p.returncode==0
 pids=[int(v) for v in re.findall(r'Process id\s*:\s*(\d+)',p.stdout)]
 occupants=[]
 for pid in pids:
  ancestry=[];cursor=pid
  for depth in range(5):
   try:info=proc_info(cursor)
   except (FileNotFoundError,ProcessLookupError,PermissionError):break
   ancestry.append(info)
   if info['parent']<=1 or pathlib.Path(info['exe']).name in ['sshd','systemd']:break
   cursor=info['parent']
  occupants.append(ancestry)
 out['devices'].append(dict(device=device,pids=pids,idle='No process in device' in p.stdout,occupant_ancestry=occupants))
p=subprocess.run(['dmesg','--color=never'],capture_output=True,text=True,timeout=12)
out['kernel_query_exit']=p.returncode
out['target_kernel_kill_lines']=[v[:500] for v in p.stdout.splitlines() if '1168365' in v and any(t in v.lower() for t in ['kill','oom','memory'])][-4:]
assert len(json.dumps(out).encode())<13000
print(json.dumps(out))

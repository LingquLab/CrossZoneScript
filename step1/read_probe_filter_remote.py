import json,pathlib,os,time
root=pathlib.Path('/root/deepep-build-validation/ubx-ep16-combine-bs32-probe-filter-af2a7aa-host81-v1')
r={'root_exists':root.is_dir(),'read_only':True,'device_launch':False}
runs=sorted(root.glob('bs32-probe-filter-gate-*')) if root.is_dir() else []
r['run_count']=len(runs)
if runs:
 run=runs[-1];r['run']=run.name
 p=run/'receipt.json';d=json.loads(p.read_text()) if p.is_file() else {}
 r['receipt']={k:d[k] for k in ('status','phase','error','device_exit_code','pre','post','waiting_before','waited_before','results') if k in d}
 for k in ('correctness_filtered_smoke','correctness_filtered_full'):
  if k in d:r['receipt'][k]=d[k]
 p=run/'active.json'
 if p.is_file():
  a=json.loads(p.read_text());proc=pathlib.Path('/proc')/str(a.get('pgid'))
  r['active']={'label':a.get('label'),'pid_exists':proc.is_dir()}
  try:r['active']['references_root']=str(root).encode() in (proc/'cmdline').read_bytes()
  except OSError:r['active']['references_root']=False
 phase=str(d.get('phase',''))
 if '/' not in phase and chr(92) not in phase:
  log=run/(phase+'.log')
  if log.is_file():
   lines=log.read_text(errors='replace')[-200000:].splitlines()
   errors=[line[:180] for line in lines if any(x in line for x in ('error:','AssertionError','RuntimeError','TypeError','ValueError'))]
   r['first_errors']=errors[:5];r['log_lines']=len(lines)
r['owned_root_processes']=0;r['process_scan_complete']=True
limit=time.monotonic()+4
for proc in pathlib.Path('/proc').iterdir():
 if time.monotonic()>limit:r['process_scan_complete']=False;break
 if not proc.name.isdecimal():continue
 try:cmd=(proc/'cmdline').read_bytes()[:65536]
 except OSError:continue
 if str(root).encode() in cmd:r['owned_root_processes']+=1
print(json.dumps(r,ensure_ascii=True,separators=(',',':')))

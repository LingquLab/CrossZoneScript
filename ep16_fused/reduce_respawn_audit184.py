"""Identify the launcher of recurring reduce workload without mutation."""
import subprocess
from transport import find_ssh
REMOTE=r'''
import json,pathlib,re,subprocess
seen=set();rows=[];devices=[]
for i in range(16):
 q=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=12)
 pids=[int(p) for p in re.findall(r'Process id\s*:\s*(\d+)',q.stdout)]
 devices.append({'device':i,'rc':q.returncode,'pids':pids})
 for pid in pids:
  for depth in range(6):
   if pid in seen or pid<2:break
   seen.add(pid);p=pathlib.Path('/proc')/str(pid)
   try:
    stat=(p/'stat').read_text().split(') ',1)[1].split();comm=(p/'comm').read_text().strip();args=[x.decode(errors='replace') for x in (p/'cmdline').read_bytes().split(b'\0') if x]
    cwd=(p/'cwd').resolve();exe=(p/'exe').resolve()
    row={'pid':pid,'ppid':int(stat[1]),'start':stat[19],'comm':comm,'exe':str(exe),'cwd':str(cwd),'script_names':[pathlib.Path(x).name for x in args if x.endswith(('.py','.sh'))], 'interactive_shell':comm in ('bash','sh','zsh') and not any(x in args for x in ('-c',)) and len(args)==1,'mentions_reduce':any('reduce_test' in x for x in args),'mentions_hccl':any('hccl_test' in x for x in args),'shell_command': '-c' in args,'loop_marker':any(re.search(r'\b(while|for|until)\b',x) for x in args)}
    snippets=[]
    for arg in args:
     if not arg.endswith(('.sh','.py')):continue
     f=pathlib.Path(arg);f=f if f.is_absolute() else cwd/f
     if not f.is_file() or f.stat().st_size>200000:continue
     lines=f.read_text(errors='replace').splitlines()
     selected=[(j,line) for j,line in enumerate(lines) if re.search(r'\b(reduce_test|mpirun|mpiexec|while|until)\b',line)]
     snippets.append({'file':f.name,'sha256':__import__('hashlib').sha256(f.read_bytes()).hexdigest(),'line_count':len(lines),'matches':[{'line':j+1,'text':line[:240] if not re.search(r'password|token|secret|key|curl|wget',line,re.I) else '[redacted]'} for j,line in selected[:6]]})
    if snippets:row['launcher_script_summary']=snippets[:2]
    rows.append(row);pid=row['ppid']
   except (OSError,ValueError,IndexError):break
print(json.dumps({'read_only':True,'devices':devices,'ancestry':rows},separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=REMOTE,capture_output=True,text=True,timeout=120)
if p.returncode:raise RuntimeError(p.stderr[-400:])
print(p.stdout.strip())

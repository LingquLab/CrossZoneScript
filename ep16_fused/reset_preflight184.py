import json,subprocess
from transport import find_ssh
CODE=r'''
import json,subprocess,pathlib
out={'host':'90.90.93.184','read_only':True,'queries':[]}
commands=[['npu-smi','info'],['npu-smi','info','-l'],['npu-smi','set','-h']]
for i in range(8):commands.extend([['npu-smi','info','-t','health','-i',str(i)],['npu-smi','info','-t','proc-mem','-i',str(i)]])
for cmd in commands:
 try:
  p=subprocess.run(cmd,capture_output=True,text=True,timeout=12);out['queries'].append({'command':cmd,'rc':p.returncode,'output':(p.stdout+p.stderr)[-4500:]})
 except subprocess.TimeoutExpired:out['queries'].append({'command':cmd,'timeout':True})
print(json.dumps(out,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=CODE,text=True,capture_output=True,timeout=270)
assert p.returncode==0,p.stderr[-1200:]
print(p.stdout.strip())

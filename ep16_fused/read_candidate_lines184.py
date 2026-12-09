"""Read line tables from text-identical debug object, without recompilation."""
import subprocess
from transport import find_ssh
REMOTE=r'''
import json,pathlib,shutil,subprocess
root=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1/pc-line-map-v3');saved=json.loads((root/'receipt.json').read_text());assert saved['same_text']
obj=root/'kernel.debug.o';r={'device_launch':False,'same_text':True,'lines':[]}
for name in ('llvm-symbolizer','addr2line'):
 tool=shutil.which(name)
 if not tool:continue
 args=[tool,'--obj='+str(obj),'0x7f08','0x7f88','0x7c34','0x4f6c'] if name=='llvm-symbolizer' else [tool,'-f','-i','-e',str(obj),'0x7f08','0x7f88','0x7c34','0x4f6c']
 p=subprocess.run(args,capture_output=True,text=True,timeout=20);r['lines'].append({'tool':name,'rc':p.returncode,'stdout':p.stdout[-6000:],'stderr':p.stderr[-500:]})
for pc in (0x7f08,0x7c34,0x4f6c):
 p=subprocess.run(['/usr/local/Ascend/cann-9.3.0/bin/llvm-objdump','-d','--line-numbers',f'--start-address={pc-24}',f'--stop-address={pc+16}',str(obj)],capture_output=True,text=True,timeout=20)
 r['lines'].append({'pc':hex(pc),'tool':'llvm-objdump','rc':p.returncode,'stdout':p.stdout[-3500:],'stderr':p.stderr[-300:]})
print(json.dumps(r,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=REMOTE,capture_output=True,text=True,timeout=150)
if p.returncode:raise RuntimeError(p.stderr[-500:])
print(p.stdout.strip())

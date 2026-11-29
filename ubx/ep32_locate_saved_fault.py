"""Map the saved scalar-address exception to at most three device instructions."""
import json
import pathlib
import subprocess

from ssh_login import is_selected_green, ssh_options

if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
remote = r'''
import json,pathlib,re,subprocess
root=pathlib.Path('/root/deepep-rdma-3ca6e034ae01')
assert (root/'validation-owner').read_text().startswith('6280c6319e67')
worker=root/'results/dispatch-deepep-rdma-bs32-06-host0/rank0/worker.log'
end=worker.stat().st_mtime; offset=None
for path in sorted(pathlib.Path('/root/ascend/log/debug/plog').glob('plog-*.log')):
 if not end-180<=path.stat().st_mtime<=end+30:continue
 with path.open('rb') as stream:
  stream.seek(max(0,path.stat().st_size-2*1024*1024))
  lines=stream.read().decode(errors='replace').splitlines()
 if not any('fault kernel_name=ubx_dispatch,' in line for line in lines):continue
 for line in lines:
  if 'PrintDavidCoreInfo' not in line or 'The address for scalar' not in line:continue
  match=re.search(r'pc start:\s*(0x[0-9a-f]+), current:\s*(0x[0-9a-f]+)',line)
  if match:offset=int(match.group(2),16)-int(match.group(1),16);break
 if offset is not None:break
assert offset is not None, 'No matching scalar-address exception PC'
elf=root/'build/experiments/ubx_dispatch/ubx_dispatch_ep32.o'
symbols=subprocess.run(['readelf','-sW',str(elf)],capture_output=True,text=True,timeout=15)
assert symbols.returncode==0
entry=None
for line in symbols.stdout.splitlines():
 words=line.split()
 if len(words)>=8 and words[-1]=='ubx_dispatch':entry=int(words[1],16);break
assert entry is not None, 'Kernel entry symbol absent'
cache=(root/'build/CMakeCache.txt').read_text()
compiler=next(line.split('=',1)[1] for line in cache.splitlines() if line.startswith('BISHENG:FILEPATH='))
tool=pathlib.Path(compiler).parent/'llvm-objdump'
result={'offset':hex(offset),'entry':hex(entry),'tool_exists':tool.is_file()}
if tool.is_file():
 dumped=subprocess.run([str(tool),'-d',str(elf)],capture_output=True,text=True,timeout=30)
 (root/'saved-fault-disassembly.txt').write_text(dumped.stdout+'\n'+dumped.stderr)
 result['disassembly_exit']=dumped.returncode
 if dumped.returncode==0:
  rows=[]
  for line in dumped.stdout.splitlines():
   match=re.match(r'\s*([0-9a-f]+):',line)
   if match:rows.append((int(match.group(1),16),line.strip()))
  target=entry+offset
  index=next((i for i,(address,_) in enumerate(rows) if address>=target),None)
  result['target']=hex(target)
  if index is not None:
   definitions={}
   for _,line in reversed(rows[:index]):
    line=' '.join(re.sub(r'^([0-9a-f]+):\s+[0-9a-f]{8}\s+',r'\1: ',line).split())
    parts=line.split(None,2)
    if len(parts)!=3:continue
    opcode=parts[1]
    if opcode.startswith(('ST','B','SET','WAIT','DCCI')):continue
    operands=parts[2].split('[')[0]
    dests=re.findall(r'X\d+',operands)[:2 if opcode.startswith('LDP') else 1]
    for reg in ('X18','X13','X15','X30'):
     if reg in dests and reg not in definitions:definitions[reg]=line[:85]
    if len(definitions)==4:break
   result={'target':hex(target),'definitions':definitions}
print(json.dumps(result,separators=(',',':')))
'''
completed = subprocess.run(['ssh', *ssh_options(), 'root@90.90.93.86', 'python3', '-'],
                           input=remote.encode(), capture_output=True, timeout=75)
pathlib.Path('ep32-saved-3ca6e03-fault-site.log').write_bytes(completed.stdout + completed.stderr)
assert completed.returncode == 0, 'Saved fault mapping failed; no kernel launch attempted'
output = json.dumps(json.loads(completed.stdout), separators=(',', ':'))
assert len(output.encode()) <= 500
print(output)

"""Resolve the saved PC from a text-verified ELF using installed readelf line decoding."""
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
verified=json.loads((root/'fault-lines-result.json').read_text())
assert verified['text_identical'] is True
elf=root/'build/experiments/ubx_dispatch/ubx_dispatch_fault_lines.o'
p=subprocess.run(['readelf','--debug-dump=decodedline',str(elf)],capture_output=True,text=True,timeout=40)
(root/'fault-lines-decoded.txt').write_text(p.stdout+p.stderr)
result={'text_identical':True,'decode_exit':p.returncode}
if p.returncode==0:
 target=0x9b10; nearest=None; locations=[]
 for line in p.stdout.splitlines():
  match=re.match(r'\s*(.+?)\s+(\d+|-)\s+(0x[0-9a-f]+)(?:\s|$)',line)
  if not match or match.group(2)=='-':continue
  address=int(match.group(3),16)
  if address>target:continue
  if nearest is None or address>nearest:nearest=address;locations=[]
  if address==nearest:
   site=pathlib.Path(match.group(1)).name+':'+match.group(2)
   if site not in locations:locations.append(site)
 result['line_address']=hex(nearest) if nearest is not None else None
 result['locations']=locations[:4]
print(json.dumps(result,separators=(',',':')))
'''
completed = subprocess.run(['ssh', *ssh_options(), 'root@90.90.93.86', 'python3', '-'],
                           input=remote.encode(), capture_output=True, timeout=60)
pathlib.Path('ep32-saved-3ca6e03-fault-lines.log').write_bytes(completed.stdout + completed.stderr)
assert completed.returncode == 0, 'Saved DWARF line query failed; no compilation or launch attempted'
output = json.dumps(json.loads(completed.stdout), separators=(',', ':'))
assert len(output.encode()) <= 400
print(output)

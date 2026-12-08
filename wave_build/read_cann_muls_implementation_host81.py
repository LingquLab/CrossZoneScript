"""Read version-matched scalar multiply implementation, no device execution."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
from pathlib import Path
import json,os,time,fnmatch
cann=Path('/usr/local/Ascend/cann-9.3.0')
roots=[cann.resolve()]
root_dirs=[str(p) for p in cann.iterdir() if p.is_dir()][:25]
seen=set();files=[]
visited=set();deadline=time.monotonic()+40
for root in roots:
 if not root.is_dir():continue
 for directory,dirs,names in os.walk(root,followlinks=True):
  real=Path(directory).resolve()
  if real in visited or time.monotonic()>deadline:dirs[:]=[];continue
  visited.add(real)
  for name in names:
   if not any(fnmatch.fnmatch(name,pattern) for pattern in ['*scalar*impl.h','*scalar*intf.h']):continue
   p=Path(directory)/name
   if p.resolve() not in seen:seen.add(p.resolve());files.append(p)
rows=[]
for p in files:
 text=p.read_text(errors='replace').splitlines()
 starts=[i for i,s in enumerate(text) if ('void Muls(' in s or 'void MulsImpl(' in s)]
 if not starts:continue
 # Interface and target dav-3510/310 implementation only; retain path inventory.
 if any(part in str(p) for part in ['dav_c220','dav_c200','dav_c100','dav_m200']):continue
 snippets=[]
 for i in starts[:2]:snippets.append(dict(line=i+1,text='\n'.join(text[max(0,i-2):i+12])))
 rows.append(dict(path=str(p),snippets=snippets))
 if len(rows)>=6:break
print(json.dumps(dict(read_only=True,device_launch=False,files_found=len(files),root_directories=root_dirs[:8],matching_files=[str(p) for p in files][:8],implementations=rows),separators=(',',':')))
'''
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=CODE,capture_output=True,text=True,timeout=120)
assert q.returncode==0,'CANN scalar multiply implementation query failed'
d=json.loads(q.stdout)
text=json.dumps(d,separators=(',',':'))
while len(text.encode())>18000 and d['implementations']:
 d['implementations'].pop();text=json.dumps(d,separators=(',',':'))
assert len(text.encode())<18000
print(text)

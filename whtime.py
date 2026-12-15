from whpilot import w,whfast,instrument
import json,re,time
from pathlib import Path
d=Path.cwd()/'runs/whcl5-order/1/execution'
log=(d/'stdout.log').read_text(errors='replace')
for tag in re.findall(r'^order (host-[0-9a-f]{8})$',log,re.M):
    for f in (w.r.parent/tag).glob('failure*'):
        errors=f.read_text(errors='replace')
        print('compile',re.findall(r'(?:fatal )?error: [^\n]{1,160}',errors)[:4], 'missing',re.findall(r'undefined reference to .([A-Za-z0-9_:]+)',errors)[:4])
def profile(*args):
    s=instrument(*args)
    start=s.index('remote=common')
    for i,marker in enumerate(('prefix=root/','env_path=folder/','args=[','with log.open("wb") as f:')):
        pos=s.index(marker,start)
        s=s[:pos]+'import time\nprint(json.dumps(dict(stage="mark'+str(i)+'",stamp=time.monotonic())),flush=True)\n'+s[pos:]
    return s
whfast.transform=profile
print('timing',w.cache.name,flush=True)
whfast.run(w,'host-2f9260aaFinal',w.base,7)
for f in w.cache.glob('*.log'):
    stamps=[]
    for line in f.read_text(errors='replace').splitlines():
        if line.startswith('{'):
            row=json.loads(line)
            if row.get('stage')=='controller':print(row)
            if 'stamp' in row:stamps.append(row['stamp'])
    print('setup intervals', [round(b-a,3) for a,b in zip(stamps,stamps[1:])])

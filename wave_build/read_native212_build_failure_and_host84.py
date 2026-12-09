"""Read the real native build errors and current .84 availability only."""
import concurrent.futures,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
BUILD=r'''
import json,re
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-p2p3-native212-host184-bs256-v1/p2-build')
p=json.loads((root/'prepare-receipt.json').read_text())
log=root/'native-wheel.log';lines=log.read_text(errors='replace').splitlines()
# Prefer compiler/linker diagnostics over optional CMake feature probes and pip wrappers.
strong=[i for i,s in enumerate(lines) if any(x in s for x in ['fatal error:',' error:','undefined reference','CMake Error','ninja: build stopped','FAILED:']) and 'subprocess-exited-with-error' not in s]
excerpts=[]
for i in strong[:4]:
 excerpts.append(dict(line=i+1,text='\n'.join(s[:300] for s in lines[max(0,i-1):min(len(lines),i+2)])))
r=dict(host='90.90.93.184',read_only=True,device_launch=False,build={k:p.get(k) for k in ['status','phase','revision','error_type']},checks=p.get('checks'),log_bytes=log.stat().st_size,diagnostics=excerpts,tail=[s[:220] for s in lines[-8:]])
text=json.dumps(r,separators=(',',':'));assert len(text.encode())<=3000;print(text)
'''
CAPACITY=r'''
import json,subprocess
q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps({'version':1,'defaults':{'devices':list(range(16))},'environments':[{'name':'90.90.93.84','ssh':'local'}]}),capture_output=True,text=True,timeout=45)
assert q.returncode in (0,1,3)
r=json.loads(q.stdout)['environments'][0]
q=subprocess.run(['/root/miniforge3/envs/py311_luya/bin/python','-c','import json,torch;print(json.dumps(dict(torch=str(torch.__version__))))'],capture_output=True,text=True,timeout=30)
print(json.dumps(dict(host='90.90.93.84',read_only=True,device_launch=False,occupancy=r['status'],busy_or_unknown=[x['id'] for x in r['devices'] if x['state']!='idle'],framework=json.loads(q.stdout) if q.returncode==0 else None),separators=(',',':')))
'''
def read(item):
 host,code=item;q=subprocess.run([*find_ssh(host),'python3 -'],input='CHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+code,capture_output=True,text=True,timeout=120)
 Path('native-failure-'+host+'.stdout.log').write_text(q.stdout);Path('native-failure-'+host+'.stderr.log').write_text(q.stderr)
 assert q.returncode==0,'Read-only build/capacity diagnosis failed'
 return json.loads(q.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(read,[('90.90.93.184',BUILD),('90.90.93.84',CAPACITY)]))
text=json.dumps(dict(read_only=True,device_launch=False,test_reexecuted=False,results=rows),separators=(',',':'));assert len(text.encode())<=4096
print(text)

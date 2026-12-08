"""Read-only dynamic symbol evidence for the installed Wave library."""
import concurrent.futures,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
from pathlib import Path
import hashlib,json,subprocess
root=Path(ROOT);runtime=root/'wave-runtime'
# Find exactly the library bundled into this task's installed package.
libs=list((runtime/'lib/python3.11/site-packages/deep_ep/.libs').glob('libshmem.so'))
assert len(libs)==1
lib=libs[0];q=subprocess.run(['nm','-D','--defined-only',str(lib)],capture_output=True,text=True,timeout=15);assert q.returncode==0
names=[row.split()[-1] for row in q.stdout.splitlines() if row.split()]
selected=[n for n in names if any(t in n for t in ['set_qp','peer_qp','qp_masks','shared_jetty'])]
print(json.dumps(dict(root=str(root),library=str(lib),sha256=hashlib.sha256(lib.read_bytes()).hexdigest(),sparse_api_exported='aclshmemx_set_udma_peer_qp_masks' in names,selected_exports=selected[:20],read_only=True,device_launch=False),separators=(',',':')))
'''
def read(pair):
 host,bs=pair;root='/root/deepep-build-validation/ep16-five-bench-f2d2240-host'+host.rsplit('.',1)[1]+'-bs'+str(bs)+'-v1'
 q=subprocess.run([*find_ssh(host),'python3 -'],input='ROOT='+repr(root)+'\n'+CODE,capture_output=True,text=True,timeout=60)
 assert q.returncode==0,'Dynamic symbol query failed'
 return dict(host=host,**json.loads(q.stdout))
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:rows=list(pool.map(read,[('90.90.93.81',128),('90.90.93.79',256),('90.90.93.188',512)]))
print(json.dumps(dict(read_only=True,device_launch=False,environments=rows),separators=(',',':')))

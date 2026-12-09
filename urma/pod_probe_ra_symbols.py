"""只读核对测试进程libra选择及必需符号，不调用通信或NPU初始化接口。"""
import argparse
import concurrent.futures
import json
from pathlib import Path

from pod_transport import PodTransport

PROBE=r'''
import ctypes,json,pathlib,subprocess
symbols=['RaCtxQpBind','ra_ctx_qp_bind','RaCtxQpUnbind','ra_ctx_qp_unbind']
report={'npu_initialized':False}
try:
 lib=ctypes.CDLL('libra.so');report['default_load']=True
 report['default_symbols']={s:hasattr(lib,s) for s in symbols}
 report['mapped_ra_paths']=sorted({line.split()[-1] for line in pathlib.Path('/proc/self/maps').read_text().splitlines() if '/libra.so' in line})
except OSError as exc:report.update(default_load=False,error=str(exc)[:220])
candidates=set()
for directory in ('/usr/lib64','/usr/local/Ascend/driver/lib64/common','/usr/local/Ascend/driver/lib64/driver','/usr/local/Ascend/cann-9.3.0/lib64','/usr/local/Ascend/cann-9.3.0/aarch64-linux/lib64','/usr/local/Ascend/cann-9.3.0/aarch64-linux/lib64/hccl','/usr/local/Ascend/cann-9.2.1/aarch64-linux/lib64'):
 for p in pathlib.Path(directory).glob('libra.so*'):
  if p.is_file():candidates.add(str(p.resolve()))
rows=[]
for path in sorted(candidates)[:16]:
 p=subprocess.run(['readelf','--dyn-syms','--wide',path],capture_output=True,text=True,timeout=10)
 names={line.split()[-1].split('@')[0] for line in p.stdout.splitlines() if line.split() and ' UND ' not in line}
 rows.append({'path':path,'readelf_exit':p.returncode,'symbols':{s:s in names for s in symbols}})
report['candidates']=rows
print(json.dumps(report))
'''
REMOTE=r'''
import pathlib,subprocess,json
root=pathlib.Path('/opt/tilexr-comm-nightly-86d5/suites/589a3af5ca92')
p=subprocess.run(['bash','-c','source "$1"; exec python3 -','probe',str(root/'env.sh')],input=PROBE,capture_output=True,text=True,timeout=45)
r={'node':NODE,'probe_exit':p.returncode,'npu_test_run':False}
if p.returncode==0:r['probe']=json.loads(p.stdout)
else:r['error_type']='PROBE_FAILED'
print(json.dumps(r))
'''

def main(args):
    work=Path.cwd()/'ra-symbol-diagnostic';transport=PodTransport(args,work)
    def read(node):return transport.call(node,'NODE='+repr(node)+'\nPROBE='+repr(PROBE)+'\n'+REMOTE,55,'symbols')
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(read,range(8)))
    (work/'summary.json').write_text(json.dumps(rows,indent=2))
    print(json.dumps({'scope':'CPU dynamic-loader and static-symbol checks only','nodes':rows}))
    return 0 if all(r.get('probe_exit')==0 for r in rows) else 2

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))))

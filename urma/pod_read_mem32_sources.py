"""只读比较候选和旧基线的源码哈希及换行；不返回源码，不编译或启动NPU。"""
import argparse
import json
from pathlib import Path
from pod_transport import PodTransport

REMOTE=r'''
import hashlib,json,pathlib
base=pathlib.Path('/opt/tilexr-comm-nightly-86d5');name='suites/589a3af5ca92/source/tools/urma_coalesce_bench'
rows=[]
for label,root in [('baseline',base/name),('candidate',base/'mem32-canary'/name)]:
 for name in ('host/plan.cpp','host/main.cpp','device/bench.cpp'):
  p=root/name
  if not p.is_file():rows.append(dict(label=label,file=name,exists=False));continue
  data=p.read_bytes();normal=data.replace(b'\r\n',b'\n')
  rows.append(dict(label=label,file=name,bytes=len(data),sha256=hashlib.sha256(data).hexdigest(),
                   lf_sha256=hashlib.sha256(normal).hexdigest(),crlf=data.count(b'\r\n'),
                   has_8_worker_rule=b'c.allTraffic ? kNode' in data,
                   has_memory_loop=b'for (uint32_t i = 0; i < q.memCount;' in data))
print(json.dumps(dict(scope='read-only source identity and line endings',npu_test_run=False,files=rows)))
'''


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
    row=PodTransport(args,Path.cwd()/'mem32-source-evidence').call(0,REMOTE,40,'source-identity')
    print(json.dumps(row))

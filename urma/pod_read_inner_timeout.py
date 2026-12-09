"""核对已保存首项退出码与内部15秒等待上限；不重放测试。"""
import argparse
import concurrent.futures
import json
from pathlib import Path
from pod_transport import PodTransport

REMOTE=r'''
import json,pathlib,re
root=pathlib.Path('/opt/tilexr-comm-nightly-86d5/suites/589a3af5ca92')
base=root/'results/watch/pod94-short-20261209T063846Z-d'
rows=[]
for attempt in ('case0001-base','case0002-base'):
 batch=base/attempt/'batches/qp8_8';row={'attempt':attempt}
 p=batch/('node'+str(NODE)+'.json');row['batch']=json.loads(p.read_text()) if p.is_file() else None
 log=batch/('rank'+str(NODE*8)+'.log')
 if log.is_file():
  lines=log.read_text(errors='replace').splitlines()
  row['log']={'bytes':log.stat().st_size,'case_begins':sum(s.startswith('URMA_CASE_BEGIN ') for s in lines),'errors':[s[:240] for s in lines if re.search(r'ERROR|FAIL |timeout|timed out|Timeout',s)][:6]}
 rows.append(row)
print(json.dumps({'node':NODE,'saved_attempts':rows,'npu_test_run':False}))
'''

def main(args):
    work=Path.cwd()/'inner-timeout-diagnostic';transport=PodTransport(args,work)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        rows=list(pool.map(lambda node:transport.call(node,'NODE='+repr(node)+'\n'+REMOTE,30,'saved-batch'),range(8)))
    (work/'summary.json').write_text(json.dumps(rows,indent=2));print(json.dumps({'nodes':rows}))
    return 0

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))))

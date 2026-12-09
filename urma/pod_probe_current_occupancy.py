"""只读查询同组NPU当前占用和进程归属线索，不停止进程或启动用例。"""
import argparse
import concurrent.futures
import json
from pathlib import Path
from pod_transport import PodTransport

REMOTE=r'''
import concurrent.futures,json,pathlib,re,subprocess
root=pathlib.Path('/opt/tilexr-comm-nightly-86d5')
run='pod94-short-20261209T062850Z-d'
def probe(device):
 p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=12)
 match=re.search(r'NPU ID\s*:\s*(\d+)',p.stdout);pids=[int(x) for x in re.findall(r'Process id:\s*(\d+)',p.stdout)]
 valid=p.returncode==0 and match and int(match.group(1))==device and bool(pids or 'No process in device.' in p.stdout)
 rows=[]
 for pid in pids:
  path=pathlib.Path('/proc',str(pid));item={'pid':pid,'exists':path.exists()}
  try:
   args=(path/'cmdline').read_bytes().split(b'\0');env=(path/'environ').read_bytes().split(b'\0')
   item.update(program=pathlib.Path(args[0].decode(errors='replace')).name if args else '',
               task_tag=('TILEXR_TEST_RUN_ID='+run).encode() in env,
               test_path=any(str(root).encode() in a for a in args))
  except OSError:item['metadata_read']='UNAVAILABLE'
  rows.append(item)
 return {'device':device,'state':('busy' if pids else 'idle') if valid else 'unknown','probe_exit':p.returncode,'processes':rows}
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:devices=list(pool.map(probe,range(8)))
print(json.dumps({'node':NODE,'status':'OBSERVED','devices':devices,'npu_test_run':False}))
'''

def main(args):
    work=Path.cwd()/'current-occupancy-diagnostic';transport=PodTransport(args,work)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        rows=list(pool.map(lambda node:transport.call(node,'NODE='+repr(node)+'\n'+REMOTE,30,'process-occupancy'),range(8)))
    report=dict(scope='read-only current occupancy; no inference about past ownership',nodes=rows)
    (work/'summary.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
    return 0

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))))

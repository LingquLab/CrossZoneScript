"""Build the two new small-bs-opt revisions without allocating NPU resources."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'hybrid_bench'))
import prepare as builder
import prepare_archive as archives

ROOT='/workspace/small-bs-opt-e5b6781b-node0'
REVISIONS=[('startup','0fd0efd747076001daa28d2f18e06c4a1af2224c')]
SOURCES=[
 ('startup','WUHUastronaut/DeepGEMM-Ascend-public','0fd0efd747076001daa28d2f18e06c4a1af2224c','17efcfe03db78c8170792bbf174c9cff2d082bb27e33651cd3bc95523fce7f37'),
 ('deep-jit','deepseek-ai/DeepJIT','18fe520b0473fc45d32d2f0e86923da707de19ab','14de8ba4b2628b08ebd95a63f85b9d8c096d7b8745646f7d0de72d0690584804'),
 ('magic_enum','Neargye/magic_enum','b233b96e49d371bad00300f59b5ba581100b8745','b074fa5fb039f81d793f95cbdd564482f6c2062b88517efc578763ace2f00abb'),
]

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
 args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
 assert 'root='+builder.ROOT in builder.BUILD
 archives.CACHE=Path.cwd()/'startup-opt-verified-archives';archives.CACHE.mkdir(exist_ok=True)
 report={'phase':'STARTUP_OPT_CPU_PREPARE','npu_started':False,'builds':[],
         'download_host':'codeload.github.com','download_tls_verify':False,'archive_sha256_verified':True}
 dest=Path.cwd()/'startup-opt-prepare-report.json'
 try:
  with ThreadPoolExecutor(max_workers=4) as pool:paths=dict(pool.map(archives.download,SOURCES))
  def build(item):
   label,sha=item;bundle,digest=archives.bundle(label,paths)
   row=builder.stage_and_build(args,bundle,digest,ROOT+'/'+label+'-'+sha[:7],sha)
   row['label']=label
   return row
  with ThreadPoolExecutor(max_workers=2) as pool:
   futures={pool.submit(build,item):item[0] for item in REVISIONS}
   for future in as_completed(futures):
    label=futures[future]
    try:report['builds'].append(future.result())
    except (SystemExit,Exception) as e:
     message=str(e)
     report.setdefault('errors',[]).append({'label':label,'error_type':type(e).__name__,
                'diagnostic':message[:1300] if message.startswith('source verified at ') else 'INSPECT_SAVED_LOGS'})
    dest.write_text(json.dumps(report))
  report['ready']=len(report['builds'])==1 and not report.get('errors')
 except (SystemExit,Exception) as e:report.update(ready=False,error_type=type(e).__name__)
 dest.write_text(json.dumps(report));print(json.dumps(report,separators=(',',':')))
 if not report['ready']:raise SystemExit(1)

if __name__=='__main__':main()

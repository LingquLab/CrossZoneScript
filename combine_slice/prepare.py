"""Build the fixed prefix-slice candidate without allocating NPU resources."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'hybrid_bench'))
import prepare as builder
import prepare_archive as archives

ROOT='/dev/shm/combine-slice-e5b6781b-node0'
REVISIONS=[('candidate','7f679f38de4cbb7f2774c2691cf7211c8aa26e98')]
SOURCES=[
 ('candidate','WUHUastronaut/DeepGEMM-Ascend-public','7f679f38de4cbb7f2774c2691cf7211c8aa26e98','e84caf5973bf0033c83bf873a042f96502da91aae7463619948f1db83c4b6513'),
 ('deep-jit','deepseek-ai/DeepJIT','18fe520b0473fc45d32d2f0e86923da707de19ab','14de8ba4b2628b08ebd95a63f85b9d8c096d7b8745646f7d0de72d0690584804'),
 ('magic_enum','Neargye/magic_enum','b233b96e49d371bad00300f59b5ba581100b8745','b074fa5fb039f81d793f95cbdd564482f6c2062b88517efc578763ace2f00abb'),
]

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
 args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
 assert 'root='+builder.ROOT in builder.BUILD
 assert builder.BUILD.count('cd "$root/src"')==1
 builder.BUILD=builder.BUILD.replace('cd "$root/src"','cd "$root/src"\nmkdir -p "$root/tmp"\nexport TMPDIR="$root/tmp" TMP="$root/tmp" TEMP="$root/tmp" EP64_PYTHON=/usr/local/python3.12.13/bin/python3 PYTHONDONTWRITEBYTECODE=1')
 builder.BUILD=builder.BUILD.replace('import deep_gemm, torch, torch_npu','import torch, torch_npu, deep_gemm')
 assert builder.BUILD.count('print(torch.__version__,torch_npu.__version__)')==1
 builder.BUILD=builder.BUILD.replace('print(torch.__version__,torch_npu.__version__)','print("IMPORT_VALIDATED",torch.__version__,torch_npu.__version__,flush=True)')
 assert builder.BUILD.count('command -v "$py" >"$root/python.txt"')==1
 builder.BUILD=builder.BUILD.replace('command -v "$py" >"$root/python.txt"','if ! grep -q "^IMPORT_VALIDATED " "$root/import.log"; then echo EXTENSION_IMPORT_NOT_COMPLETED; exit 0; fi\ncommand -v "$py" >"$root/python.txt"')

 archives.CACHE=Path.cwd()/'combine-slice-verified-archives';archives.CACHE.mkdir(exist_ok=True)
 report={'phase':'COMBINE_SLICE_CPU_PREPARE','npu_started':False,'builds':[],
         'download_host':'codeload.github.com','download_tls_verify':False,'archive_sha256_verified':True}
 dest=Path.cwd()/'combine-slice-prepare-report.json'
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

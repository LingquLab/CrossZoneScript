"""为共核比例扫描生成受校验的原始数据归档计划并打包节点结果。"""
import hashlib
import io
import json
from pathlib import Path
import re
import tarfile

BASE=Path('/opt/tilexr-comm-nightly-86d5')
HOME=BASE/'shared-core-scan'
SUITE=BASE/'shared-core-canary/suites/589a3af5ca92'
SPLIT=BASE/'mem32-bulk/state/dispatch-nightly-pod94-mem32-bulk-20261209T111649Z-d73f95/summary.json'

def sha(path):
 h=hashlib.sha256()
 with Path(path).open('rb') as f:
  for b in iter(lambda:f.read(1<<20),b''):h.update(b)
 return h.hexdigest()

def export_plan(run_id,deployment):
 assert re.fullmatch(r'pod94-shared-scan-[A-Za-z0-9-]{1,48}',run_id)
 root=HOME/'state'/('dispatch-nightly-'+run_id);assert not (root/'active.lock').exists()
 summary=json.loads((root/'summary.json').read_text())
 assert summary['run_id']==run_id and summary['deployment_id']==deployment and summary['status']=='PASS'
 assert summary['cases_passed']==108 and summary['cases_failed']==0 and summary['cases_pending']==0
 clean=summary.get('cleanup',[]);assert len(clean)==8 and all(n.get('status')=='PASS' and n.get('owned_remaining')==0 for n in clean)
 manifest=json.loads((HOME/'MANIFEST.json').read_text());assert manifest['deployment_id']==deployment
 split=json.loads(SPLIT.read_text());assert split['status']=='PASS' and split['cases_passed']==312
 records=[];required={str(n):set() for n in range(8)}
 for name,item in summary['cases'].items():
  assert item['status']=='PASS' and item['measured_run_id']==run_id and item['measured_deployment_id']==deployment
  split_item=split['cases'][name];assert split_item['status']=='PASS'
  record=dict(item,name=name,suite='dispatch',source_revision=summary['revision'],implementation='shared-urma-mem-ring8',
              split_metrics=split_item['metrics'],split_measured_run_id=split_item['measured_run_id'],split_deployment_id=split_item['measured_deployment_id'])
  records.append(record)
  for node,folder in item['logs'].items():
   p=Path(folder);relative=p.relative_to(SUITE/'results/watch'/run_id)
   assert len(relative.parts)==1 and re.fullmatch(r'batch[0-9]{4}-[a-z0-9]+',relative.name)
   required[node].add(p.relative_to(BASE).as_posix())
 return dict(status='PASS',run_id=run_id,deployment_id=deployment,cases=records,
  baseline_revision=manifest['canary_deployment_id'],source_tree_sha256=manifest['source_tree_sha256'],
  overlay_files_sha256=manifest['overlay_files_sha256'],artifacts=manifest['artifacts'],
  required={n:sorted(v) for n,v in required.items()},input_summary_sha256=sha(root/'summary.json'),
  input_manifest_sha256=sha(HOME/'MANIFEST.json'),split_summary_sha256=sha(SPLIT),
  batches=summary.get('attempts',[]),npu_test_run=False)

def package_node(node,run_id,required):
 assert node in range(8) and required
 destination=BASE/'exports'/run_id;destination.mkdir(parents=True,exist_ok=True)
 archive=destination/('node'+str(node)+'.tar.gz');receipt=destination/('node'+str(node)+'.json')
 if receipt.is_file():
  saved=json.loads(receipt.read_text());assert saved['run_id']==run_id and saved['required']==required
  assert archive.stat().st_size==saved['archive_bytes'] and sha(archive)==saved['archive_sha256'];return saved
 files=set()
 for folder in required:
  p=BASE/folder;assert p.is_dir() and p.resolve().is_relative_to(SUITE.resolve())
  for rank in range(node*8,(node+1)*8):
   logs=list(p.rglob('rank'+str(rank)+'.log'));assert len(logs)==1 and logs[0].stat().st_size>0
  files.update(x for x in p.rglob('*') if x.is_file() and x.suffix in ('.json','.log','.csv','.tsv','.txt'))
 if node==0:
  files.update(HOME/'state'/('dispatch-nightly-'+run_id)/n for n in ('summary.json','results.csv','failures.json'))
 assert files and len(files)<20000
 entries=[];tmp=archive.with_suffix('.gz.part')
 with tarfile.open(tmp,'w:gz',compresslevel=3) as tar:
  for p in sorted(files):
   assert not p.is_symlink() and p.resolve().is_relative_to(BASE.resolve())
   content=p.read_bytes();info=tarfile.TarInfo('node'+str(node)+'/'+p.relative_to(BASE).as_posix());info.size=len(content);info.mode=0o600
   tar.addfile(info,io.BytesIO(content));entries.append(dict(path=info.name,bytes=len(content),sha256=hashlib.sha256(content).hexdigest()))
  content=json.dumps(dict(node=node,run_id=run_id,required=required,files=entries),indent=2).encode();info=tarfile.TarInfo('node'+str(node)+'/RAW_MANIFEST.json');info.size=len(content);info.mode=0o600;tar.addfile(info,io.BytesIO(content))
 tmp.replace(archive)
 result=dict(status='PACKAGED',node=node,run_id=run_id,required=required,archive=str(archive),archive_bytes=archive.stat().st_size,archive_sha256=sha(archive),raw_bytes=sum(x['bytes'] for x in entries),file_count=len(entries),npu_test_run=False)
 receipt.write_text(json.dumps(result,indent=2));return result

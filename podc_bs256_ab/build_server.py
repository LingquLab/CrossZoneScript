"""Prepare pinned A/B sources and kernels on CPU; never patch business source."""
from pathlib import Path
import hashlib,json,shutil,tarfile,time
from offline_cache import prepare
ROOT=Path(__file__).parent
OLD=Path('/home/hzy/test-runs/pr43-fast-start-ec797c0-compilefix-64p-20261213/faststart')
CANN=Path('/usr/local/Ascend/cann-9.3.0.P257')
COMMITS={'a':'6ed077d7fc75c46ca328fd1b08f9997caa4ca719','b':'2141ad22746e8f73b91269f172560acaf24e73aa'}
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def main():
 records=[];old_manifest=json.loads((OLD/'snapshot/source-manifest.json').read_text());old_ready=json.loads((OLD/'jit/prepared.json').read_text())
 previous_profiles=[]
 for p in (OLD.parent/'results').glob('*/rank0000.json'):
  r=json.loads(p.read_text())
  if r.get('mode')=='profile' and r.get('pass_'):previous_profiles.append(dict(run_id=p.parent.name,commit=r.get('commit'),bs=r.get('bs')))
 for branch,commit in COMMITS.items():
  task=ROOT/branch;task.mkdir(exist_ok=True);began=time.monotonic();row=dict(branch=branch,commit=commit,pass_=False,source_modified=False,npu_initialized=False,stage='extract_pinned_source')
  try:
   snapshot=task/'snapshot'
   if not snapshot.exists():
    snapshot.mkdir()
    with tarfile.open(task/'source.tar.gz') as archive:archive.extractall(snapshot,filter='data')
   manifest=json.loads((snapshot/'source-manifest.json').read_text());assert manifest['commit']==commit
   for path,digest in manifest['files'].items():assert sha(snapshot/path)==digest,path
   differences=sorted(path for path in set(old_manifest['files'])|set(manifest['files']) if old_manifest['files'].get(path)!=manifest['files'].get(path))
   assert differences==([] if branch=='a' else ['deep_gemm/include/deep_gemm/mega_moe.hpp']),differences
   row.update(source_equivalent_to_old_compile_fix=not differences,differing_files_vs_old_compile_fix=differences)
   native=next((OLD/'snapshot/deep_gemm').glob('_C*.so'));assert sha(native)==old_ready['extension_sha256']
   shutil.copyfile(native,snapshot/'deep_gemm'/native.name)
   row.update(stage='offline_device_compile',host_extension_reused=True,native_sha256=sha(native),old_native_source_commit='ec797c034b195a4b9a4f25498a5960673fb6ca73',host_build_inputs_equal=True)
   ready=prepare(task,CANN);row['prepared_cache']=ready
   for path,digest in manifest['files'].items():assert sha(snapshot/path)==digest,'Source changed: '+path
   archive_path=ROOT/(branch+'-prepared.tar.gz')
   with tarfile.open(archive_path,'w:gz',compresslevel=2) as archive:
    archive.add(snapshot,arcname=branch+'/snapshot')
    archive.add(task/'jit',arcname=branch+'/jit',filter=lambda info:None if '/offline-' in info.name else info)
   row.update(stage='offline_prepared',pass_=True,archive=str(archive_path),archive_sha256=sha(archive_path),archive_bytes=archive_path.stat().st_size)
  except Exception as exc:
   row.update(error_type=type(exc).__name__,error=str(exc)[-1400:])
   row['errors']=[line[:850] for p in [task/'workspace-build.log',task/'native-cache-key-build.log',*sorted((task/'jit').glob('offline-*/build.log'))] if p.is_file() for line in p.read_text(errors='replace').splitlines() if 'error:' in line][:6]
  row['seconds']=round(time.monotonic()-began,3);(task/'prepare-result.json').write_text(json.dumps(row,indent=2));records.append(row)
  if not row['pass_']:break
 result=dict(stage='bs256_ab_offline_preparation',pass_=len(records)==2 and all(r['pass_'] for r in records),branches=records,previous_old_snapshot_timer_on_runs=previous_profiles,npu_operator_launched=False,occupancy_checked=False,business_source_modified=False)
 (ROOT/'prepare-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
if __name__=='__main__':main()

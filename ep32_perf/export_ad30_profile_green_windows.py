"""Copy raw profiling only within green; return transfer verification metadata."""
import hashlib,json,pathlib,runpy,subprocess,tarfile,uuid,datetime,os
REMOTE=r'''
import pathlib,json,hashlib,tarfile,uuid,datetime,os
source=pathlib.Path('/root/tilexr-build-validation/quant-mte-ad30f3c4f90b-native-peer-v1/profile-pipe-once-v1')
parent=source.parent
assert json.loads((source/'result.json').read_text())['profiled_correctness_passed'] is True
assert json.loads((parent/'result.json').read_text())['sha']=='ad30f3c4f90b6de9de4537f13d9fff836d19e2f5'
def digest(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for block in iter(lambda:f.read(1048576),b''):h.update(block)
 return h.hexdigest()
files=[];dirs=[]
for directory,children,names in os.walk(source,followlinks=False):
 d=pathlib.Path(directory)
 assert not any((d/x).is_symlink() for x in children),'Unexpected linked directory'
 rel=d.relative_to(source)
 if rel.parts:dirs.append(rel.as_posix())
 for name in names:
  p=d/name
  assert p.is_file() and p.resolve().is_relative_to(source.resolve()),'Unexpected nonlocal file'
  files.append((p,(p.relative_to(source)).as_posix()))
for name in ['result.json','source-delta-manifest.json','loaded-libraries.log']:
 p=parent/name;assert p.is_file();files.append((p,'baseline-evidence/'+name))
dirs.append('baseline-evidence')
records=[{'path':rel,'bytes':p.stat().st_size,'sha256':digest(p)} for p,rel in sorted(files,key=lambda x:x[1])]
assert len({x['path'].lower() for x in records})==len(records),'Windows name collision'
manifest={'schema':1,'source_host':'90.90.93.81','source_directory':str(source),'sha':'ad30f3c4f90b6de9de4537f13d9fff836d19e2f5','created_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'files':records,'payload_file_count':len(records),'payload_bytes':sum(x['bytes'] for x in records)}
encoded=json.dumps(manifest,ensure_ascii=False,indent=2).encode('utf-8')
archive=parent/('green-export-ad30-profile-'+uuid.uuid4().hex[:12]+'.tar.gz')
with tarfile.open(archive,'w:gz',dereference=True) as tar:
 for rel in sorted(set(dirs)):
  item=tarfile.TarInfo(rel);item.type=tarfile.DIRTYPE;item.mode=0o755;tar.addfile(item)
 for p,rel in files:tar.add(p,arcname=rel,recursive=False)
 import io
 item=tarfile.TarInfo('export-manifest.json');item.size=len(encoded);item.mode=0o644;tar.addfile(item,io.BytesIO(encoded))
for (p,rel),record in zip(sorted(files,key=lambda x:x[1]),records):
 assert p.stat().st_size==record['bytes'] and digest(p)==record['sha256'],'Source changed while packing'
print(json.dumps({'archive':str(archive),'archive_bytes':archive.stat().st_size,'archive_sha256':digest(archive),'payload_file_count':len(records),'payload_bytes':manifest['payload_bytes'],'manifest_sha256':hashlib.sha256(encoded).hexdigest()}))
'''
def digest(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for block in iter(lambda:f.read(1048576),b''):h.update(block)
 return h.hexdigest()
def main():
 destination=pathlib.Path('D:/work/UBX攻关/new/int-test')
 before={'exists':destination.exists(),'is_directory':destination.is_dir() if destination.exists() else None}
 assert not destination.exists() or destination.is_dir()
 destination.mkdir(parents=True,exist_ok=True)
 name='quant-mte-ad30-profile'
 target=destination/name
 if target.exists():target=destination/(name+'-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6])
 assert not target.exists()
 helper=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 pre=list(helper['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 p=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -'],input=REMOTE,capture_output=True,text=True,timeout=240)
 pathlib.Path('ad30-export-pack.transport.log').write_text(p.stdout+p.stderr)
 assert p.returncode==0,'Pack failed; inspect saved green transport log'
 packed=json.loads(p.stdout)
 archive=pathlib.Path('ad30-profile-transfer-'+uuid.uuid4().hex[:12]+'.tar.gz').resolve()
 with archive.open('wb') as f:
  p=subprocess.run(pre+['root@90.90.93.81','cat '+packed['archive']],stdout=f,stderr=subprocess.PIPE,timeout=240)
 assert p.returncode==0,'Archive transfer failed'
 assert archive.stat().st_size==packed['archive_bytes'] and digest(archive)==packed['archive_sha256'],'Archive source/target checksum mismatch'
 target.mkdir()
 # Use extended Windows paths for deep profiler directory names.
 actual=pathlib.Path('\\\\?\\'+str(target.resolve())) if os.name=='nt' else target
 with tarfile.open(archive,'r:gz') as tar:
  members=tar.getmembers()
  for member in members:
   rel=pathlib.PurePosixPath(member.name)
   assert not rel.is_absolute() and '..' not in rel.parts
   assert member.isfile() or member.isdir(),'Unexpected archive member type'
  tar.extractall(actual,filter='data')
 manifest_path=actual/'export-manifest.json'
 assert digest(manifest_path)==packed['manifest_sha256']
 manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
 expected=set()
 for item in manifest['files']:
  p=actual/pathlib.PurePosixPath(item['path']);expected.add(item['path'])
  assert p.is_file() and p.stat().st_size==item['bytes'] and digest(p)==item['sha256'],'Extracted checksum mismatch: '+item['path']
 found={p.relative_to(actual).as_posix() for p in actual.rglob('*') if p.is_file()}
 assert found==expected|{'export-manifest.json'},'Unexpected/missing extracted files'
 total=sum((actual/pathlib.PurePosixPath(rel)).stat().st_size for rel in found)
 def locate(pattern):return [str(target/p.relative_to(actual)) for p in actual.rglob(pattern) if p.is_file()][:3]
 result={'status':'EXPORTED_VERIFIED','destination':str(target.resolve()),'file_count':len(found),'total_bytes':total,'payload_file_count':len(expected),'payload_bytes':packed['payload_bytes'],'source_target_sha256_verified':True,'archive_sha256':packed['archive_sha256'],'manifest':str(target/'export-manifest.json'),'timeline_files':locate('msprof_*.json'),'summary_files':locate('op_summary_*.csv'),'baseline_evidence':str(target/'baseline-evidence'),'destination_precheck':before,'raw_data_egress_via_hapi':False,'npu_launch':False,'source_files_deleted':False}
 pathlib.Path('ad30-profile-export-result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
 print(json.dumps(result,ensure_ascii=False))
if __name__=='__main__':main()

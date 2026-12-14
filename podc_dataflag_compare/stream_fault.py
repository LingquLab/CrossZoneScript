"""Stream task-owned logs directly to green PC without writing remote archive copies."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from pathlib import Path
import hashlib,json,os,shlex,shutil,subprocess,tarfile,uuid,zipfile
from constants import ROOT
from transport import WORK,jump
RUN='20261214T041424Z-dataflag-bs256-attempt1'
HOSTS=['7.248.102.'+str(i) for i in range(57,65)]


def directory_probe(directory):
 return "import pathlib,json\nbase=pathlib.Path("+repr(directory)+")\nassert base.is_dir()\nfiles=[p for p in base.rglob('*') if p.is_file() and not p.is_symlink()]\nassert len(files)<10000\nprint(json.dumps(dict(file_count=len(files),bytes=sum(p.stat().st_size for p in files))))"


def directory_stream(directory):
 return "import gzip,pathlib,sys,tarfile\nbase=pathlib.Path("+repr(directory)+")\nassert base.is_dir()\nfiles=sorted(p for p in base.rglob('*') if p.is_file() and not p.is_symlink())\nassert len(files)<10000\nwith gzip.GzipFile(fileobj=sys.stdout.buffer,mode='wb',compresslevel=3) as compressed:\n with tarfile.open(fileobj=compressed,mode='w|',dereference=True) as archive:\n  for p in files:archive.add(p,arcname=str(p.relative_to(base)),recursive=False)"


def ssh_command(host,argv):
 candidate=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
 ssh=str(candidate) if candidate.is_file() else shutil.which('ssh')
 inner=shlex.join(['ssh','-T','-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8','root@'+host,shlex.join(argv)])
 return [ssh,'-T','-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8','-p','8120','root@7.221.134.132',inner]


def file_sha(path):
 digest=hashlib.sha256()
 with Path(path).open('rb') as stream:
  for chunk in iter(lambda:stream.read(1024*1024),b''):digest.update(chunk)
 return digest.hexdigest()


def check_archive(path,expected,required):
 with tarfile.open(path,'r:gz') as archive:
  members=archive.getmembers()
  assert all(m.isfile() and not m.name.startswith('/') and '..' not in Path(m.name).parts for m in members)
  assert len(members)==expected['file_count'] and sum(m.size for m in members)==expected['bytes']
  if required:assert any(m.name.endswith(required) for m in members)
 return dict(path=str(path),bytes=path.stat().st_size,sha256=file_sha(path),file_count=len(members),device_log_files=sum('/device-logs/' in '/'+m.name for m in members),rank_tracebacks=sum(m.name.endswith('-error.txt') for m in members))


def main():
 target=WORK/'faults'/RUN/'direct-stream';target.mkdir(parents=True,exist_ok=True)
 ledger=dict(stage='preflight',pass_=False,test_relaunched=False,remote_files_written=False,components=[])
 def save():
  ledger['observed_at_utc']=datetime.now(timezone.utc).isoformat();(target/'stream-state.json').write_text(json.dumps(ledger,indent=2),encoding='utf-8')
 try:
  folder=ROOT+'/results/'+RUN
  inspect=directory_probe(folder)
  source='import json,subprocess\ncode='+repr(inspect)+'\np=subprocess.run(["docker","exec","deepep_test","python3","-c",code],capture_output=True,text=True,timeout=30)\nassert p.returncode==0\ncontainer=json.loads(p.stdout)\np=subprocess.run(["python3","-c",code],capture_output=True,text=True,timeout=30)\nassert p.returncode==0\nprint(json.dumps(dict(container=container,host_logs=json.loads(p.stdout))))'
  def one(host):
   p=subprocess.run(ssh_command(host,['python3','-c',source]),capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=85)
   assert p.returncode==0,host+': source log inspection failed'
   data=json.loads(p.stdout);assert set(data)=={'container','host_logs'}
   return dict(host=host,**data)
  with ThreadPoolExecutor(max_workers=8) as pool:metadata=list(pool.map(one,HOSTS))
  required_bytes=2*sum(row[k]['bytes'] for row in metadata for k in ['container','host_logs'])+1024*1024*1024
  assert shutil.disk_usage(target).free>required_bytes,'Insufficient green PC space; source logs untouched'
  ledger.update(stage='streaming',source_metadata=metadata,pc_free_bytes=shutil.disk_usage(target).free);save()
  for node,row in enumerate(metadata):
   for component in ['container','host_logs']:
    destination=target/('node'+str(node)+'-'+component+'.tar.gz')
    required='node'+str(node)+'-worker.log' if component=='container' else 'host-node'+str(node)+'-ownership-monitor.json'
    if not destination.exists():
     part=target/(destination.name+'.'+uuid.uuid4().hex+'.part')
     argv=['python3','-c',directory_stream(folder)]
     if component=='container':argv=['docker','exec','deepep_test',*argv]
     with part.open('xb') as stream:p=subprocess.run(ssh_command(row['host'],argv),stdout=stream,stderr=subprocess.PIPE,timeout=180)
     assert p.returncode==0,row['host']+': stream failed; partial PC archive and originals retained'
     check_archive(part,row[component],required);part.replace(destination)
    item=check_archive(destination,row[component],required);item.update(node=node,host=row['host'],component=component)
    ledger['components'].append(item);save()
  control='import json,pathlib\nroot=pathlib.Path('+repr(ROOT)+')\nstate=json.loads((root/"retry-state.json").read_text());assert state["active_run"]=='+repr(RUN)+' and state["stage"].startswith("stopped_")\nfor c in state["cases"]:c.pop("round_max_us",None)\nprint(json.dumps(dict(state=state,fault=json.loads((root/"fault-manifest.json").read_text()))))'
  evidence=jump(control,30);(target/'control-evidence.json').write_text(json.dumps(evidence,indent=2),encoding='utf-8')
  ledger.update(stage='fault_logs_streamed_and_verified',pass_=True,business_commits=evidence['state']['commits'],run_id=RUN,cases=evidence['state']['cases']);save()
  archive=target/'dataflag-bs256-685c8ac-fault-evidence.zip'
  if not archive.exists():
   part=target/(archive.name+'.'+uuid.uuid4().hex+'.part')
   with zipfile.ZipFile(part,'w',compression=zipfile.ZIP_STORED,allowZip64=True) as out:
    for component in ledger['components']:
     p=Path(component['path']);out.write(p,arcname=p.name)
    for name in ['stream-state.json','control-evidence.json']:out.write(target/name,arcname=name)
   with zipfile.ZipFile(part) as check:assert check.testzip() is None and len(check.namelist())==18
   part.replace(archive)
  with zipfile.ZipFile(archive) as check:assert check.testzip() is None and len(check.namelist())==18
  result=dict(stage='dataflag_fault_logs_preserved_on_green_pc',pass_=True,test_relaunched=False,remote_files_written=False,pc_archive=str(archive),archive_bytes=archive.stat().st_size,archive_sha256=file_sha(archive),component_count=len(ledger['components']),files=sum(c['file_count'] for c in ledger['components']),rank_tracebacks=sum(c['rank_tracebacks'] for c in ledger['components']),device_log_files=sum(c['device_log_files'] for c in ledger['components']),source_metadata=metadata,cases=ledger['cases'])
  (target/'preservation-result.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result));return 0
 except Exception as exc:
  ledger.update(stage='preservation_failed',pass_=False,error_type=type(exc).__name__,error=str(exc)[-1000:]);save();raise

if __name__=='__main__':raise SystemExit(main())

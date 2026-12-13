"""Preserve only this task's completed/fault evidence inside green; no NPU operations."""
import hashlib,json,pathlib,os,shutil,subprocess
from prepare import ROOT,WORK,jump
RUN='20261213T091514Z-faststart-bs1024-attempt5'
HOST_PROBE=r'''import hashlib,json,pathlib,subprocess,tarfile
root=pathlib.Path(ROOT_VALUE);run=RUN_VALUE;node=NODE_VALUE
folder=root/'preserved-fault'/run;folder.mkdir(parents=True,exist_ok=True)
archive=folder/('node'+str(node)+'.tar.gz')
if not archive.exists():
 copied=folder/('container-node'+str(node))
 if not copied.exists():
  p=subprocess.run(['docker','cp','deepep_test:'+str(root/'results'/run),str(copied)],capture_output=True,text=True,timeout=80)
  assert p.returncode==0,'Cannot preserve own container logs'
 groups=[(copied,'container'),(root/'results'/run,'host')]
 files=[(p,prefix+'/'+str(p.relative_to(base))) for base,prefix in groups for p in base.rglob('*') if p.is_file() and not p.is_symlink()]
 assert len(files)<10000 and sum(p.stat().st_size for p,name in files)<512*1024*1024,'Large logs remain preserved in original/copy directories'
 tmp=archive.with_suffix('.tmp')
 with tarfile.open(tmp,'w:gz',compresslevel=3) as out:
  for p,name in files:out.add(p,arcname=name,recursive=False)
 tmp.replace(archive)
with tarfile.open(archive,'r:gz') as check:names=check.getnames()
assert any(n.endswith('node'+str(node)+'-worker.log') for n in names)
print(json.dumps(dict(node=node,archive=str(archive),bytes=archive.stat().st_size,sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),files=len(names),rank_tracebacks=sum(n.endswith('-error.txt') for n in names),device_log_files=sum('/device-logs/' in n for n in names))))
'''


def main():
 source=r'''import hashlib,json,pathlib,subprocess,tarfile
from concurrent.futures import ThreadPoolExecutor
root=pathlib.Path(BASTION_ROOT_VALUE);run=BASTION_RUN_VALUE
state=json.loads((root/'retry-state.json').read_text());assert state['active_run']==run and state['stage'].startswith('stopped_') and not state['pass_']
assert state['completed_kernel_rank_count']==64 and {c['bs'] for c in state['cases']}=={256,512}
assert all(not n['active_task_processes'] for n in state['cleanup'])
folder=root/'fault-bundle'/run;folder.mkdir(parents=True,exist_ok=True)
def one(item):
 node,host=item;probe=PROBE_VALUE.replace('ROOT_VALUE',repr(str(root))).replace('RUN_VALUE',repr(run)).replace('NODE_VALUE',str(node))
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8','root@'+host,'python3 -'],input=probe,capture_output=True,text=True,timeout=120)
 assert p.returncode==0,host+': '+p.stderr[-1000:]
 row=json.loads(p.stdout);row['host']=host;target=folder/('node'+str(node)+'.tar.gz')
 q=subprocess.run(['scp','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host+':'+row['archive'],str(target)],capture_output=True,text=True,timeout=90)
 assert q.returncode==0,'Cannot gather own fault archive'
 assert hashlib.sha256(target.read_bytes()).hexdigest()==row['sha256'];return row
with ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,enumerate(['7.248.102.'+str(i) for i in range(57,65)])))
manifest=dict(stage='faststart_fault_logs_preserved',pass_=True,read_only_npu=True,test_relaunched=False,run_id=run,business_commit=state['commit'],failure_boundary='HcclAllreduce AICPU initialization before MegaMoE launch',attempts=[{k:a.get(k) for k in ['attempt','bs','run_id','stage','verdict']} for a in state['attempts']],cases=state['cases'],nodes=nodes)
for c in manifest['cases']:c.pop('round_max_us',None)
(folder/'manifest.json').write_text(json.dumps(manifest,indent=2))
archive=folder/'faststart-bs1024-fault-evidence.tar.gz'
if not archive.exists():
 with tarfile.open(archive,'w:gz',compresslevel=2) as out:
  for p in folder.iterdir():
   if p!=archive and p.is_file():out.add(p,arcname=p.name)
  for name in ['retry-state.json','fault-manifest.json','offline-state.json','deployment-input.json','worker.py','retry_bastion.py','failure_kind.py',run+'-records.json']:
   out.add(root/name,arcname=name)
result=dict(manifest,archive=str(archive),archive_bytes=archive.stat().st_size,archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest())
(root/'fault-preservation-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
'''.replace('BASTION_ROOT_VALUE',repr(ROOT)).replace('BASTION_RUN_VALUE',repr(RUN)).replace('PROBE_VALUE',repr(HOST_PROBE))
 # Distinct placeholder names avoid substituting tokens inside the embedded probe.
 result=jump(source,260);assert result['pass_']
 target=WORK/'faults'/RUN;target.mkdir(parents=True,exist_ok=True)
 candidate=pathlib.Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/scp.exe';scp=str(candidate) if candidate.is_file() else shutil.which('scp')
 destination=target/'faststart-bs1024-fault-evidence.tar.gz'
 p=subprocess.run([scp,'-P','8120','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.221.134.132:'+result['archive'],str(destination)],capture_output=True,text=True,timeout=150)
 assert p.returncode==0,'Fault bundle remains on bastion; PC transfer failed'
 assert hashlib.sha256(destination.read_bytes()).hexdigest()==result['archive_sha256']
 result['pc_archive']=str(destination);(target/'manifest.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result))
 return 0

if __name__=='__main__':raise SystemExit(main())

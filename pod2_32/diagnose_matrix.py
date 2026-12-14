import json
from pathlib import Path
import shutil
import subprocess as sp

stage=Path('D:/1-code/261209_mega/sentinel32-compare')
completed=[];failed=None
log=stage/'matrix01-relay.log'
if log.exists():
    for line in log.read_text(encoding='utf-8',errors='replace').splitlines():
        if not line.startswith('{'):continue
        row=json.loads(line)
        if row.get('ranks')==32:completed.append({k:row[k] for k in ('case','variant','backend','bs','phase')})
        if row.get('stage') in ('CASE_FAILED','WAITING_FOR_IDLE','CONTROLLER_ERROR','SETUP_FAILED'):
            failed=row.get('case')
            print(json.dumps(dict(stage=row['stage'],case=failed)))
print(json.dumps(dict(completed=completed)))
summary=stage/'reports/matrix01-export01/summary.json'
if summary.exists():
    data=json.loads(summary.read_text(encoding='utf-8'))
    print(json.dumps({k:data[k] for k in ('performance_cases','profiling_cases','comparison')}))
receipt=Path('C:/Users/c00838614/.codex/plugins/cache/lingqulab/cross-zone-development/0.9.1/.state/afead24b-6c40-4fa6-9445-79f964d565a1/runs/pod2-combine32-compare/11/execution/stdout.log')
if receipt.exists():
    print(json.dumps(dict(pipeline_errors=[line[:500] for line in receipt.read_text(encoding='utf-8',errors='replace').splitlines() if line.startswith(('MATRIX_RUNTIME_PIPELINE_FAILED','ARTIFACT_COLLECTION_FAILED','GREEN_'))][:3])))
node="""import json,pathlib,re,shutil
root=pathlib.Path('/home/cyj/combine32-compare')
out={'free_bytes':shutil.disk_usage(root).free,'temporary_mounts':sum('/home/cyj/verified32-sentinel/.image-run.' in line for line in pathlib.Path('/proc/self/mountinfo').read_text().splitlines()),'deferred_directories':len(list(pathlib.Path('/home/cyj/verified32-sentinel').glob('.image-run.*/.deferred-cleanup.json')))}
if failed:
 assert re.fullmatch(r'(sentinel|pr3)-32p-bs(32|64|128|256)-[a-z0-9.-]+-(mte|urma)',failed)
 out['logs']=[]
 for path in sorted((root/'logs').glob(failed+'-node*.log')):
  with path.open('rb') as stream:
   stream.seek(max(0,path.stat().st_size-65536));lines=stream.read().decode(errors='replace').splitlines()
  out['logs'].append({'name':path.name,'first_errors':[line[:450] for line in lines if line.startswith(('mount:','mkdir:','chroot:','python3:','cp:','tar:','/bin/'))][:4],'tail':[line[:450] for line in lines[-9:]]})
 for output in (root/failed).glob('node*'):
  out.setdefault('inner_results',[]).append({'node':output.name,'exit':(output/'exit').read_text().strip() if (output/'exit').exists() else None,'rank_files':len(list(output.glob('rank[0-9][0-9].json')))})
out['host_paths']={name:pathlib.Path(name).exists() for name in ('/usr/local/sbin/npu-smi','/dev/davinci0','/usr/local/Ascend/driver','/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/images/rootfs-verified32')}
if n==65:
 source=pathlib.Path('/home/cyj/verified32-sentinel/run-image.sh').read_text().splitlines()
 selected=[]
 for token in ('mount -t overlay','lowerdir=','mount --bind','mount --rbind','mount -o','chroot','os.chdir','subprocess.run','cleanup()'):
  for index,line in enumerate(source):
   if token in line:
    pair=[index+1,line[:300]]
    if pair not in selected:selected.append(pair)
    break
 out['runtime_excerpt']=selected[:9]
print(json.dumps(out))
"""
opts=['-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','UpdateHostKeys=no','-o','ForwardAgent=no','-o','ConnectTimeout=8']
remote='import concurrent.futures as cf,json,subprocess as sp\nprogram='+repr(node)+'\nfailed='+repr(failed)+'\nopts='+repr(opts)+'\n'
remote+='''def one(n):
 code='failed='+repr(failed)+'\\nn='+str(n)+'\\n'+program
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(n),'python3 -c "import sys;exec(sys.stdin.read())"'],input=code,capture_output=True,text=True,timeout=45)
 return dict(node=n,exit_code=r.returncode,state=json.loads(r.stdout) if r.returncode==0 else {'diagnostic_error':r.stderr[-250:]})
with cf.ThreadPoolExecutor(max_workers=4) as pool:
 for row in pool.map(one,[65,66,67,68]):print(json.dumps(row))
'''
compile(node,'<node-read-only>','exec');compile(remote,'<bastion-read-only>','exec')
ssh=shutil.which('ssh.exe') or shutil.which('ssh')
result=sp.run([ssh,'-i','C:/Users/c00838614/.ssh/codex_tilexr_ep_demo_ed25519','-p','8120',*opts,'root@7.221.134.132','python3 -c "import sys;exec(sys.stdin.read())"'],input=remote,capture_output=True,text=True,timeout=65)
node_results=[]
for line in result.stdout.splitlines():
    if line.startswith('{'):
        row=json.loads(line);node_results.append(row)
        print(json.dumps(row,separators=(',',':')))
if result.returncode:print('READ_ONLY_DIAGNOSTIC_EXIT',result.returncode)
raise SystemExit(result.returncode or (0 if len(node_results)==4 and all(row['exit_code']==0 for row in node_results) else 1))

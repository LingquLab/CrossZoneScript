# Copyright (c) 2026 TileXR Project.
# 仅加载指定历史会话的连接函数，保存四机预检；不执行历史测试主体。
from pathlib import Path
import concurrent.futures,json,shlex,subprocess,sys
root=Path.cwd()
old=root.parent/'b5357cc2-4e1c-4e39-8630-e1e1c35bc75b'
p=old/'pktf2-templates/runs/huabei3-32p-three-bench-stage/1/execution/script.py'
source=p.read_text(encoding='utf-8-sig').split('sources =')[0]
assert 'def cloud(' in source and 'def legacy(' in source
ns={'__file__':str(p)}
exec(compile(source.replace('"l00929943@"+host','"root@"+host'),str(p),'exec'),ns)
evidence=root/'preflight'; evidence.mkdir(exist_ok=True)
remote=r'''import json,os,socket,subprocess,shutil
from pathlib import Path
def run(args):
 p=subprocess.run(args,capture_output=True,text=True,timeout=25); return {'code':p.returncode,'out':p.stdout[:16000],'err':p.stderr[:1000]}
print(json.dumps({'hostname':socket.gethostname(),'user':os.geteuid(),'volume_writable':os.access('/home/ma-user/work',os.W_OK),'volume':run(['findmnt','-T','/home/ma-user/work','-o','TARGET,SOURCE,FSTYPE']),'disk':run(['df','-h','/home/ma-user/work']),'memory':run(['free','-h']),'npu':run(['npu-smi','info']),'processes':run(['ps','-eo','pid,comm']),'tools':{k:shutil.which(k) for k in ['git','cmake','g++','mpicxx','mpirun','bisheng','python3']},'toolkits':[str(p) for p in Path('/usr/local/Ascend').glob('*')]}))
'''
def worker(i):
 expected='hyperinstance-pktf2-%05d'%[6,1,5,4][i]
 command='test "$(hostname)" = '+shlex.quote(expected)+' || exit 47; python3 -c '+shlex.quote(remote)
 try:
  p=ns['cloud'](i,command,capture_output=True,timeout=70)
 except Exception as e:
  return {'rank_node':i,'status':'failed','exception':type(e).__name__}
 (evidence/('node%d.out'%i)).write_bytes(p.stdout)
 (evidence/('node%d.err'%i)).write_bytes(p.stderr)
 if p.returncode:return {'rank_node':i,'status':'failed','code':p.returncode,'error_excerpt':p.stderr.decode(errors='replace')[-600:]}
 try: j=json.loads(p.stdout.decode().splitlines()[-1])
 except Exception:return {'rank_node':i,'status':'invalid_output'}
 assert j['hostname']==expected
 (evidence/('node%d.json'%i)).write_text(json.dumps(j,indent=2))
 procs=j.pop('processes'); j['active_test_processes']=[x for x in procs['out'].splitlines() if any(k in x.lower() for k in ['alltoall','collective','mpirun','orted','hccl'])]
 j['rank_node']=i
 return j
if __name__=='__main__':
 with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(worker,range(4)))
 print(json.dumps(rows,ensure_ascii=True))
 if any(j.get('status') in ['failed','invalid_output'] for j in rows):sys.exit(2)

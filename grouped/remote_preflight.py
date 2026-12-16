# Copyright (c) 2026 TileXR Project.
# 仅加载指定历史会话的连接函数，保存四机预检；不执行历史测试主体。
from pathlib import Path
import concurrent.futures,json,shlex,subprocess,sys,ast
root=Path.cwd()
old=root.parent/'b5357cc2-4e1c-4e39-8630-e1e1c35bc75b'
p=old/'pktf2-templates/runs/huabei3-32p-three-bench-stage/1/execution/script.py'
source=p.read_text(encoding='utf-8-sig').split('sources =')[0]
assert 'def cloud(' in source and 'def legacy(' in source
for old_value,new_value in {'31661':'30760','10.129.106.75':'10.129.106.238','30011':'30087','10.129.106.57':'10.129.109.110','30067':'30088','10.129.109.2':'10.129.105.154','30068':'30094','10.129.110.74':'10.129.107.97','30083':'30095'}.items():
 source=source.replace(old_value,new_value)
source=source.replace('StrictHostKeyChecking=yes','StrictHostKeyChecking=accept-new')
ns={'__file__':str(p)}
class IdentityPath(ast.NodeTransformer):
 def visit_Constant(self,node):
  if isinstance(node.value,str) and node.value.lower().endswith('.pem'):
   return ast.copy_location(ast.Constant(value=r'C:\Users\l00929943\Downloads\public_huabei3_fp8.pem'),node)
  return node
 def visit_List(self,node):
  self.generic_visit(node)
  for i,item in enumerate(node.elts[:-1]):
   if isinstance(item,ast.Constant) and item.value=='-i':
    node.elts[i+1]=ast.copy_location(ast.Constant(value=r'C:\Users\l00929943\Downloads\public_huabei3_fp8.pem'),node.elts[i+1])
  return node
tree=ast.fix_missing_locations(IdentityPath().visit(ast.parse(source.replace('"l00929943@"+host','"root@"+host'))))
exec(compile(tree,str(p),'exec'),ns)
evidence=root/'preflight'; evidence.mkdir(exist_ok=True)
remote=r'''import json,os,socket,subprocess,shutil
from pathlib import Path
def run(args):
 p=subprocess.run(args,capture_output=True,text=True,timeout=25); return {'code':p.returncode,'out':p.stdout[:16000],'err':p.stderr[:1000]}
print(json.dumps({'hostname':socket.gethostname(),'user':os.geteuid(),'volume_writable':os.access('/home/ma-user/work',os.W_OK),'volume':run(['findmnt','-T','/home/ma-user/work','-o','TARGET,SOURCE,FSTYPE']),'disk':run(['df','-h','/home/ma-user/work']),'memory':run(['free','-h']),'npu':run(['npu-smi','info']),'processes':run(['ps','-eo','pid,comm']),'tools':{k:shutil.which(k) for k in ['git','cmake','g++','mpicxx','mpirun','bisheng','python3']},'toolkits':[str(p) for p in Path('/usr/local/Ascend').glob('*')]}))
'''
def worker(i):
 expected='hyperinstance-gc5jf-%05d'%[1,5,8,6][i]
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
 if any(j.get('status') in ['failed','invalid_output'] or not j.get('volume_writable') or j.get('active_test_processes') or j.get('npu',{}).get('code') != 0 for j in rows):sys.exit(2)

"""Stage the final reservation gate, verify its bytes, then run only prepared commands."""
from concurrent.futures import ThreadPoolExecutor
import base64,hashlib,json
from pathlib import Path
from transport import WORK,ROOT,COMMITS,HOSTS,jump

def main():
 state=json.loads((WORK/'deployment-state.json').read_text(encoding='utf-8'));assert state['pass_'] and state['commits']==COMMITS
 data=(Path(__file__).parent/'lease.py').read_bytes();digest=hashlib.sha256(data).hexdigest()
 source='import pathlib,base64,json\np=pathlib.Path('+repr(ROOT+'/lease.py')+');p.write_bytes(base64.b64decode('+repr(base64.b64encode(data).decode())+'))\nprint(json.dumps(dict(pass_=True)))\n';jump(source,20)
 source='''from concurrent.futures import ThreadPoolExecutor
import hashlib,json,pathlib,subprocess
root=pathlib.Path(ROOT_VALUE)
def stage(host):
 p=subprocess.run(['scp','-o','BatchMode=yes',str(root/'lease.py'),'root@'+host+':'+str(root/'lease.py')],capture_output=True,text=True,timeout=20);assert p.returncode==0
 probe='import hashlib,json; assert hashlib.sha256(open('+repr(str(root/'lease.py'))+',"rb").read()).hexdigest()=='+repr(DIGEST_VALUE)+'; print(json.dumps(dict(pass_=True)))'
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','root@'+host,'python3 -'],input=probe,capture_output=True,text=True,timeout=15);assert p.returncode==0,p.stderr[-500:]
 return dict(host=host,pass_=True)
with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(stage,HOSTS_VALUE))
cfg=json.loads((root/'deployment-input.json').read_text());cfg['script_hashes']['lease.py']=DIGEST_VALUE;(root/'deployment-input.json').write_text(json.dumps(cfg,indent=2))
print(json.dumps(dict(pass_=all(row['pass_'] for row in rows),nodes=rows)))
'''.replace('ROOT_VALUE',repr(ROOT)).replace('DIGEST_VALUE',repr(digest)).replace('HOSTS_VALUE',repr(HOSTS))
 assert jump(source,55)['pass_']
 from run import main as run_matrix
 return run_matrix()

if __name__=='__main__':raise SystemExit(main())

"""Stage the same immutable install on the three selected native CANN environments."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json,shlex,subprocess
config=__CONFIG__
stage=Path('/dev/shm/tilexr-mte3-originalpair-deploy-4abdd6b8-v1');stage.mkdir(exist_ok=False)
def ssh(node,command,**kwargs):
 return subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p',str(node['port']),'root@'+node['host'],command],**kwargs)
p=ssh(dict(host='7.248.102.57',port=22),shlex.join(['docker','exec','deepep_test','tar','-czf','-','-C',config['root'],'install','prepare.json','source-revision.txt']),capture_output=True,timeout=60)
assert p.returncode==0 and len(p.stdout)<32*1024*1024,'Private compiled bundle retrieval failed'
bundle=p.stdout;(stage/'bundle.tgz').write_bytes(bundle)
def deploy(node):
 check=ssh(node,shlex.join(['docker','inspect','--format','{{.Image}}',node['container']]),capture_output=True,text=True,timeout=20)
 assert check.returncode==0 and check.stdout.strip()==node['image_id'],'Selected container image changed'
 wrapper='import base64;exec(base64.b64decode('+repr(config['deploy64'])+'))'
 command=shlex.join(['docker','exec','-i',node['container'],node['python'],'-c',wrapper])
 p=ssh(node,command,input=bundle,capture_output=True,timeout=90)
 (stage/('node-%d.stdout.log'%node['suffix'])).write_bytes(p.stdout);(stage/('node-%d.stderr.log'%node['suffix'])).write_bytes(p.stderr)
 try:r=json.loads(p.stdout)
 except ValueError:r=dict(status='MISSING_RECEIPT',remote_exit=p.returncode,error=p.stderr.decode(errors='replace')[-200:])
 return dict(host=node['host'],container=node['container'],record=r)
with ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(deploy,config['nodes']))
r=dict(npu_started=False,nodes=rows,all_prepared=all(n['record'].get('status')=='PREPARED' for n in rows))
(stage/'result.json').write_text(json.dumps(r,indent=2));print(json.dumps(r))

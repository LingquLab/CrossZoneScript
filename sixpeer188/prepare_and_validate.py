import json,subprocess,sys
from pathlib import Path
from transport import find_ssh
remote=r'''
import pathlib,shutil,json
root=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc');root.mkdir()
base=pathlib.Path('/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79')
items={'urma-install':pathlib.Path('/root/ubx-urma-bandwidth-2f4b8870dc20/urma-install'),**{name:base/name for name in ['runtime-install','clock-install','clock-source']}}
for name,source in items.items():shutil.copytree(source,root/name,symlinks=False,ignore=shutil.ignore_patterns('.git','__pycache__'))
print(json.dumps({'private_dependencies':'READY','host':'90.90.93.188'}))
'''
p=subprocess.run([*find_ssh('90.90.93.188'),'python3 -'],input=remote,text=True,capture_output=True,timeout=180)
Path('sixpeer188-prepare.stdout').write_text(p.stdout);Path('sixpeer188-prepare.stderr').write_text(p.stderr)
assert p.returncode==0,'Private dependency preparation failed'
results={}
for phase,timeout in [('build',1200),('smoke',3600)]:
 p=subprocess.run([sys.executable,str(Path(__file__).with_name(phase+'.py'))],text=True,capture_output=True,timeout=timeout)
 Path('sixpeer188-'+phase+'.stdout').write_text(p.stdout);Path('sixpeer188-'+phase+'.stderr').write_text(p.stderr)
 assert p.returncode==0,phase+' failed; inspect saved evidence before continuation'
 data=json.loads(p.stdout)
 results[phase]={key:data[key] for key in ['build','revision','artifacts']} if phase=='build' else data
print(json.dumps(results))

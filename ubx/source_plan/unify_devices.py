"""After successful builds, use the CANN9.2 device objects on both hosts; preserve native objects."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
namespace=Path(cfg['namespace']);assert re.fullmatch(r'ep32-source-plan-[a-z0-9-]+',str(namespace))
state=json.loads((namespace/'prepare-state.json').read_text())
assert state['status']=='EXITED' and all(r['exit']==0 for r in state['results'])
inventory=json.loads(Path(__file__).with_name('env_list.json').read_text())
hosts=[r['host'] for r in inventory['environments']];assert list(state['hosts'])==hosts
objects=('ubx_dispatch_ep32.o','ubx_dispatch_round_barrier.o','ubx_clock_wait.o')
destination=namespace/'common-device-objects';destination.mkdir(exist_ok=True)
def run(label,args,timeout=45):
 p=subprocess.run(args,capture_output=True,timeout=timeout)
 (namespace/(label+'.stdout')).write_bytes(p.stdout);(namespace/(label+'.stderr')).write_bytes(p.stderr)
 assert p.returncode==0,label+' failed; inspect saved evidence'
 return p.stdout
source=state['hosts'][hosts[0]]['root']
hashes={}
for name in objects:
 path=destination/name
 run('download-'+name,['scp','-o','BatchMode=yes','root@'+hosts[0]+':'+source+'/build/'+name,str(path)],120)
 hashes[name]=hashlib.sha256(path.read_bytes()).hexdigest()
target=state['hosts'][hosts[1]]['root']
for name in objects:
 run('preserve-'+name,['ssh','-o','BatchMode=yes','root@'+hosts[1],
  'cp -n '+target+'/build/'+name+' '+target+'/build/'+name+'.native-cann93'])
 run('upload-'+name,['scp','-o','BatchMode=yes',str(destination/name),'root@'+hosts[1]+':'+target+'/build/'+name],120)
remote='''import hashlib,json,subprocess,sys\nfrom pathlib import Path\nr=Path(sys.argv[1]);names=json.loads(sys.argv[2]);p=subprocess.run(['ldd',str(r/'build/ubx_dispatch_hardware_ep32')],capture_output=True,text=True)\nprint(json.dumps(dict(hashes={name:hashlib.sha256((r/'build'/name).read_bytes()).hexdigest() for name in names},missing=[line.strip() for line in p.stdout.splitlines() if 'not found' in line],ldd_exit=p.returncode)))\n'''
results=[]
for host in hosts:
 root=state['hosts'][host]['root']
 p=subprocess.run(['ssh','-o','BatchMode=yes','root@'+host,'bash -s -- '+root],
  input=('. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1\nroot=$1\nexport LD_LIBRARY_PATH="$root/runtime-install/lib:$root/runtime-install/lib64:${LD_LIBRARY_PATH:-}"\npython3 - "$root" '+"'"+json.dumps(objects)+"'"+" <<'PY'\n"+remote+'PY\n').encode(),capture_output=True,timeout=30)
 (namespace/(host+'-device-check.stderr')).write_bytes(p.stderr)
 assert p.returncode==0,'Device object verification failed'
 result=json.loads(p.stdout);assert result['hashes']==hashes and not result['missing'] and result['ldd_exit']==0
 results.append(dict(host=host,**result))
report=dict(revision=state['revision'],device_compiler='CANN9.2.T101 on '+hosts[0],matching_device_binaries=True,hosts=results)
(namespace/'device-binding.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
print(json.dumps(report,separators=(',',':')))

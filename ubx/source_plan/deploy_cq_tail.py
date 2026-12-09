"""Deploy the compiled deferred-CQ revision to .84/.184, bind common device objects and run BS32 once."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import re
import subprocess
import sys

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
source=Path(cfg['source_namespace']);n=Path(cfg['namespace'])
assert all(re.fullmatch(r'ep32-source-plan-[a-z0-9-]+',str(p)) for p in (source,n))
revision=cfg['revision'];assert re.fullmatch(r'[0-9a-f]{40}',revision)
assert cfg.get('clear_occupancy_authorized') is True
old=json.loads((source/'prepare-state.json').read_text())
build=json.loads((source/('cq-tail-build-'+revision[:7]+'.json')).read_text())
assert build['revision']==revision and build['status']=='EXITED' and build['stage']=='complete' and build['exit']==0
assert not n.exists(),'Inspect retained deployment before repeating'
n.mkdir();(n/'preflight.json').write_bytes((source/'preflight.json').read_bytes())
state=dict(revision=revision,test_harness_revision=revision,status='RUNNING',stage='deploy',hosts={})
state_path=n/'prepare-state.json'
def save():state_path.write_text(json.dumps(state,indent=2),encoding='utf-8')
def command(name,args,timeout=150,input=None):
 p=subprocess.run(args,input=input,capture_output=True,timeout=timeout)
 (n/(name+'.stdout')).write_bytes(p.stdout);(n/(name+'.stderr')).write_bytes(p.stderr)
 assert p.returncode==0,name+' failed; read retained evidence'
 return p.stdout
save()
work=Path(build['green_work']);archive=(n/'operator.tar.gz').resolve()
command('archive',['git','-C',str(work/'operator-git'),'archive','--format=tar.gz','-o',str(archive),revision,'dispatch/dispatch-release'],45)
inventory=json.loads(Path(__file__).with_name('env_list.json').read_text())
hosts=[entry['host'] for entry in inventory['environments']]
assert hosts==['90.90.93.84','90.90.93.184']
state['hosts'][hosts[0]]=dict(root=build['root'],dependency_root=old['hosts'][hosts[0]]['root']);save()
root=command('184-root',['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+hosts[1],
 'mktemp -d /root/ubx-ep32-cq-tail-'+revision[:7]+'.XXXXXXXX'],20).decode().strip()
assert re.fullmatch('/root/ubx-ep32-cq-tail-'+revision[:7]+r'\.[A-Za-z0-9]+',root)
state['hosts'][hosts[1]]=dict(root=root,dependency_root=old['hosts'][hosts[1]]['root']);save()
command('184-upload',['scp','-o','BatchMode=yes',str(archive),'root@'+hosts[1]+':'+root+'/operator.tar.gz'])
remote='''set -eo pipefail
root=$1
dependency=$2
build_operator=$3
cd "$root"
exec >deploy-test.log 2>&1
stage=dependencies
trap 'printf "%s\\n" "$stage" >deploy-test-stage' EXIT
for name in runtime-install clock-install; do
 if [ ! -e "$root/$name" ]; then ln -s "$dependency/$name" "$root/$name"; fi
done
. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
if [ "$build_operator" = 1 ]; then
 stage=extract
 mkdir operator
 tar -xzf operator.tar.gz -C operator
 stage=operator-configure
 cmake -S operator/dispatch/dispatch-release -B build -DCMAKE_BUILD_TYPE=Release -DUBX_BUILD_ASCEND=ON -DUBX_BUILD_HARDWARE_TESTS=ON -DUBX_BUILD_CLOCK_CALIBRATOR=ON -DUBX_CLOCK_TILEXR_SOURCE="$dependency/clock" -DUBX_CLOCK_TILEXR_INSTALL="$dependency/clock-install" -DTILEXR_INSTALL="$dependency/runtime-install" >operator-configure.log 2>&1
 stage=operator-build
 cmake --build build -j4 >operator-build.log 2>&1
fi
stage=complete
'''
def deploy(item):
 index,host=item;entry=state['hosts'][host]
 p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,
  'bash -s -- '+entry['root']+' '+entry['dependency_root']+' '+str(index)],input=remote.encode(),capture_output=True,timeout=650)
 (n/(host+'-deploy.stdout')).write_bytes(p.stdout);(n/(host+'-deploy.stderr')).write_bytes(p.stderr)
 return dict(host=host,root=entry['root'],exit=p.returncode)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(deploy,enumerate(hosts)))
state.update(results=results,status='EXITED',stage='build-finished' if all(r['exit']==0 for r in results) else 'FAILED');save()
assert all(r['exit']==0 for r in results),'Inspect retained deployment diagnostics'
def phase(name,entry,args,timeout):
 args_file=n/(name+'-args.json');args_file.write_text(json.dumps(args),encoding='utf-8')
 p=subprocess.run([sys.executable,str(Path(__file__).with_name(entry)),'--args-file',str(args_file)],capture_output=True,timeout=timeout)
 (n/(name+'.stdout')).write_bytes(p.stdout);(n/(name+'.stderr')).write_bytes(p.stderr)
 (n/'launch-stage.json').write_text(json.dumps(dict(stage=name,exit=p.returncode)),encoding='utf-8')
 assert p.returncode==0,name+' failed; inspect saved evidence'
 return json.loads(p.stdout)
binding=phase('device-binding','unify_devices.py',dict(namespace=str(n)),600)
run=phase('run-bs32','run_bs32.py',dict(namespace=str(n),attempt=1,clear_occupancy_authorized=True,verify_control_cq_tail=True),1100)
print(json.dumps(dict(revision=revision,status=run['status'],stage=run['stage'],bs=32,profile_mode='full',
 matching_device_binaries=binding['matching_device_binaries'],cleanup=run['cleanup'],
 hosts=[dict(host=r['host'],exit=r['exit'],passed=r['summary'].get('passed'),output=r['summary'].get('output'),trace_count=r['summary'].get('trace_count')) for r in run['results']]),separators=(',',':')))

"""Run the existing eight-rank Dispatch-only correctness smoke with bounded owned-process cleanup."""
import datetime
import hashlib
import json
import os
import pathlib
import re
import shlex
import signal
import subprocess
import sys

commit='24db130f6d8e22595d6a71eb0455e1943e793be0'
root=pathlib.Path.home()/'work/tilexr_moonep_validation/ma-2'/commit
source=root/'TileXR'
prefix=root/'install'
assert json.loads((root/'build-result.json').read_text())['status']=='PASS'
config_directory=root/'rootinfo-config-v1'
config_result=json.loads((config_directory/'result.json').read_text())
config=config_directory/'rootinfo-eid-only.json'
assert config_result['status']=='PASS' and config_result['alias']=='ma-2'
assert hashlib.sha256(config.read_bytes()).hexdigest()==config_result['config_sha256']
assert hashlib.sha256(pathlib.Path('/etc/hccl_rootinfo.json').read_bytes()).hexdigest()==config_result['original_sha256']
directory=root/('dispatch-single-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S'))
directory.mkdir()
output=directory/'output'
settings={'TILEXR_INSTALL_PREFIX':str(prefix),'TILEXR_MOONEP_CONDA_ENV':sys.prefix,
 'TILEXR_CANN_HOME':'/usr/local/Ascend/ascend-toolkit/latest',
 'TILEXR_UDMA_ROOTINFO_PATH':str(config),
 'TILEXR_MOONEP_OUTPUT_DIR':str(output),'TILEXR_MOONEP_TIMEOUT_SEC':'240',
 'TILEXR_MOONEP_DISPATCH_PEER_MODE':'group_credit','TILEXR_MOONEP_DISPATCH_GROUP_WIDTH':'16',
 'ASCEND_RT_VISIBLE_DEVICES':'0,1,2,3,4,5,6,7','OMP_NUM_THREADS':'1'}
script='set -eo pipefail\nsource '+shlex.quote(str(source/'scripts/common_env.sh'))+'\n'
for name,value in settings.items(): script+='export '+name+'='+shlex.quote(value)+'\n'
script+='export LD_LIBRARY_PATH='+shlex.quote(str(prefix/'lib64'))+':${LD_LIBRARY_PATH:-}\n'
script+='cd '+shlex.quote(str(source))+'\n'
script+='exec bash scripts/run_moonep.sh --mode benchmark --rank-size 8 --case-id 15 --visible-devices 0,1,2,3,4,5,6,7 --warmup 1 --iterations 1 --no-dump-stage-tensors\n'
wrapper=directory/'run.sh'
wrapper.write_text(script)
wrapper.chmod(0o700)
log=directory/'run.log'
timed_out=False
with log.open('wb') as out:
 process=subprocess.Popen(['bash',str(wrapper)],cwd=source,stdout=out,stderr=subprocess.STDOUT,start_new_session=True)
 try: code=process.wait(timeout=360)
 except subprocess.TimeoutExpired:
  timed_out=True
  os.killpg(process.pid,signal.SIGTERM)
  try: code=process.wait(timeout=25)
  except subprocess.TimeoutExpired:
   os.killpg(process.pid,signal.SIGKILL)
   code=process.wait(timeout=15)
termination_confirmed=True
try: os.killpg(process.pid,0)
except ProcessLookupError: pass
else: termination_confirmed=False
case='dispatch-8rank-4k-ep8-grouped-urma'
ranks=[]
for path in sorted((output/case).glob('rank_*/result.json')):
 data=json.loads(path.read_text())
 ranks.append({'rank':data.get('rank'),'status':data.get('status'),'validation':data.get('validation'),
               'failure_reason':data.get('failure_reason'),'path':str(path)})
passed=code==0 and not timed_out and termination_confirmed and len(ranks)==8
passed=passed and all(r['status']=='passed' and r['validation']['passed'] for r in ranks)
result={'status':'PASS' if passed else 'FAIL','exit_code':code,'timed_out':timed_out,
 'termination_confirmed':termination_confirmed,'source_commit':commit,'run_directory':str(directory),'launcher':str(wrapper),
 'rootinfo_config':str(config),'rootinfo_sha256':config_result['config_sha256'],
 'case':case,'shape':{'S':4096,'K':8,'E':32,'H':7168,'B':4,'ranks':8,'nodes':1,'devices':list(range(8))},
 'ranks':ranks,'summary_present':(output/case/'summary.json').is_file(),'formal_benchmark':False}
if not passed:
 lines=log.read_text(errors='replace').splitlines()
 result['errors']=[s[:1000] for s in lines if re.search(r'Error|Traceback|failed|not found|Missing|unsupported',s,re.I)][-18:]
(directory/'result.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
sys.exit(0 if passed else 1)

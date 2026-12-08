"""Transfer an exact candidate archive, compile in a fresh task directory, no NPU launch."""
import json,subprocess,sys,tempfile
from pathlib import Path
from transport import find_ssh
sha=sys.argv[1];here=Path(__file__).resolve().parent
cfg=dict(host='90.90.93.188',cann='/usr/local/Ascend/cann-9.2.T101',revision=sha,
         root='/root/ubx-clos-fanout-'+sha[:7]+'-host188-v1')
pref=find_ssh(cfg['host']);result=dict(revision=sha,host=cfg['host'],root=cfg['root'],device_launch=False)
try:
 with tempfile.TemporaryDirectory(prefix='ubx-clos-source-') as temp:
  repo=Path(temp)/'repo'
  p=subprocess.run(['git','clone','--depth','1','--branch','codex/ep16-clos-fanout','https://github.com/qizhiliu0639/UBX.git',str(repo)],capture_output=True,timeout=120)
  assert p.returncode==0,'Candidate clone failed'
  assert subprocess.check_output(['git','-C',str(repo),'rev-parse','HEAD'],text=True).strip()==sha
  archive=subprocess.check_output(['git','-C',str(repo),'archive','--format=tar',sha])
 p=subprocess.run([*pref,'mkdir '+cfg['root']+' && mkdir '+cfg['root']+'/source && tar -xf - -C '+cfg['root']+'/source'],input=archive,capture_output=True,timeout=120)
 assert p.returncode==0,'Fresh root upload failed; inspect without overwriting'
 for name,data in [('config.json',json.dumps(cfg)),('remote_build_clos_fanout188.py',(here/'remote_build_clos_fanout188.py').read_text())]:
  p=subprocess.run([*pref,'cat > '+cfg['root']+'/'+name],input=data,capture_output=True,text=True,timeout=30);assert p.returncode==0
 p=subprocess.run([*pref,'python3 '+cfg['root']+'/remote_build_clos_fanout188.py '+cfg['root']+'/config.json'],capture_output=True,text=True,timeout=1200)
 Path('clos-build188.stdout.log').write_text(p.stdout);Path('clos-build188.stderr.log').write_text(p.stderr)
 assert p.stdout.strip(),'Remote build produced no receipt; inspect saved process state'
 result.update(json.loads(p.stdout));assert p.returncode==0 and result['status']=='BUILD_AND_CPU_CONTRACT_PASS','Remote build incomplete; inspect saved receipt'
except Exception as exc:result.update(status='FAIL',error=str(exc)[-350:])
Path('clos-build188.result.json').write_text(json.dumps(result,indent=2));out=json.dumps(result,separators=(',',':'));assert len(out)<8000;print(out)
sys.exit(0 if result['status']=='BUILD_AND_CPU_CONTRACT_PASS' else 1)

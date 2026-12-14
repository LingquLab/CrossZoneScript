"""Reuse visible shared files; never copy a file onto itself through docker cp."""
from pathlib import Path
import hashlib,json,subprocess
from constants import CANN
ROOT=Path(__file__).parent

def command(argv,timeout=30):
 p=subprocess.run(argv,capture_output=True,text=True,timeout=timeout);assert p.returncode==0,p.stderr[-1800:];return p.stdout

def main():
 cfg=json.loads((ROOT/'deployment-input.json').read_text())
 container=json.loads(command(['docker','inspect','deepep_test']))[0]
 assert container['State']['Running'] and container['HostConfig']['NetworkMode']=='host'
 command(['docker','exec','deepep_test','mkdir','-p',str(ROOT)])
 files=dict(cfg['script_hashes']);files['deployment-input.json']=hashlib.sha256((ROOT/'deployment-input.json').read_bytes()).hexdigest()
 for branch,build in cfg['builds'].items():
  if build.get('archive_sha256'):files[branch+'-prepared.tar.gz']=build['archive_sha256']
 for name,digest in files.items():
  path=ROOT/name;assert hashlib.sha256(path.read_bytes()).hexdigest()==digest,name
  probe='import hashlib,pathlib; p=pathlib.Path('+repr(str(path))+'); print(hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "missing")'
  visible=command(['docker','exec','deepep_test','python3','-B','-c',probe]).strip()
  if visible!=digest:command(['docker','cp',str(path),'deepep_test:'+str(path)],60)
 command(['docker','exec','deepep_test','python3','-B',str(ROOT/'extract_prepared.py')],100)
 result=json.loads(command(['docker','exec','deepep_test','bash','-c','. '+CANN+'/set_env.sh >/dev/null 2>&1 && exec python3 -B '+str(ROOT/'verify_server.py')],150))
 result['container_id']=container['Id'];print(json.dumps(result))

if __name__=='__main__':main()

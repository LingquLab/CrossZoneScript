"""Copy only test scripts; keep the previously validated business artifacts unchanged."""
from pathlib import Path
import hashlib,json,subprocess
ROOT=Path(__file__).parent

def command(argv,timeout=20):
 p=subprocess.run(argv,capture_output=True,text=True,timeout=timeout)
 assert p.returncode==0,p.stderr[-1800:]
 return p.stdout

def main():
 cfg=json.loads((ROOT/'deployment-input.json').read_text())
 c=json.loads(command(['docker','inspect','deepep_test']))[0]
 assert c['State']['Running'] and c['HostConfig']['NetworkMode']=='host'
 command(['docker','exec','deepep_test','mkdir','-p',str(ROOT)])
 for name,digest in cfg['script_hashes'].items():
  assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==digest,name
  command(['docker','cp',str(ROOT/name),'deepep_test:'+str(ROOT/name)])
 r=json.loads(command(['docker','exec','deepep_test','bash','-c','. /usr/local/Ascend/cann-9.3.0.P257/set_env.sh >/dev/null 2>&1 && exec python3 '+str(ROOT/'verify_server.py')],110))
 r.update(container_id=c['Id'],existing_artifacts_reused=True)
 print(json.dumps(r))

if __name__=='__main__':main()

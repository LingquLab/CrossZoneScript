"""Start the verified m128 case after recovery confirmed no preceding launch."""
from pathlib import Path
import hashlib,json,subprocess
from datetime import datetime,timezone
import prepare
from environment_smoke import remote_source


def command_source():
 source=remote_source();digest=hashlib.sha256(source.encode()).hexdigest()
 return '''import pathlib,json,hashlib,subprocess
root=pathlib.Path(ROOT_VALUE);ready=json.loads((root/'offline-state.json').read_text())
assert ready['pass_'] and ready['commit']=='409f609c672d16b368ea97001daa91b7e8c94012' and ready['world']==64
previous=root/'environment-smoke-state.json'
if previous.is_file():
 state=json.loads(previous.read_text());assert state.get('pass_') and state['stage']=='environment_case_passed','Existing m128 run requires recovery; do not replay'
 if 'case' in state:state['case'].pop('round_max_us',None)
 print(json.dumps(state))
else:
 source=SOURCE_VALUE;assert hashlib.sha256(source.encode()).hexdigest()==DIGEST_VALUE
 path=root/'environment_smoke_bastion.py';path.write_text(source)
 p=subprocess.run(['python3','-B',str(path)],capture_output=True,text=True,timeout=2700)
 assert p.stdout.strip(),'No m128 controller summary: '+p.stderr[-1200:]
 print(json.dumps(json.loads(p.stdout)))
'''.replace('ROOT_VALUE',repr(prepare.ROOT)).replace('SOURCE_VALUE',repr(source)).replace('DIGEST_VALUE',repr(digest))


def main():
 candidate=Path('C:/Windows/System32/OpenSSH/ssh.exe')
 import shutil
 p=subprocess.run([str(candidate) if candidate.is_file() else shutil.which('ssh'),'-T','-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8','-o','ServerAliveInterval=15','-o','ServerAliveCountMax=3','-p','8120','root@7.221.134.132','python3 -B -'],input=command_source(),capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=2740)
 if p.returncode:raise RuntimeError('m128 restart transport failed; recover before retry: '+p.stderr[-900:])
 result=json.loads(p.stdout);prepare.WORK.mkdir(parents=True,exist_ok=True);(prepare.WORK/'environment-smoke-state.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
 print(json.dumps(result));return 0 if result.get('pass_') else 1

if __name__=='__main__':raise SystemExit(main())

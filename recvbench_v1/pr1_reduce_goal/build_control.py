"""Fetch and compile the pinned full integration revision in a fresh private root."""
import argparse,hashlib,json,os,shlex,shutil,subprocess
from pathlib import Path
COMMIT='f14e5a51c58805e8cc6af0d3cf2cc99847a5e5bc'
def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True);args=json.loads(p.parse_args().args_file.read_text());assert args=={'commit':COMMIT,'host':'ep64-63'}
 saved=Path.cwd()/'rbp-reduce-build-r1';saved.mkdir(exist_ok=False);repo=saved/'project';repo.mkdir();git=shutil.which('git');assert git
 def gitrun(argv,timeout=120):
  p=subprocess.run([git,'-c','core.longpaths=true','-C',str(repo),*argv],capture_output=True,timeout=timeout)
  assert p.returncode==0,'Git preparation failed; detailed diagnostics remain Green-local'
  return p.stdout
 gitrun(['init']);gitrun(['remote','add','origin','https://github.com/LingquLab/DeepGEMM-Ascend.git']);gitrun(['fetch','--depth=1','origin','refs/heads/codex/pr3-recv-block-vector-pipeline-20261217'])
 assert gitrun(['rev-parse','FETCH_HEAD']).decode().strip()==COMMIT
 payload=gitrun(['archive','--format=tar.gz',COMMIT],60);(saved/'source.tar.gz').write_bytes(payload)
 native=Path(os.environ.get('WINDIR',r'C:\Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(native) if native.is_file() else shutil.which('ssh');assert ssh
 guest=(Path(__file__).parent/'build_guest.py').read_text();compile(guest,'build_guest','exec')
 cmd=shlex.join(['runc','--root','/run/pr3-portable-state','exec','deepep-tilexr-pr3','bash','-c','source "$1"; shift; exec "$@"','pr1-build','/tmp/codex-pr3-fw1-d7a9c0e-ep64-bs256-t1-20261216/env.sh','/opt/pr3/venv/bin/python3','-c',guest])
 p=subprocess.run([ssh,'-T','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=10',args['host'],cmd],input=payload,capture_output=True,timeout=1650)
 (saved/'ssh.stdout').write_bytes(p.stdout);(saved/'ssh.stderr').write_bytes(p.stderr);(saved/'execution.json').write_text(json.dumps(dict(exit=p.returncode)))
 records=[]
 for line in p.stdout.decode(errors='replace').splitlines():
  try:records.append(json.loads(line))
  except ValueError:pass
 if p.returncode or not records:
  lines=[s[:900] for s in p.stderr.decode(errors='replace').splitlines() if s.strip() and not s.startswith('Authorized users only.')]
  raise RuntimeError(json.dumps(dict(phase='merged-offline-build',exit=p.returncode,errors=lines[-5:],npu_workload_started=False)))
 result=records[-1];assert result['status']=='PASS' and result['commit']==COMMIT and not result['npu_workload_started'];(saved/'result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
if __name__=='__main__':main()

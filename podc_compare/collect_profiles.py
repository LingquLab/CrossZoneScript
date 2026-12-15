"""Collect/merge profiles in green, then save the verified bundle on the green PC."""
import base64,hashlib,json,shlex
from pathlib import Path
from transport import WORK,ROOT,jump,run,ssh_program

def main():
 raise RuntimeError('Disabled by user: never gather or merge all-rank profiling; collect only Rank0.')
 data=(Path(__file__).parent/'collect_profiles_bastion.py').read_bytes();source='import base64,pathlib,json\np=pathlib.Path('+repr(ROOT+'/collect_profiles_bastion.py')+');p.write_bytes(base64.b64decode('+repr(base64.b64encode(data).decode())+'))\nprint(json.dumps(dict(pass_=True)))\n';jump(source,20)
 source='import subprocess,sys\np=subprocess.run(["python3",'+repr(ROOT+'/collect_profiles_bastion.py')+'],capture_output=True,text=True,timeout=580)\nsys.stdout.write(p.stdout)\nsys.stderr.write(p.stderr)\nraise SystemExit(p.returncode)\n'
 r=jump(source,600)
 code='import sys,pathlib; sys.stdout.buffer.write(pathlib.Path('+repr(r['archive'])+').read_bytes())'
 payload=run([ssh_program(),'-T','-o','BatchMode=yes','-p','8120','root@7.221.134.132','python3 -c '+shlex.quote(code)],180)
 assert hashlib.sha256(payload).hexdigest()==r['archive_sha256']
 folder=WORK/'profiling';folder.mkdir(exist_ok=True);target=folder/Path(r['archive']).name;target.write_bytes(payload)
 r['pc_archive']=str(target);(folder/'collection-state.json').write_text(json.dumps(r,indent=2),encoding='utf-8');print(json.dumps(r))

if __name__=='__main__':main()

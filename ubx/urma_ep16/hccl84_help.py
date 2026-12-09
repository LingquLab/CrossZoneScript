"""Read installed HCCL Test help/build targets on .84; no collective launch."""
import argparse,json,os,shlex,shutil,subprocess
from pathlib import Path

REMOTE=r'''
import json,pathlib,re,subprocess
root=pathlib.Path('/usr/local/Ascend/cann-9.2.T101/tools/hccl_test')
command='source /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null 2>&1\nexport PATH=/usr/local/mpich-3.2.1/bin:$PATH\nexport LD_LIBRARY_PATH=/usr/local/mpich-3.2.1/lib:${LD_LIBRARY_PATH:-}\nexec '+str(root/'bin/reduce_test')+' --help'
r=subprocess.run(['bash','-lc',command],capture_output=True,text=True,timeout=25)
saved=pathlib.Path('/root/ubx-ep16-urma-84-topology');(saved/'hccl-test-help.txt').write_text(r.stdout+r.stderr)
cmake=(root/'CMakeLists.txt').read_text(errors='replace')
text=(r.stdout+r.stderr).splitlines()
flags=[s.strip()[:140] for s in text if re.search(r'(^\s*-[a-z]|aiv_only|usage|algorithm)',s,re.I)]
targets=[s.strip()[:140] for s in cmake.splitlines() if re.search(r'all_reduce_test|add_executable|MPI|mpicxx',s)]
out={'help_exit':r.returncode,'flags':flags[:10],'build':targets[:5],
 'entries':[p.name for p in root.iterdir()][:12],
 'sources':[p.name for p in (root/'src').glob('*')][:8],
 'bins':[p.name for p in (root/'bin').glob('*')][:8]}
encoded=json.dumps(out,separators=(',',':'));assert len(encoded.encode())<2200
print(encoded)
'''

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file');p.parse_args()
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
 ssh=str(win) if win.exists() else shutil.which('ssh')
 r=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',
  'root@90.90.93.84',shlex.join(['python3','-'])],input=REMOTE.encode(),capture_output=True,timeout=45)
 Path('urma-ep16-84-hccl-help.green.log').write_bytes(r.stdout+r.stderr);assert r.returncode==0
 print(json.dumps(json.loads(r.stdout),separators=(',',':')))

if __name__=='__main__':main()

"""Build only the installed official AllReduce test in an isolated directory; do not launch NPUs."""
import argparse,json,os,shlex,shutil,subprocess
from pathlib import Path

REMOTE=r'''
import json,pathlib,re,shlex,subprocess
source=pathlib.Path('/usr/local/Ascend/cann-9.2.T101/tools/hccl_test')
folder=pathlib.Path('/root/ubx-hccl-qualification-84');folder.mkdir(exist_ok=True)
build=folder/'tool-build';log=folder/'tool-build.log'
environment='source /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null 2>&1\nexport MPI_HOME=/usr/local/mpich-3.2.1\nexport PATH="$MPI_HOME/bin:$PATH"\nexport LD_LIBRARY_PATH="$MPI_HOME/lib:${LD_LIBRARY_PATH:-}"\n'
def call(argv,timeout=150):
 with log.open('ab') as out:
  return subprocess.run(['bash','-lc',environment+'exec '+shlex.join(argv)],stdout=out,stderr=subprocess.STDOUT,timeout=timeout).returncode
configured=call(['cmake','-S',str(source),'-B',str(build),'-DMPI_HOME=/usr/local/mpich-3.2.1',
 '-DCMAKE_CXX_COMPILER=/usr/local/mpich-3.2.1/bin/mpicxx','-DCMAKE_C_COMPILER=/usr/local/mpich-3.2.1/bin/mpicc'])
target=False;compiled=None;binary=None
if configured==0:
 help_result=subprocess.run(['cmake','--build',str(build),'--target','help'],capture_output=True,text=True,timeout=15)
 (folder/'tool-targets.txt').write_text(help_result.stdout+help_result.stderr)
 target=bool(re.search(r'\ball_reduce_test\b',help_result.stdout))
 if target:
  compiled=call(['cmake','--build',str(build),'--target','all_reduce_test','-j8'],240)
  matches=[p for p in build.rglob('all_reduce_test') if p.is_file()]
  if compiled==0 and matches:binary=str(matches[0])
help_text=pathlib.Path('/root/ubx-ep16-urma-84-topology/hccl-test-help.txt').read_text(errors='replace')
old=[]
for root in pathlib.Path('/root').glob('ubx*'):
 if not root.is_dir() or root==folder:continue
 for pattern in ('*hccl*.log','*qualif*.json','*/*hccl*.log','*/*qualif*.json','*qualif*/record.json'):
  old.extend(str(p) for p in root.glob(pattern) if p.is_file())
old=sorted(set(old))
details={'configure_exit':configured,'all_reduce_target':target,'compile_exit':compiled,'binary':binary,
 'help':help_text,'existing_record_candidates':old,'sources':[str(p.relative_to(source)) for p in (source/'opbase_test').glob('*')][:24]}
(folder/'prepare.json').write_text(json.dumps(details))
output={'configure_exit':configured,'all_reduce_target':target,'compile_exit':compiled,'binary':binary,
 'usage':help_text[:1100],'record_candidates':old[:3],'candidate_count':len(old)}
encoded=json.dumps(output,separators=(',',':'));assert len(encoded.encode())<2200
print(encoded)
assert configured==0 and (not target or compiled==0)
'''

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file');p.parse_args()
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
 ssh=str(win) if win.exists() else shutil.which('ssh')
 r=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',
  'root@90.90.93.84',shlex.join(['python3','-'])],input=REMOTE.encode(),capture_output=True,timeout=430)
 Path('urma-ep16-84-hccl-prepare.green.log').write_bytes(r.stdout+r.stderr)
 assert r.returncode==0,'official test build failed; local evidence retained'
 print(json.dumps(json.loads(r.stdout),separators=(',',':')))

if __name__=='__main__':main()

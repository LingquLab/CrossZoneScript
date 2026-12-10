"""Validate exact P0 source synchronization header on isolated host184 runtime."""
import hashlib, pathlib, subprocess, sys
from transport import find_ssh
REV = 'c2743cc8a5250bd905aec1fae7fd242c65f5e5b2'
HEADER_SHA = 'bf01f3ffecf5451dd91c6592ec295da8be9a8e67ea052e9519e7e28323c018a4'
repo=pathlib.Path('p0-published-source')
assert not repo.exists()
p=subprocess.run(['git','clone','--no-checkout','--depth','1','--branch','personal/l00826879-ep16-fused-rdma','https://github.com/qizhiliu0639/DeepEP.git',str(repo)],capture_output=True,timeout=180)
assert p.returncode==0, 'Candidate fetch failed; no launch'
assert subprocess.check_output(['git','-C',str(repo),'rev-parse','HEAD'],text=True).strip()==REV, 'Branch moved; no launch'
header=subprocess.check_output(['git','-C',str(repo),'show',REV+':deep_ep/include/deep_ep/impls/ep/dispatch_ep16.hpp']).decode()
assert hashlib.sha256(header.encode()).hexdigest()==HEADER_SHA
here=pathlib.Path(__file__).parent
remote='published_header='+repr(header)+'\n'+(here/'p0_occupancy_helpers.py').read_text()+'\n'+(here/'p0_source_sync512184_remote.py').read_text()
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=remote,text=True,capture_output=True,timeout=1100)
print(p.stdout.strip())
if p.returncode:
 print('P0 validation failed; inspect receipt before retrying. '+p.stderr[-500:],file=sys.stderr)
 raise SystemExit(1)

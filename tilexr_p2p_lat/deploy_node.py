"""Deploy and verify the private CPU-built benchmark bundle without device initialization."""
import hashlib,io,json,os,subprocess,sys,tarfile
from pathlib import Path
root=Path('/dev/shm/tilexr-p2plat-162582-4abdd6b8-v1')
existing=root.exists()
if not existing:
 root.mkdir(exist_ok=False)
 with tarfile.open(fileobj=io.BytesIO(sys.stdin.buffer.read()),mode='r:gz') as archive:archive.extractall(root,filter='data')
r=json.loads((root/'prepare.json').read_text())
assert r['revision']=='162582b7a40c9b1b2fe972e07b14c0ecc219754b' and r['status']=='PREPARED'
for name,digest in r['sha256'].items():assert hashlib.sha256((root/'install'/name).read_bytes()).hexdigest()==digest
command='''set -eu
source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
if [ -x "$toolchain-g++" ]; then
 stdlib=$("$toolchain-g++" -print-file-name=libstdc++.so.6)
 export LD_LIBRARY_PATH="$(dirname "$stdlib"):$LD_LIBRARY_PATH"
fi
export LD_LIBRARY_PATH="$PWD/install/lib:$LD_LIBRARY_PATH"
ldd install/bin/tilexr_ep16_comm_bench
install/bin/tilexr_ep16_comm_bench --dry-run --suite p2p_lat --direction both --p2p-senders 1 --ub-buffers 2
'''
p=subprocess.run(['bash','-c',command],cwd=root,capture_output=True,text=True,timeout=30)
(root/'deploy-ldd.log').write_text(p.stdout+p.stderr)
valid=p.returncode==0 and 'not found' not in p.stdout and str(Path('/usr/local/Ascend/ascend-toolkit/latest').resolve())==r['sdk']
version=Path('/usr/local/Ascend/driver/version.info')
r.update(existing=existing,cpu_preflight_exit=p.returncode,status='PREPARED' if valid else 'PREFLIGHT_FAILED',driver_version=[x for x in version.read_text().splitlines() if x.startswith('Version=')] if version.exists() else [])
print(json.dumps(r))
if not valid:raise SystemExit(1)

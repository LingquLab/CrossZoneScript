"""Runs on jump host with cfg injected by prepare.py."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import shlex
import subprocess

root=cfg['root']
def remote(i,cmd,data=None):
    remote=shlex.join(['docker','exec','-i','deepep_test','bash','-lc',cmd])
    result=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8',
                           'root@'+cfg['hosts'][i],remote], input=data or b'',capture_output=True,timeout=105)
    if result.returncode:
        raise RuntimeError('command failed')
    return result.stdout

blob=remote(0,'cd '+root+' && tar czf - src device.o artifacts.sha256 revision.txt')
digest=hashlib.sha256(blob).hexdigest()

def deploy(i):
    step='stage'
    try:
        if i:
            remote(i,f"""set -e
mkdir {root}
cd {root}
mkdir tmp
cat > deployment.tgz
echo '{digest}  deployment.tgz' | sha256sum -c -
tar xzf deployment.tgz
""",blob)
        step='check'
        remote(i,f"""set -e
cd {root}
export TMPDIR="$PWD/tmp" PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1
test "$(cat revision.txt)" = "{cfg['sha']}"
echo '{cfg['manifest']}  artifacts.sha256' | sha256sum -c -
sha256sum -c artifacts.sha256
source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null
cd src
export PYTHONPATH="$PWD"
/usr/local/python3.12.13/bin/python3 -B - <<'PY' > ../dry-run.log 2>&1
import deep_gemm,torch,torch_npu,shutil
from pathlib import Path
assert Path(deep_gemm._C.__file__).resolve().parent == Path.cwd()/'deep_gemm'
assert hasattr(deep_gemm._C, '_dispatch_baseline')
assert shutil.disk_usage('.').free > 1024**3
PY
""")
        return 'OK'
    except Exception:
        return step+'_failed'

with ThreadPoolExecutor(max_workers=8) as pool:
    results=list(pool.map(deploy,range(8)))
print(json.dumps(dict(verified_nodes=results.count('OK'),nodes=results,package=digest)))

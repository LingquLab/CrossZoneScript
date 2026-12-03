"""Resume unstarted URMA payload cases under the user's idle-server condition."""
import json,pathlib,subprocess
from common import emit,scp
root=pathlib.Path(r'D:\7_server_check\crose-zone\TileXR-UBX-d54f5ef206e8')
base='/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69/tilexr-ep16-batch-93ae1be5cb0f/perf-20261203-01'
work=pathlib.Path.cwd()/'ep16-urma-perf-resume';work.mkdir()
p=pathlib.Path(__file__).with_name('ep16_urma_perf_resume_remote.py')
scp('90.90.93.86',p,base+'/'+p.name,'ep16-perf-resume-upload')
command=['cmd.exe','/d','/c',str(root/'tssh/tssh.cmd'),'-C','ep16compile','-c',
 'ep16-recompile-93ae1be5cb0f/clusters.json','-I','--timeout','1200','--','bash','-s']
script='set -eu\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1\nexec /usr/bin/python3 '+base+'/ep16_urma_perf_resume_remote.py '+base+'\n'
r=subprocess.run(command,input=script.encode(),capture_output=True,timeout=1230)
(work/'test.stdout').write_bytes(r.stdout);(work/'test.stderr').write_bytes(r.stderr)
emit({'exit_code':r.returncode,'output':r.stdout.decode(errors='replace')[-24000:]})
assert r.returncode==0,'resume did not complete; inspect saved effects before further work'

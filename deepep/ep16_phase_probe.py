"""Deploy isolated diagnostic files beside the frozen candidate without changing its source or artifacts."""
import json,pathlib,subprocess
from common import scp
root=pathlib.Path(r'D:\7_server_check\crose-zone\TileXR-UBX-d54f5ef206e8')
work=pathlib.Path.cwd()/'ep16-phase-probes-v2';work.mkdir()
base='/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69/tilexr-ep16-batch-7081ebe3e853/phase-probes-v2'
def remote(script,label,timeout):
 argv=['cmd.exe','/d','/c',str(root/'tssh/tssh.cmd'),'-C','ep16compile','-c','ep16-recompile-93ae1be5cb0f/clusters.json','-I','--timeout',str(timeout),'--','bash','-s']
 r=subprocess.run(argv,input=script.encode(),capture_output=True,timeout=timeout+30)
 (work/(label+'.stdout')).write_bytes(r.stdout);(work/(label+'.stderr')).write_bytes(r.stderr)
 print(json.dumps({'stage':label,'exit_code':r.returncode,'output':r.stdout.decode(errors='replace')[-26000:]},ensure_ascii=True),flush=True)
 assert r.returncode==0,label+' failed; inspect retained effects without replay'
remote('set -eu\nmkdir '+base+'\n','mkdir',30)
for name in ('ep16_phase_kernel.cpp','ep16_phase_host.cpp','ep16_phase_remote.py'):
 scp('90.90.93.86',pathlib.Path(__file__).with_name(name),base+'/'+name,'phase-upload-'+name)
remote('set -eu\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1\nexec /usr/bin/python3 '+base+'/ep16_phase_remote.py '+base+'\n','phases',1450)

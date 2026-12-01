"""Upload only the operational controller and run foreground tests; keep code baseline unchanged."""
import json
from pathlib import Path
import subprocess
import sys

root='/root/ubx-intra-forward-aebbbdff8495'
ssh=['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','root@90.90.93.83']
p=subprocess.run(['scp','-o','BatchMode=yes',str(Path(__file__).with_name('remote_run.py')),
                  'root@90.90.93.83:'+root+'/remote_run.py'],capture_output=True,timeout=30)
assert p.returncode==0, 'controller upload failed'
script='set -e\n. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh\nexport LD_LIBRARY_PATH='+root+'/install/lib:'+root+'/install/lib64:${LD_LIBRARY_PATH:-}\npython3 '+root+'/remote_run.py >'+root+'/test.stdout.log 2>'+root+'/test.stderr.log\n'
p=subprocess.run(ssh+['bash','-s'],input=script.encode(),capture_output=True,timeout=700)
read='python3 - '+root
remote="""import json,sys
from pathlib import Path
r=Path(sys.argv[1])
print(json.dumps({n:(r/n).read_text(errors='replace')[-24000:] for n in ('test.stdout.log','test.stderr.log') if (r/n).is_file()}))
"""
saved=subprocess.run(ssh+[read],input=remote.encode(),capture_output=True,timeout=30)
print(json.dumps({'exit':p.returncode,'saved_output':saved.stdout.decode(errors='replace'),
                  'ssh_error':p.stderr.decode(errors='replace')[-1000:]}))
sys.exit(p.returncode)

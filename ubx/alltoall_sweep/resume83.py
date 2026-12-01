"""Stop the identified respawning workload and resume only missing measurement cohorts."""
import json
from pathlib import Path
import subprocess
import sys

revision=json.loads(Path(__file__).with_name('config.json').read_text())['revision']
root='/root/ubx-alltoall-'+revision[:12]
ssh=['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','root@90.90.93.83']
for name in ('remote_sweep.py','stop_observed_launcher.py'):
    p=subprocess.run(['scp','-o','BatchMode=yes',str(Path(__file__).with_name(name)),
                      'root@90.90.93.83:'+root+'/'],capture_output=True,timeout=30)
    assert p.returncode==0,'operational script upload failed'
script=Path(__file__).with_name('remote_resume.sh').read_text().encode()
p=subprocess.run(ssh+['bash','-s','--',root,revision],input=script,capture_output=True,timeout=1500)
print(json.dumps({'root':root,'exit':p.returncode,'stdout':p.stdout.decode(errors='replace')[-52000:],
                  'stderr':p.stderr.decode(errors='replace')[-2500:]}))
sys.exit(p.returncode)

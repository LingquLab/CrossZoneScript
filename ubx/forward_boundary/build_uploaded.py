"""Compile already uploaded archives; preserve LF bytes over Windows OpenSSH stdin."""
import json
from pathlib import Path
import subprocess
import sys

revision='aebbbdff8495557db896c9e78eddb6ec30447b0e'
root='/root/ubx-intra-forward-'+revision[:12]
script=Path(__file__).with_name('remote_build.sh').read_text().encode()
p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','root@90.90.93.83',
                  'bash','-s','--',root,revision],input=script,capture_output=True,timeout=900)
print(json.dumps({'root':root,'revision':revision,'exit':p.returncode,
                  'result':p.stdout.decode(errors='replace')[-14000:],
                  'ssh_error':p.stderr.decode(errors='replace')[-1000:]}))
sys.exit(p.returncode)

"""Run a chosen pair range in foreground and return only the compact saved result."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--args-file',type=Path,required=True)
args=json.loads(parser.parse_args().args_file.read_text())
start,stop=int(args['start']),int(args['stop'])
assert 0<=start<stop<=16
root='/root/ubx-fanin-2de658b73a4b'
label='pairs-'+str(start)+'-'+str(stop)
script='set -e\n. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1\nexport LD_LIBRARY_PATH=/root/ubx-firsttwo-8313b9fb95d0/install/lib:/root/ubx-firsttwo-8313b9fb95d0/install/lib64:${LD_LIBRARY_PATH:-}\npython3 '+root+'/remote_sweep.py '+str(start)+' '+str(stop)+' >'+root+'/'+label+'.stdout.log 2>'+root+'/'+label+'.stderr.log\npython3 -c \'import pathlib; print(pathlib.Path("'+root+'/verified-'+label+'.json").read_text())\'\n'
p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','root@90.90.93.188','bash -s'],input=script.encode(),capture_output=True,timeout=1200)
Path('fanin-'+label+'.stdout.log').write_bytes(p.stdout)
Path('fanin-'+label+'.stderr.log').write_bytes(p.stderr)
print(json.dumps({'exit':p.returncode,'result':json.loads(p.stdout.decode()) if p.returncode==0 else None,'error':p.stderr.decode(errors='replace')[-1000:]},separators=(',',':')))
raise SystemExit(p.returncode)

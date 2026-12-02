"""Upload the bounded occupancy recheck controller and resume only incomplete split-eight cohorts."""
from pathlib import Path
import subprocess
import sys

root='/root/ubx-split8-c49ed6792b23'
source=Path(__file__).parent
subprocess.run(['scp','-o','BatchMode=yes','-o','ConnectTimeout=10',str(source/'remote_run.py'),'root@90.90.93.188:'+root+'/remote_run.py'],check=True,capture_output=True,timeout=45)
subprocess.run([sys.executable,str(source/'run188.py')],check=True,timeout=880)

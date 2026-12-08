"""Launch a bounded formal phase; no automatic replay of completed cases."""
import json,subprocess
from pathlib import Path
from transport import find_ssh
def run(profile,size):
 assert profile=='pair_fold' and size==7168
 prefix=find_ssh('90.90.93.79');root='/root/ubx-sixpeer-e5c3f2fc/scripts-priority-7k16k-firstpass'
 p=subprocess.run([*prefix,'mkdir '+root],capture_output=True,timeout=20);assert p.returncode==0
 for name in ['health.py','remote_priority_first.py']:
  p=subprocess.run([*prefix,'cat > '+root+'/'+name],input=Path(__file__).with_name(name).read_text(),text=True,capture_output=True,timeout=30);assert p.returncode==0
 p=subprocess.run([*prefix,'python3 '+root+'/remote_priority_first.py '+profile+' '+str(size)],text=True,capture_output=True,timeout=25000)
 Path('priority-7k16k-firstpass.stdout').write_text(p.stdout);Path('priority-7k16k-firstpass.stderr').write_text(p.stderr)
 assert p.returncode==0,'Formal phase failed; inspect saved evidence without replay'
 print(json.dumps(json.loads(p.stdout)))
if __name__=='__main__':run('pair_fold',7168)

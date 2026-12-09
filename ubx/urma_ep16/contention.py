"""Observe NPU contention and previously identified launcher processes without signals."""
import argparse,json,os,shlex,shutil,subprocess
from pathlib import Path
from occupancy import REMOTE as OCCUPANCY_REMOTE

REMOTE=OCCUPANCY_REMOTE[:OCCUPANCY_REMOTE.index('first=sample();')]+r'''
tracked=json.loads(sys.argv[1]);observations=[];chains=[];seen=set()
for index in range(8):
 row=sample()
 observations.append({'sample':index,'busy':[d for d in row['devices'] if d['state']=='busy'],
   'unknown':[d['device'] for d in row['devices'] if d['state']=='unknown']})
 for chain in row['chains']:
  key=tuple((p['pid'],p.get('start')) for p in chain)
  if key not in seen and len(chains)<16:chains.append(chain);seen.add(key)
 if index<7:time.sleep(2)
launchers=[]
for expected in tracked:
 row=process(expected['pid']);row['identity_matches']=row.get('start')==expected['start']
 if row['identity_matches']:
  try:
   argv=(proc/str(expected['pid'])/'cmdline').read_bytes().split(b'\0')
   # Return executable and script paths only, never flags, values or inline shell commands.
   row['executable']=pathlib.Path(argv[0].decode(errors='replace')).name
   row['scripts']=[value.decode(errors='replace')[:256] for value in argv[1:]
     if value.startswith(b'/') and value.endswith((b'.py',b'.sh'))][:3]
  except OSError:row['cmdline_unavailable']=True
 launchers.append(row)
print(json.dumps({'observations':observations,'chains':chains,'tracked_launchers':launchers}))
'''

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
 args=json.loads(p.parse_args().args_file.read_text(encoding='utf-8'))
 tracked=args['tracked'];assert len(tracked)<=4
 for row in tracked:assert isinstance(row['pid'],int) and row['pid']>1 and row['start'].isdigit()
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
 ssh=str(win) if win.exists() else shutil.which('ssh')
 result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',
  'root@90.90.93.188',shlex.join(['python3','-',json.dumps(tracked)])],input=REMOTE.encode(),capture_output=True,timeout=65)
 Path('urma-ep16-contention.green.log').write_bytes(result.stdout+result.stderr)
 assert result.returncode==0
 print(json.dumps(json.loads(result.stdout),separators=(',',':')))

if __name__=='__main__':main()

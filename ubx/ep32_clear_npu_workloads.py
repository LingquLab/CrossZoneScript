"""User-authorized cleanup of current NPU workloads, with PID identity checks."""
import argparse
import concurrent.futures
import json
import pathlib
import subprocess

from ep32_run_bounded_phase import REVISION
from ssh_login import is_selected_green, ssh_options

parser = argparse.ArgumentParser()
parser.add_argument('--args-file', required=True)
args = json.loads(pathlib.Path(parser.parse_args().args_file).read_text())
read_only = args.get('read', False)
assert type(read_only) is bool
attempt = args.get('attempt', 1)
assert type(attempt) is int and 1 <= attempt <= 10
if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
inventory = json.loads(pathlib.Path(__file__).with_name('ep32_dispatch_env_list.json').read_text())
assert inventory['version'] == 1 and inventory['defaults']['devices'] == list(range(16))
assert [entry['host'] for entry in inventory['environments']] == ['90.90.93.86', '90.90.93.83']
remote = r'''
import json,os,pathlib,re,signal,subprocess,sys,time
root=pathlib.Path(sys.argv[1]); read_only=sys.argv[2]=='read'; attempt=int(sys.argv[3])
label='authorized-npu-cleanup-'+format(attempt,'02d')
record=root/(label+'.json'); claim=root/(label+'.claim')
devices=list(map(int,sys.argv[4:])); assert devices==list(range(16))
if read_only:
 print(record.read_text()); raise SystemExit(0)
with claim.open('x') as stream:stream.write('Explicit user authorization: clear other NPU workloads for EP32 tests.\n')
def collect():
 rows=[]
 for device in devices:
  try:
   p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=2)
   pids=sorted(set(map(int,re.findall(r'Process id\s*:\s*(\d+)',p.stdout)))) if p.returncode==0 else []
   known=p.returncode==0 and bool(pids or 'No process in device.' in p.stdout)
  except subprocess.TimeoutExpired:pids=[];known=False
  rows.append({'device':device,'pids':pids,'known':known})
 return rows
def identity(pid):
 try:
  path=pathlib.Path('/proc')/str(pid)
  text=(path/'stat').read_text(); fields=text[text.rfind(')')+2:].split()
  return {'pid':pid,'start':int(fields[19]),'state':fields[0],'ppid':int(fields[1]),'name':pathlib.Path(os.readlink(path/'exe')).name}
 except (FileNotFoundError,ProcessLookupError):return None
def signal_same(original,number):
 fd=None
 try:
  if hasattr(os,'pidfd_open') and hasattr(signal,'pidfd_send_signal'):fd=os.pidfd_open(original['pid'],0)
  current=identity(original['pid'])
  if current is None or current['start']!=original['start'] or current['state']=='Z':return False
  if fd is not None:signal.pidfd_send_signal(fd,number)
  else:os.kill(original['pid'],number)
  return True
 except ProcessLookupError:return False
 finally:
  if fd is not None:os.close(fd)
before=collect(); ids=sorted({pid for row in before for pid in row['pids']})
original=[value for pid in ids if (value:=identity(pid)) is not None]
protected={'init','systemd','sshd','ssh','bash','sh','zsh','npu-smi','ascend-dmi','ascend_monitor','davinci_manager'}
blocked=[value for value in original if value['pid'] in (0,1,os.getpid(),os.getppid()) or value['name'] in protected]
full={'revision':root.name,'before':before,'original':original,'protected':blocked,'term':[],'kill':[]}
record.write_text(json.dumps(full))
if not blocked and all(row['known'] for row in before):
 for process in original:
  if signal_same(process,signal.SIGTERM):full['term'].append(process['pid'])
 record.write_text(json.dumps(full))
 deadline=time.monotonic()+10
 while time.monotonic()<deadline:
  alive=[p for p in original if (now:=identity(p['pid'])) is not None and now['start']==p['start'] and now['state']!='Z']
  if not alive:break
  time.sleep(0.5)
 for process in original:
  if signal_same(process,signal.SIGKILL):full['kill'].append(process['pid'])
 record.write_text(json.dumps(full))
 deadline=time.monotonic()+45; stable=0
 while time.monotonic()<deadline:
  after=collect()
  stable=stable+1 if all(row['known'] and not row['pids'] for row in after) else 0
  if stable==2:break
  time.sleep(min(5,max(0,deadline-time.monotonic())))
else:after=before;stable=0
left=sorted({pid for row in after for pid in row['pids']})
left_details=[value for pid in left if (value:=identity(pid)) is not None]
full.update({'after':after,'remaining':left_details,'stable_idle':stable==2})
record.write_text(json.dumps(full))
summary={'term':len(full['term']),'kill':len(full['kill']),'idle':sum(row['known'] and not row['pids'] for row in after),'unknown':sum(not row['known'] for row in after),'protected':len(blocked),'remaining':len(left),'stable_idle':stable==2,'left':[[p['pid'],p['name'][:35]] for p in left_details[:2]]}
(root/(label+'-summary.json')).write_text(json.dumps(summary,separators=(',',':')))
print(json.dumps(summary,separators=(',',':')))
'''
# Reading the compact receipt never sends a signal, even after a failed cleanup.
remote = remote.replace("print(record.read_text()); raise SystemExit(0)",
                        "print((root/(label+'-summary.json')).read_text()); raise SystemExit(0)")


def run(entry):
    host = entry['host']
    shell = '. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh\n'
    shell += "python3 - \"$@\" <<'PY'\n" + remote + '\nPY\n'
    p = subprocess.run(['ssh', *ssh_options(), 'root@' + host, 'bash', '-s', '--',
                        '/root/deepep-rdma-' + REVISION[:12], 'read' if read_only else 'clean', str(attempt),
                        *map(str, inventory['defaults']['devices'])],
                       input=shell.encode(), capture_output=True, timeout=240)
    pathlib.Path('ep32-authorized-cleanup-' + host + ('-read' if read_only else '') + '.log').write_bytes(p.stdout + p.stderr)
    assert p.returncode == 0, 'Read saved cleanup evidence; do not replay signals'
    return {'host':host, **json.loads(p.stdout)}


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    results = list(pool.map(run, inventory['environments']))
output = json.dumps({'cleanup':results}, separators=(',', ':'))
assert len(output.encode()) <= 650
pathlib.Path('ep32-authorized-cleanup-summary.json').write_text(output)
print(output)
raise SystemExit(0 if read_only or all(row['stable_idle'] for row in results) else 1)

"""Read bounded worker/plog evidence around one retained EP16 device failure."""
import argparse,json,os,re,shlex,shutil,subprocess
from pathlib import Path

REMOTE=r'''
import datetime,itertools,json,pathlib,re,sys
root=pathlib.Path(sys.argv[1]);revision=sys.argv[2];attempt=int(sys.argv[3])
assert (root/'build-revision').read_text().strip()==revision
percent=float(sys.argv[4]);tag='32p5' if percent==32.5 else '0'
label=sys.argv[5] if len(sys.argv)>5 else 'bs512-full-nda'+tag+'-urma-'+str(attempt)
assert re.fullmatch(r'bs512-full-(?:nda(?:0|32p5)-urma|rdma31\.5(?:-server79)?)-[0-9]+',label)
case=root/label
workers=[];timestamps=[];worker_mtimes=[];pids=set();pattern=re.compile(r'507046|error|exception|fault|timeout|failed|overflow|illegal|assert',re.I)
def clean(line):
 return re.sub(r'[\x00-\x1f\x7f]',' ',line).replace(str(root),'<run>')[:420]
for path in sorted(case.glob('rank*/worker.log')):
 assert path.stat().st_size<8*1024*1024
 worker_mtimes.append(path.stat().st_mtime)
 lines=path.read_text(errors='replace').splitlines()
 selected=[clean(line) for line in lines if pattern.search(line)]
 workers.append(dict(rank=int(path.parent.name[4:]),errors=selected[-4:]))
 for line in lines:
  found=re.search(r'(\d{4}-\d\d-\d\d)[ T](\d\d:\d\d:\d\d)',line)
  if found:
   timestamps.append(datetime.datetime.strptime(' '.join(found.groups()),'%Y-%m-%d %H:%M:%S').timestamp());break
 for found in re.findall(r'\bPID[:= ]+(\d+)', '\n'.join(lines),re.I):pids.add(found)
ownership=case/'occupancy-initialized.json'
if ownership.is_file() and ownership.stat().st_size<65536:
 observed=json.loads(ownership.read_text())
 if observed.get('clean') and observed.get('worker_count')==16:
  pids.update(str(pid) for row in observed['devices'] for pid in row['pids'])
if not timestamps:timestamps=[(case/'rank8/worker.log').stat().st_mtime-600]
since=min(timestamps)-10;until=max(worker_mtimes)+15 if worker_mtimes else max(timestamps)+660
folders=[pathlib.Path('/root/ascend/log/run/plog'),pathlib.Path('/root/ascend/log/debug/plog')]
candidates=[]
for folder in folders:
 if not folder.is_dir():continue
 paths=(path for pid in sorted(pids) for path in itertools.islice(folder.glob('plog-'+pid+'_*.log'),8)) if pids else itertools.islice(folder.glob('*.log'),1024)
 for path in paths:
  if path.is_file() and since<=path.stat().st_mtime<=until:
   candidates.append(path)
selected_logs=[]
for path in sorted(set(candidates),key=lambda p:p.stat().st_mtime):
 with path.open('rb') as file:
  size=path.stat().st_size;file.seek(max(0,size-2*1024*1024));lines=file.read().decode(errors='replace').splitlines()
 if not any('ubx_dispatch' in line for line in lines):continue
 hits=[clean(line) for line in lines if re.search(r'\[ERROR\]|507046|AIC_ERROR|AIV_ERROR|aicore.*exception|vector.*exception|mte.*error|error.*pc|current.*pc',line,re.I)]
 if hits:
  priority=sum(bool(re.search(r'507046|AIC_ERROR|AIV_ERROR|aicore.*exception|vector.*exception',line,re.I)) for line in hits)
  names=[clean(line) for line in lines if re.search(r'kernel[_ ]?name|func[_ ]?name|ubx_dispatch_profile|ubx_round_barrier|ubx_round_profile',line,re.I)]
  selected_logs.append(dict(file=path.name,bytes=size,priority=priority,errors=hits[:40],kernel_evidence=names[-8:]))
full=dict(revision=revision,attempt=attempt,worker_errors=workers,window=[since,until],plog_candidates=len(candidates),plogs=selected_logs)
(case/'runtime-failure-evidence.json').write_text(json.dumps(full),encoding='utf-8')
summary=dict(revision=revision,attempt=attempt,rank8=next((row for row in workers if row['rank']==8),None),
 worker_error_ranks=sum(bool(row['errors']) for row in workers),plog_candidates=len(candidates),plogs=[])
ordered=sorted(selected_logs,key=lambda row:row['priority'],reverse=True)
summary['matching_worker_plogs']=len(ordered)
for index,row in enumerate(ordered[:2]):
 summary['plogs'].append(dict(file=row['file'],error_count=len(row['errors']),errors=row['errors'][:(8 if index==0 else 2)],kernel_evidence=row['kernel_evidence'][-4:]))
all_workers=len(sys.argv)>6 and sys.argv[6]=='all'
if all_workers:
 summary['worker_errors']=[{'rank':row['rank'],'errors':[line[:240] for line in row['errors'][-2:]]} for row in workers]
 receipt=root/(label+'-receipt.json')
 if receipt.is_file():
  saved=json.loads(receipt.read_text())
  summary['receipt']={key:saved.get(key) for key in ('phase','error','verified_rounds_per_rank','calibration','occupancy_observations','provenance')}
 summary['worker_pid_count']=len(pids)
text=json.dumps(summary,separators=(',',':'));assert len(text.encode())<(22000 if all_workers else 5200)
print(text)
'''

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
 args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
 revision=args['revision'];attempt=int(args.get('attempt',1));host=args['host']
 percent=float(args.get('percent',32.5));assert percent in (0.0,31.5,32.5)
 assert re.fullmatch('[a-f0-9]{40}',revision) and 1<=attempt<=99
 assert host in ('root@90.90.93.184','root@90.90.93.84','root@90.90.93.188','root@90.90.93.79')
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
 ssh=str(win) if win.exists() else shutil.which('ssh')
 root='/root/ubx-ep16-urma-'+revision[:12]
 command=['python3','-',root,revision,str(attempt),str(percent)]
 if 'case_label' in args:command.append(args['case_label'])
 if args.get('all_workers'):
  assert 'case_label' in args
  command.append('all')
 result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,
  shlex.join(command)],input=REMOTE.encode(),capture_output=True,timeout=75)
 Path('urma-runtime-failure-'+revision[:7]+'-'+str(attempt)+'.green.log').write_bytes(result.stdout+result.stderr)
 assert result.returncode==0,'runtime evidence read failed; saved green log'
 print(json.dumps(json.loads(result.stdout),separators=(',',':')))

if __name__=='__main__':main()

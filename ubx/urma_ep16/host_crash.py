"""Inspect retained task-owned Host core metadata/backtrace; do not launch workers."""
import argparse,json,os,re,shlex,shutil,subprocess
from pathlib import Path
REMOTE=r'''
import itertools,json,pathlib,re,resource,shutil,subprocess,sys
root=pathlib.Path(sys.argv[1]);case=root/sys.argv[2]
phase=root/(sys.argv[2]+'-phase.txt');since=phase.stat().st_mtime-120
pattern=pathlib.Path('/proc/sys/kernel/core_pattern').read_text().strip()
report={'core_handler':pattern.startswith('|'),'core_limit':list(resource.getrlimit(resource.RLIMIT_CORE)),
 'stack_limit':list(resource.getrlimit(resource.RLIMIT_STACK)),'matching_cores':0,'backtrace':[],
 'gdb_available':bool(shutil.which('gdb')),'copy_registers':[],'caller_instructions':[]}
binary=root/'dispatch-build/ubx_dispatch_hardware_ep16'
folders=[root,case,pathlib.Path('/root')]+list(case.glob('rank*'))
if pattern.startswith('/') and '%' not in str(pathlib.Path(pattern).parent):
 folders.append(pathlib.Path(pattern).parent)
names=['core*']
if not pattern.startswith('|'):
 name=pathlib.Path(pattern).name
 if re.fullmatch(r'[A-Za-z0-9_.%+-]+',name):names.append(re.sub(r'%[A-Za-z]','*',name))
candidates=[]
for folder in folders:
 for name in names:
  for path in itertools.islice(folder.glob(name),64):
   if path.is_file() and path.stat().st_mtime>=since:candidates.append(path)
candidates=sorted(set(candidates),key=lambda p:p.stat().st_mtime,reverse=True)
report['candidate_files']=len(candidates)
for path in candidates[:8]:
 if not re.fullmatch(r'[A-Za-z0-9_./+-]+',str(path)):continue
 result=subprocess.run(['file',str(path)],capture_output=True,text=True,timeout=3)
 if str(root) not in result.stdout or 'ubx_dispatch' not in result.stdout:continue
 report['matching_cores']+=1
 if not shutil.which('gdb'):continue
 result=subprocess.run(['gdb','-q','-nx','--batch','-ex','set print frame-arguments none',
  '-ex','set auto-load safe-path /nonexistent','-ex','set pagination off',
  '-ex','file '+str(binary),'-ex','core-file '+str(path),
  '-ex','info registers rdi rsi rdx','-ex','bt 26',
  '-ex','frame 15','-ex','set disassembly-flavor intel','-ex','x/22i $pc'],capture_output=True,text=True,timeout=25)
 report['backtrace']=[line[:240].replace(str(root),'<run>') for line in result.stdout.splitlines()
  if re.match(r'^#\d+|^Program terminated|^.*SIGSEGV',line)][:28]
 report['copy_registers']=[line[:180] for line in result.stdout.splitlines() if re.match(r'^(rdi|rsi|rdx)\s',line)]
 report['caller_instructions']=[re.sub(r'<.*?>','',line).strip()[:200] for line in result.stdout.splitlines()
  if re.match(r'^\s*(?:=>\s*)?0x[0-9a-f]+.*:',line)][:22]
 break
print(json.dumps(report,separators=(',',':')))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
 args=json.loads(p.parse_args().args_file.read_text(encoding='utf-8'))
 revision=args['revision'];attempt=int(args['attempt']);assert re.fullmatch('[a-f0-9]{40}',revision) and 1<=attempt<=99
 root='/root/ubx-ep16-urma-'+revision[:12];label=f'bs512-full-nda32p5-urma-{attempt}'
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(win) if win.exists() else shutil.which('ssh')
 result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',
  'root@90.90.93.188',shlex.join(['python3','-',root,label])],input=REMOTE.encode(),capture_output=True,timeout=75)
 Path('urma-ep16-host-crash.green.log').write_bytes(result.stdout+result.stderr)
 assert result.returncode==0
 print(json.dumps(json.loads(result.stdout),separators=(',',':')))
if __name__=='__main__':main()

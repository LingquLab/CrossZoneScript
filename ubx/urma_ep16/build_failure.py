"""Read a retained candidate build failure and bounded clock dependency metadata."""
import argparse,json,os,re,shlex,shutil,subprocess
from pathlib import Path

REMOTE=r'''
import collections,json,pathlib,re,sys
root=pathlib.Path(sys.argv[1]);status=root/'build-status.txt';log=root/'build.log'
lines=log.read_text(errors='replace').splitlines() if log.is_file() else []
def clean(line):
 line=re.sub(r'[\x00-\x1f\x7f]',' ',line).replace(str(root),'<run>')
 return re.sub(r'/usr/local/Ascend/[^ :]+/([^/ :]+\.h)',r'<CANN>/\1',line)[-360:]
errors=[clean(line) for line in lines if re.search(r'error:|fatal error:|CMake Error|undefined reference|No such file|没有那个文件',line,re.I)]
deps=[]
for marker in sorted(pathlib.Path('/root').glob('ubx*/clock-source/.ubx-clock-revision'))[:8]:
 base=marker.parent.parent
 deps.append({'root':str(base),'revision':marker.read_text().strip(),'header':(base/'clock-install/include/tilexr_straggler.h').is_file()})
active=0
for path in pathlib.Path('/proc').glob('[0-9]*/cmdline'):
 try:text=path.read_bytes().replace(b'\0',b' ').decode(errors='replace')
 except OSError:continue
 if str(root) in text and any(word in text for word in ('cmake --build','bisheng','cc1plus')):active+=1
route=pathlib.Path('/root/ubx-ep16-urma-84-topology/same_zone_across_4p-rootinfo.json')
print(json.dumps({'root_exists':root.exists(),'build':status.read_text().strip() if status.is_file() else None,
 'errors':errors[-4:],'tail':[clean(line) for line in lines[-5:]],'active_builds':active,'deps':deps,
 'rootinfo_exists':route.is_file(),'cann_env':[str(p) for p in pathlib.Path('/usr/local/Ascend').glob('*/set_env.sh')][:8]},separators=(',',':')))
'''

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
 args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'));revision=args['revision'];host=args['host']
 assert re.fullmatch('[0-9a-f]{40}',revision) and host in ('root@90.90.93.84','root@90.90.93.184','root@90.90.93.79')
 local=[]
 for name in (f'urma-ep16-build-and-run-{revision[:12]}-build.green.log',f'urma-ep16-stage-{host.rsplit(".",1)[1]}-{revision[:12]}.log'):
  path=Path(name)
  if path.is_file():
   lines=path.read_text(errors='replace').splitlines()
   selected=[line for line in lines if re.search(r'error|failed|timeout|timed out|AssertionError|RuntimeError|ssh:|ssl',line,re.I)]
   local.append({'name':name,'bytes':path.stat().st_size,'errors':[re.sub(r'https?://\S+','<url>',line)[-260:] for line in selected[-3:]],'tail':lines[-2:]})
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(win) if win.exists() else shutil.which('ssh')
 result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,
  shlex.join(['python3','-','/root/ubx-ep16-urma-'+revision[:12]])],input=REMOTE.encode(),capture_output=True,timeout=50)
 Path('urma-ep16-build-failure-'+host.rsplit('.',1)[1]+'.green.log').write_bytes(result.stdout+result.stderr)
 assert result.returncode==0,'saved build state read failed; green log retained'
 output={'host':host,'revision':revision,'local':local,'remote':json.loads(result.stdout)}
 text=json.dumps(output,separators=(',',':'));assert len(text.encode())<6000
 print(text)

if __name__=='__main__':main()

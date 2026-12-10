"""Inspect loaded and installed RA library symbols without starting NPU work."""
import argparse,json,os,re,shlex,shutil,subprocess
from pathlib import Path

REMOTE=r'''
import ctypes,json,os,pathlib,subprocess
loaded=None;error=None
try:
    handle=ctypes.CDLL('libra.so',mode=os.RTLD_NOW)
    loaded=next((line.split()[-1] for line in pathlib.Path('/proc/self/maps').read_text().splitlines() if '/libra.so' in line),None)
except OSError as exc:error=str(exc)[-160:]
found=set();visited=0
for parent,dirs,files in os.walk('/usr/local/Ascend'):
    visited+=1
    depth=len(pathlib.Path(parent).relative_to('/usr/local/Ascend').parts)
    if depth>=7:dirs[:]=[]
    if visited>5000:break
    if 'libra.so' in files:found.add(str((pathlib.Path(parent)/'libra.so').resolve()))
if loaded:found.add(str(pathlib.Path(loaded).resolve()))
rows=[]
for path in sorted(found)[:10]:
    result=subprocess.run(['nm','-D','--defined-only',path],capture_output=True,text=True,timeout=15)
    names=set(line.split()[-1] for line in result.stdout.splitlines() if line.split())
    rows.append({'path':path,'nm_code':result.returncode,'bind':bool(names & {'RaCtxQpBind','ra_ctx_qp_bind'}),'unbind':bool(names & {'RaCtxQpUnbind','ra_ctx_qp_unbind'})})
version=[]
for name in ('/usr/local/Ascend/driver/version.info','/usr/local/Ascend/ascend-toolkit/latest/version.cfg'):
    p=pathlib.Path(name)
    if p.is_file():version.append({'file':name,'text':p.read_text(errors='replace')[:220]})
print(json.dumps({'cann_home':os.environ.get('ASCEND_HOME_PATH'),'loaded_ra':loaded,'load_error':error,'libraries':rows,'versions':version},separators=(',',':')))
'''

def main():
    p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
    a=json.loads(p.parse_args().args_file.read_text(encoding='utf-8'));host=a['host'];assert host=='root@90.90.93.184'
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(win) if win.exists() else shutil.which('ssh')
    setup='for p in /usr/local/Ascend/cann-9.2.T101/set_env.sh /usr/local/Ascend/cann/set_env.sh /usr/local/Ascend/ascend-toolkit/set_env.sh /usr/local/Ascend/ascend-toolkit/latest/set_env.sh; do if [ -f "$p" ]; then source "$p" >/dev/null 2>&1; break; fi; done; exec python3 -'
    command=shlex.join(['bash','-lc',setup])
    r=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,command],input=REMOTE.encode(),capture_output=True,timeout=180)
    Path('sgl-libraries.green.log').write_bytes(r.stdout+r.stderr)
    assert r.returncode==0,'RA library inspection failed'
    assert len(r.stdout)<3500,'RA library evidence too large'
    print(r.stdout.decode().strip())
if __name__=='__main__':main()

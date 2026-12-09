"""Read concrete linker failures and c_sec candidates on the two authorized hosts."""
import concurrent.futures,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import hashlib,json,shlex,subprocess
from pathlib import Path
root=Path(ROOT);prep=json.loads((root/'prepare-receipt.json').read_text());log=root/'native-wheel.log'
lines=log.read_text(errors='replace').splitlines();errors=[s.strip()[:240] for s in lines if any(x in s for x in ['ld.lld: error:','fatal error:','undefined reference','CMake Error'])][:2]
r=dict(host=HOST,read_only=True,device_launch=False,build_status=prep['status'],phase=prep.get('phase'),errors=errors)
paths=set([Path('/usr/lib64/libc_sec.so'),Path('/usr/lib/x86_64-linux-gnu/libc_sec.so')])
cann=Path(CANN)
for pattern in ['lib64/libc_sec.so*','*/lib64/libc_sec.so*','tools/*/lib/libc_sec.so*','tools/*/lib64/libc_sec.so*','*/tools/*/lib64/libc_sec.so*']:
 paths.update(cann.glob(pattern))
r['libraries']=[]
for p in sorted(paths):
 if not p.exists() and not p.is_symlink():continue
 kind='directory' if p.is_dir() else 'file' if p.is_file() else 'other'
 row=dict(path=str(p),kind=kind)
 if str(p.resolve())!=str(p):row['resolved']=str(p.resolve())
 if p.is_file():row.update(bytes=p.stat().st_size,sha256=hashlib.sha256(p.read_bytes()).hexdigest())
 r['libraries'].append(row)
 if len(r['libraries'])==5:break
r['link_arguments']=[]
for p in list((root/'wave-source').rglob('link.txt')):
 if 'deepep_clos_kernels' not in str(p) and 'deepep_kernels' not in str(p):continue
 tokens=shlex.split(p.read_text())
 r['link_arguments']=[s[:220] for s in tokens if s.startswith(('-L','-l','--sysroot','--gcc-toolchain')) or 'libc_sec' in s][-10:]
 break
command='source '+shlex.quote(CANN+'/set_env.sh')+' >/dev/null 2>&1\n'+shlex.join([CANN+'/bin/bisheng','-print-file-name=libc_sec.so'])
q=subprocess.run(['bash','--noprofile','--norc','-c',command],capture_output=True,text=True,timeout=20)
r['compiler_lookup']=dict(exit_code=q.returncode,path=q.stdout.strip()[:240])
text=json.dumps(r,separators=(',',':'))
if len(text.encode())>1900:
 r['link_arguments']=r['link_arguments'][-3:];r['libraries']=sorted(r['libraries'],key=lambda x:x['kind']!='file')[:3]
 text=json.dumps(r,separators=(',',':'))
assert len(text.encode())<=1900
print(text)
'''
def read(item):
 host,root,cann=item;code='HOST='+repr(host)+'\nROOT='+repr(root)+'\nCANN='+repr(cann)+'\n'+CODE
 q=subprocess.run([*find_ssh(host),'python3 -'],input=code,capture_output=True,text=True,timeout=90)
 Path('linker-'+host+'.stdout.log').write_text(q.stdout);Path('linker-'+host+'.stderr.log').write_text(q.stderr)
 assert q.returncode==0,'Linker evidence query failed; inspect saved read-only logs'
 return json.loads(q.stdout)
items=[('90.90.93.84','/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1/p2-build','/usr/local/Ascend/cann-9.2.T101'),('90.90.93.184','/root/deepep-build-validation/ep16-p2p3-native212-host184-bs256-v1/p2-build','/usr/local/Ascend/cann-9.3.0')]
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(read,items))
text=json.dumps(dict(read_only=True,device_launch=False,test_reexecuted=False,hosts=rows),separators=(',',':'));assert len(text.encode())<=4096
print(text)

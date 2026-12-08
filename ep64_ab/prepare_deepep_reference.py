import json,logging,pathlib,subprocess,tempfile,shlex
from concurrent.futures import ThreadPoolExecutor
from run_pod94_99 import parse_9499_hosts,ssh_connect_host,ssh_exec,ctr_exec,PYTHON_BIN
logging.disable(logging.CRITICAL)
REV='f5ea3045ba7f5c181b10f804f1eabd572db7b431'; JIT='b1221a174422116944f8566287786b54e1ed32f6'
root='/mnt/share/megamoe_ep64_integrated_e261/reference-deepep-'+REV[:8]
cache=pathlib.Path(tempfile.mkdtemp(prefix='deepep-reference-'))
for name,url,rev in [('deepep','https://github.com/deepseek-ai/DeepEP-Ascend.git',REV),('deepjit','https://github.com/deepseek-ai/DeepJIT.git',JIT)]:
 repo=cache/name
 for argv in [['git','clone','--quiet',url,str(repo)],['git','-C',str(repo),'branch','reference-pinned',rev],['git','-C',str(repo),'bundle','create',str(cache/(name+'.bundle')),'reference-pinned']]:
  p=subprocess.run(argv,capture_output=True,text=True,timeout=180)
  assert p.returncode==0, name+' source preparation failed'
u,entries=parse_9499_hosts();h,pw=entries[0]
rc,_,_=ssh_exec(h,u,pw,['mkdir','-p',root],timeout=20); assert rc==0
with ssh_connect_host(h,u,pw) as client:
 with client.open_sftp() as sftp:
  for name in ('deepep','deepjit'): sftp.put(str(cache/(name+'.bundle')),root+'/'+name+'.bundle')
script=f'''set -euo pipefail
source /usr/local/Ascend/cann-9.3.0/set_env.sh
root={shlex.quote(root)}
if [ ! -d "$root/source/.git" ]; then git clone "$root/deepep.bundle" "$root/source"; fi
git -C "$root/source" checkout --detach {REV}
if [ ! -d "$root/source/third-party/deep_jit/.git" ]; then git clone "$root/deepjit.bundle" "$root/source/third-party/deep_jit"; fi
git -C "$root/source/third-party/deep_jit" checkout --detach {JIT}
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
if [ -x "$toolchain-g++" ]; then export CXX="$toolchain-g++" CC="$toolchain-gcc"; export CPATH="/usr/include${{CPATH:+:$CPATH}}"; fi
export MAX_JOBS=2
cd "$root/source"
{PYTHON_BIN} -m pip install --no-build-isolation --no-deps --target "$root/python" . > "$root/build.log" 2>&1
'''
rc,out,err=ctr_exec(h,u,pw,script,timeout=650)
assert rc==0, 'reference build failed; saved build.log at '+root
probe='import deep_ep; assert hasattr(deep_ep,"EPBuffer"); print("REFERENCE_IMPORT_OK")'
def one(item):
 host,password=item
 cmd='source /usr/local/Ascend/cann-9.3.0/set_env.sh && '+shlex.join(['env','PYTHONPATH='+root+'/python',PYTHON_BIN,'-c',probe])
 rc,out,err=ctr_exec(host,u,password,cmd,timeout=45)
 return {'host':host,'import_ok':rc==0 and 'REFERENCE_IMPORT_OK' in out}
with ThreadPoolExecutor(max_workers=8) as pool: rows=list(pool.map(one,entries))
print(json.dumps({'reference_revision':REV,'pythonpath':root+'/python','nodes':rows,'npu_work_started':False}))
assert all(r['import_ok'] for r in rows), 'reference import failed'

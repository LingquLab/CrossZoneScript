"""Prepare private shared communication libraries and pinned SDK on new hosts."""
import pathlib,runpy,subprocess,shlex,json,tarfile,io,hashlib,concurrent.futures
PACK=r'''
import pathlib,subprocess,os,tarfile,io,sys,json
b=pathlib.Path('/usr/local/Ascend/cann-9.2.T101').resolve()
e=dict(s.split('=',1) for s in subprocess.check_output(['bash','-c','source '+str(b)+'/set_env.sh >/dev/null; env -0']).decode().split('\0') if '=' in s)
files={}
for name in ['libhcomm.so','libra.so']:
 p=b/'lib64'/name;files[name]=p.resolve()
 d=subprocess.run(['ldd',str(p)],env=e,capture_output=True,text=True,timeout=20);assert d.returncode==0 and 'not found' not in d.stdout
 for line in d.stdout.splitlines():
  parts=line.split()
  for value in parts:
   if value.startswith(str(b)):
    f=pathlib.Path(value);assert f.is_file()
    if f.name in files:assert files[f.name]==f.resolve()
    files[f.name]=f.resolve()
buf=io.BytesIO()
with tarfile.open(fileobj=buf,mode='w:gz') as t:
 for name,p in files.items():t.add(p,arcname='comm/lib/'+name,recursive=False)
assert buf.tell()<500000000
sys.stdout.buffer.write(buf.getvalue())
'''
REMOTE=r'''
import pathlib,sys,tarfile,io,hashlib,json,subprocess,os
r=pathlib.Path('/root/deepep-validation-6473-newpair-v1');r.mkdir(exist_ok=False)
b=sys.stdin.buffer.read();assert hashlib.sha256(b).hexdigest()==SHA
with tarfile.open(fileobj=io.BytesIO(b),mode='r:gz') as t:
 for member in t.getmembers():assert member.isfile() and not pathlib.PurePosixPath(member.name).is_absolute() and '..' not in pathlib.PurePosixPath(member.name).parts
 t.extractall(r,filter='data')
for meta in (r/'source').rglob('.git'):
 if meta.is_dir():(meta/'refs').mkdir(exist_ok=True)
sdk=r/'source/third-party/shmem';rev=subprocess.check_output(['git','-C',str(sdk),'rev-parse','HEAD'],text=True).strip();assert rev=='b41a8fa560b03ddfd9001052cd6002c6a28de809'
env_script='source /usr/local/Ascend/cann-9.2.T101/set_env.sh\nexport LD_LIBRARY_PATH='+str(r/'comm/lib')+':"${LD_LIBRARY_PATH:-}"\nexport SHMEM_ROOT='+str(sdk/'install/shmem')+'\nexport DEEPEP_UBX_RDMA_GID_INDEX=1\n'
(r/'env.sh').write_text(env_script)
status={'status':'PREPARING','host':HOST,'root':str(r),'sdk_revision':rev,'device_launch':False}
def save():(r/'configuration-result.json').write_text(json.dumps(status))
def run(phase,body,timeout):
 status['phase']=phase;save()
 with (r/(phase+'.log')).open('wb') as f:p=subprocess.run(['bash','-c','set -eo pipefail\n'+env_script+'\n'+body],stdout=f,stderr=subprocess.STDOUT,timeout=timeout)
 assert p.returncode==0,phase+' failed'
try:
 run('sdk-build','cmake -S '+str(sdk)+' -B '+str(sdk/'build')+' -DSOC_TYPE=Ascend950 -DACLSHMEM_RDMA_SUPPORT=ON -DACLSHMEM_RDMA_BACKEND=HNS_1825 -DACLSHMEM_HCCS_SIO_LINK=OFF -DACLSHMEM_MULTI_LINK_SUPPORT=OFF -DACLSHMEM_SIMT_SUPPORT=OFF -DCMAKE_BUILD_TYPE=RELEASE -DCMAKE_CXX_COMPILER=/usr/local/Ascend/cann-9.2.T101/bin/bisheng -DCMAKE_INSTALL_PREFIX='+str(sdk/'install')+'\ncmake --build '+str(sdk/'build')+' -j4\ncmake --install '+str(sdk/'build'),1800)
 manifest=json.loads((r/'sdk-reference.json').read_text());installed=sdk/'install/shmem'
 for name in manifest['sha256']:
  p=installed/name
  assert p.is_file(),name
  manifest['sha256'][name]=hashlib.sha256(p.read_bytes()).hexdigest()
 manifest['build'].update(cann_version='9.2.0',cann_timestamp='20261124_020025536')
 (installed/'deepep-sdk.json').write_text(json.dumps(manifest))
 run('cpu-import',"/root/ep8flow/bin/python -c 'import torch,torch_npu; assert not torch.npu.is_initialized()'",60)
 libs={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (r/'comm/lib').iterdir()}
 config={'hosts':['90.90.93.188','90.90.93.79'],'master_addr':'90.90.93.188','master_port':19090,'shmem_endpoint':'tcp://90.90.93.188:19091','node_rank':0 if HOST.endswith('.188') else 1,'local_world_size':16,'world_size':32,'python':'/root/ep8flow/bin/python','cann':'/usr/local/Ascend/cann-9.2.T101','env_script':str(r/'env.sh'),'SHMEM_ROOT':str(installed),'gid_index':1,'rdma_mtu':4096,'communication_library_sha256':libs,'network_modified':False,'system_packages_modified':False}
 (r/'pair-config.json').write_text(json.dumps(config));status.update(status='SDK_CPU_READY',python=config['python'],env_script=config['env_script'],SHMEM_ROOT=str(installed),comm_hashes=libs)
except Exception as e:status.update(status='CONFIGURATION_FAILED',error=type(e).__name__+': '+str(e)[:250])
save();print(json.dumps(status))
'''
def main():
 base=pathlib.Path('.');source=base/'baseline81-source-only.tar.gz';assert source.is_file()
 shared=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829');m=runpy.run_path(str(shared/'productfa10-performance-driver.py'))
 pre=list(m['PRE'])+['-o','UserKnownHostsFile='+str((base/'newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 with (base/'configure-newpair-once.json').open('x') as f:json.dump({'status':'CLAIMED'},f)
 p=subprocess.run(pre+['root@90.90.93.188','python3 -c '+shlex.quote(PACK)],capture_output=True,timeout=150);assert p.returncode==0,'Communication closure collection failed'
 (base/'newpair-communication.tar.gz').write_bytes(p.stdout)
 buf=io.BytesIO()
 with tarfile.open(fileobj=buf,mode='w:gz') as out:
  for data in [source.read_bytes(),p.stdout]:
   with tarfile.open(fileobj=io.BytesIO(data),mode='r:gz') as incoming:
    for member in incoming.getmembers():
     assert member.isfile();out.addfile(member,incoming.extractfile(member))
 data=buf.getvalue();sha=hashlib.sha256(data).hexdigest()
 def one(h):
  code='SHA='+repr(sha)+'\nHOST='+repr(h)+'\n'+REMOTE
  p=subprocess.run(pre+['root@'+h,'python3 -c '+shlex.quote(code)],input=data,capture_output=True,timeout=2100);(base/('newpair-configure-'+h+'.log')).write_bytes(p.stdout+p.stderr)
  return {'host':h,'ssh_rc':p.returncode,'result':json.loads(p.stdout.decode().splitlines()[-1]) if p.returncode==0 else {'status':'TRANSPORT_FAILED'}}
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(one,['90.90.93.188','90.90.93.79']))
 (base/'newpair-configuration-results.json').write_text(json.dumps(rows));print(json.dumps({'device_launch':False,'hosts':rows}));assert all(x['result']['status']=='SDK_CPU_READY' for x in rows)
if __name__=='__main__':main()

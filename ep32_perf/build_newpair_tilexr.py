"""Build matching TileXR communication and RDMA bench without device launches."""
import pathlib,json,runpy,subprocess,shlex,hashlib,concurrent.futures
REMOTE=r'''
import pathlib,json,sys,tarfile,io,hashlib,subprocess
r=pathlib.Path('/root/deepep-validation-6473-newpair-v1/tilexr-link-v1');r.mkdir(exist_ok=False)
b=sys.stdin.buffer.read();assert hashlib.sha256(b).hexdigest()==SHA
with tarfile.open(fileobj=io.BytesIO(b),mode='r:gz') as t:
 for m in t.getmembers():assert (m.isfile() or m.isdir()) and not pathlib.PurePosixPath(m.name).is_absolute() and '..' not in pathlib.PurePosixPath(m.name).parts
 t.extractall(r)
candidates=list(r.glob('**/tools/rdma_compare/bench.cpp'));assert len(candidates)==1;source=candidates[0].parents[2]
status={'status':'PREPARING','root':str(r),'source':str(source),'source_archive_sha256':SHA,'device_launch':False}
def run(phase,body,timeout):
 status['phase']=phase;(r/'build-result.json').write_text(json.dumps(status))
 with (r/(phase+'.log')).open('wb') as f:p=subprocess.run(['bash','-c','set -eo pipefail\nsource /root/deepep-validation-6473-newpair-v1/env.sh\n'+body],stdout=f,stderr=subprocess.STDOUT,timeout=timeout)
 assert p.returncode==0,phase+' failed'
try:
 run('host-build','cmake -S '+str(source)+' -B '+str(r/'host-build')+' -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX='+str(r/'install')+' -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_EP=OFF -DTILEXR_BUILD_DIAGNOSTICS=OFF -DBUILD_TESTING=OFF\ncmake --build '+str(r/'host-build')+' -j4\ncmake --install '+str(r/'host-build'),900)
 run('bench-build','cmake -S '+str(source/'tools/rdma_compare')+' -B '+str(r/'bench-build')+' -DCMAKE_BUILD_TYPE=Release -DTILEXR_ROOT='+str(source)+' -DTILEXR_INSTALL='+str(r/'install')+'\ncmake --build '+str(r/'bench-build')+' --target bench -j4',900)
 status.update(status='TILEXR_LINK_CPU_BUILD_PASS',library_sha256=hashlib.sha256((r/'install/lib/libtile-comm.so').read_bytes()).hexdigest(),kernel_sha256=hashlib.sha256((r/'bench-build/bench_kernel.o').read_bytes()).hexdigest())
except Exception as e:status.update(status='BUILD_FAILED',error=type(e).__name__+': '+str(e)[:250])
(r/'build-result.json').write_text(json.dumps(status));print(json.dumps(status))
'''
def main():
 data=pathlib.Path('tilexr-source-only.tar.gz').read_bytes();sha=hashlib.sha256(data).hexdigest()
 shared=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829');m=runpy.run_path(str(shared/'productfa10-performance-driver.py'));pre=list(m['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 def one(h):
  code='SHA='+repr(sha)+'\n'+REMOTE;p=subprocess.run(pre+['root@'+h,'python3 -c '+shlex.quote(code)],input=data,capture_output=True,timeout=2000);pathlib.Path('newpair-tilexr-build-'+h+'.log').write_bytes(p.stdout+p.stderr)
  return {'host':h,'rc':p.returncode,'result':json.loads(p.stdout.decode().splitlines()[-1]) if p.returncode==0 else {'status':'REMOTE_FAILED'}}
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(one,['90.90.93.188','90.90.93.79']))
 pathlib.Path('newpair-tilexr-build-results.json').write_text(json.dumps(rows));print(json.dumps({'device_launch':False,'hosts':rows}));assert all(x['result']['status']=='TILEXR_LINK_CPU_BUILD_PASS' for x in rows)
if __name__=='__main__':main()

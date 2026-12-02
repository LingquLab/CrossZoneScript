"""CPU-only build of minimal two-host SHMEM init/finalize probe."""
import pathlib,runpy,subprocess,json,concurrent.futures
HERE=pathlib.Path(__file__).resolve().parent
REMOTE=r'''
import pathlib,subprocess,json
r=pathlib.Path('/root/deepep-validation-6473-newpair-v1/shmem-link-probe-v1');r.mkdir(exist_ok=False)
(r/'probe.cpp').write_text(SOURCE)
sdk='/root/deepep-validation-6473-newpair-v1/source/third-party/shmem/install/shmem'
cmd='source /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null\ng++ -std=c++17 -O2 '+str(r/'probe.cpp')+' -I'+sdk+'/include -I/usr/local/Ascend/cann-9.2.T101/include -L'+sdk+'/lib -L/usr/local/Ascend/cann-9.2.T101/lib64 -lshmem -lascendcl -Wl,-rpath,'+sdk+'/lib -o '+str(r/'probe')
with (r/'build.log').open('w') as log:p=subprocess.run(['bash','-c',cmd],stdout=log,stderr=subprocess.STDOUT,timeout=120)
result={'status':'CPU_BUILD_PASS' if p.returncode==0 else 'BUILD_FAILED','root':str(r),'device_launch':False}
if p.returncode:result['errors']=[x[:220] for x in (r/'build.log').read_text().splitlines() if 'error:' in x][:4]
(r/'build-result.json').write_text(json.dumps(result));print(json.dumps(result))
'''
def main():
 shared=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829');m=runpy.run_path(str(shared/'productfa10-performance-driver.py'));pre=list(m['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10']
 source=(HERE/'shmem_link_probe.cpp').read_text()
 def one(h):
  p=subprocess.run(pre+['root@'+h,'/root/ep8flow/bin/python -'],input='SOURCE='+repr(source)+'\n'+REMOTE,capture_output=True,text=True,timeout=160)
  assert p.returncode==0,p.stderr[-300:]
  return {'host':h,'result':json.loads(p.stdout)}
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(one,['90.90.93.188','90.90.93.79']))
 print(json.dumps({'hosts':rows}));assert all(x['result']['status']=='CPU_BUILD_PASS' for x in rows)
if __name__=='__main__':main()

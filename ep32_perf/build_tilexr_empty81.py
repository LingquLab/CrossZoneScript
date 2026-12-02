"""Build private TileXR UBX entry-only kernel for LL profiler comparison."""
import pathlib,json,runpy,subprocess
HERE=pathlib.Path(__file__).resolve().parent
REMOTE=r'''
import pathlib,subprocess,json,hashlib
r=pathlib.Path('/root/deepep-validation-6473-newpair-v1/tilexr-empty81-v1');r.mkdir(parents=True,exist_ok=False)
for name,text in SOURCES.items():(r/name).write_text(text)
cann='/usr/local/Ascend/cann-9.3.0'
body='source '+cann+'/set_env.sh >/dev/null\n'+cann+'/bin/bisheng -O2 --npu-arch=dav-3510 --cce-aicore-only -std=c++17 --cce-auto-infer-kernel-type=false -I'+cann+'/asc/include/adv_api -c '+str(r/'tilexr_ubx_empty.asc')+' -o '+str(r/'kernel.o')+'\ng++ -std=c++17 -O2 -shared -fPIC '+str(r/'tilexr_empty_shim.cpp')+' -I'+cann+'/include -L'+cann+'/lib64 -lascendcl -o '+str(r/'launch.so')
with (r/'build.log').open('w') as log:p=subprocess.run(['bash','-ec',body],stdout=log,stderr=subprocess.STDOUT,timeout=180)
result={'status':'CPU_BUILD_PASS' if p.returncode==0 else 'BUILD_FAILED','device_launch':False,'root':str(r),'entry':'tilexr_ep_ubx_kernel','parameter_bytes':328}
if p.returncode:result['errors']=[x[:220] for x in (r/'build.log').read_text().splitlines() if 'error:' in x][:4]
else:result['kernel_sha256']=hashlib.sha256((r/'kernel.o').read_bytes()).hexdigest()
(r/'build-result.json').write_text(json.dumps(result));print(json.dumps(result))
'''
def main():
 m=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 sources={name:(HERE/name).read_text() for name in ['tilexr_ubx_empty.asc','tilexr_empty_shim.cpp','tilexr_ubx_empty_provenance.json']}
 p=subprocess.run(list(m['PRE'])+['-o','ConnectTimeout=10','root@90.90.93.81','python3 -'],input='SOURCES='+repr(sources)+'\n'+REMOTE,capture_output=True,text=True,timeout=220);assert p.returncode==0,p.stderr[-250:];print(p.stdout)
if __name__=='__main__':main()

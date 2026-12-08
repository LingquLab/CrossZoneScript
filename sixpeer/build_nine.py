"""Build the pinned nine-peer variant without launching device workloads."""
import hashlib,json,subprocess
from pathlib import Path
from transport import find_ssh
revision='a1ae3eb0182265a07a730bbdf91bfb94ee1f71f1'
root='/root/ubx-sixpeer-e5c3f2fc'
prefix=find_ssh('90.90.93.188')
cache=Path('all-peer-source-a1ae3eb');cache.mkdir()
def local(cmd):
 p=subprocess.run(cmd,capture_output=True,timeout=180)
 assert p.returncode==0,'Git preparation failed'
 return p
local(['git','init',str(cache)])
local(['git','-C',str(cache),'remote','add','origin','https://github.com/qizhiliu0639/UBX.git'])
local(['git','-C',str(cache),'fetch','--depth','1','origin',revision])
assert local(['git','-C',str(cache),'rev-parse','FETCH_HEAD']).stdout.decode().strip()==revision
archive=Path('all-peer-source-a1ae3eb.tar')
with archive.open('xb') as f:
 p=subprocess.run(['git','-C',str(cache),'archive',revision],stdout=f,stderr=subprocess.PIPE,timeout=60)
assert p.returncode==0
with archive.open('rb') as f:
 p=subprocess.run([*prefix,'mkdir '+root+'/source-a1ae3eb && tar -xf - -C '+root+'/source-a1ae3eb'],stdin=f,capture_output=True,timeout=120)
assert p.returncode==0,'Source upload failed; inspect before replay'
remote=r'''
import hashlib,json,pathlib,shlex,subprocess
root=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc')
source=root/'source-a1ae3eb/dispatch/dispatch-release'
results=[]
for peers in [9]:
 build=root/f'build-a1ae3eb-p{peers}'
 configure=['cmake','-S',str(source),'-B',str(build),'-DUBX_BUILD_EP16_FIRST_HOP=ON','-DUBX_FIRST_HOP_PEERS='+str(peers),'-DUBX_BUILD_HARDWARE_TESTS=ON','-DUBX_BUILD_CLOCK_CALIBRATOR=ON','-DBUILD_TESTING=ON','-DUBX_EP_SIZE=16','-DTILEXR_INSTALL='+str(root/'runtime-install'),'-DTILEXR_URMA_INSTALL='+str(root/'urma-install'),'-DUBX_CLOCK_TILEXR_INSTALL='+str(root/'clock-install'),'-DUBX_CLOCK_TILEXR_SOURCE='+str(root/'clock-source')]
 compile=['cmake','--build',str(build),'--target','ubx_ep16_first_hop','ubx_clock_calibrate','ubx_clock_wait_kernel','test_first_hop_urma','-j','8']
 command='set -e\nsource /usr/local/Ascend/ascend-toolkit/set_env.sh\n'+shlex.join(configure)+'\n'+shlex.join(compile)+'\n'+shlex.quote(str(build/'test_first_hop_urma'))
 with (root/f'build-a1ae3eb-p{peers}.log').open('wb') as f:
  p=subprocess.run(['bash','-c',command],stdout=f,stderr=subprocess.STDOUT,timeout=600)
 assert p.returncode==0,'Build failed; inspect saved log for peer count '+str(peers)
 result={'peers':peers,'build':'PASS','cpu_wqe_test':'PASS','artifacts':{name:hashlib.sha256((build/name).read_bytes()).hexdigest() for name in ['ubx_ep16_first_hop','ubx_ep16_first_hop.o','ubx_clock_calibrate','ubx_clock_wait.o']}}
 (root/f'build-a1ae3eb-p{peers}.receipt.json').write_text(json.dumps(result,indent=2))
 results.append(result)
print(json.dumps({'host':'90.90.93.188','builds':results,'hardware_tests_run':False}))
'''
p=subprocess.run([*prefix,'python3 -'],input=remote,text=True,capture_output=True,timeout=1230)
Path('nine-peer-build.stdout').write_text(p.stdout);Path('nine-peer-build.stderr').write_text(p.stderr)
assert p.returncode==0,'Build failed; inspect saved evidence without replay'
result=json.loads(p.stdout);result['revision']=revision;result['source_archive_sha256']=hashlib.sha256(archive.read_bytes()).hexdigest()
print(json.dumps(result))

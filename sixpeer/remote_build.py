import hashlib,json,pathlib,shlex,subprocess
root=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc')
source=root/'source-ffd3a83/dispatch/dispatch-release';build=root/'build-ffd3a83'
configure=['cmake','-S',str(source),'-B',str(build),'-DUBX_BUILD_EP16_FIRST_HOP=ON','-DUBX_FIRST_HOP_SIXPEER=ON','-DUBX_BUILD_HARDWARE_TESTS=ON','-DUBX_BUILD_CLOCK_CALIBRATOR=ON','-DBUILD_TESTING=ON','-DUBX_EP_SIZE=16','-DTILEXR_INSTALL='+str(root/'runtime-install'),'-DTILEXR_URMA_INSTALL='+str(root/'urma-install'),'-DUBX_CLOCK_TILEXR_INSTALL='+str(root/'clock-install'),'-DUBX_CLOCK_TILEXR_SOURCE='+str(root/'clock-source')]
compile=['cmake','--build',str(build),'--target','ubx_ep16_first_hop','ubx_clock_calibrate','ubx_clock_wait_kernel','test_first_hop_urma','-j','8']
command='set -e\nsource /usr/local/Ascend/ascend-toolkit/set_env.sh\n'+shlex.join(configure)+'\n'+shlex.join(compile)+'\n'+shlex.quote(str(build/'test_first_hop_urma'))
with (root/'build-ffd3a83.log').open('wb') as f:
 p=subprocess.run(['bash','-c',command],stdout=f,stderr=subprocess.STDOUT,timeout=600)
assert p.returncode==0,'Compile or CPU WQE test failed'
files={name:hashlib.sha256((build/name).read_bytes()).hexdigest() for name in ['ubx_ep16_first_hop','ubx_ep16_first_hop.o','ubx_clock_calibrate','ubx_clock_wait.o']}
def objects(v,key):
 if isinstance(v,dict):
  if key in v:yield v
  for child in v.values():yield from objects(child,key)
 elif isinstance(v,list):
  for child in v:yield from objects(child,key)
candidates=[]
for path in sorted(pathlib.Path('/etc').glob('*rootinfo*')):
 if not path.is_file() or path.stat().st_size>1000000:continue
 try:
  data=json.loads(path.read_text());ranks=list(objects(data,'device_id'));topos=list(objects(data,'topo_file_path'))
  entries=[list(objects(rank,'addr')) for rank in ranks]
  candidates.append({'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'rank_count':len(ranks),'local_ids':sorted(str(x.get('local_id')) for x in ranks),'four_port_rank_count':sum(any(len(a.get('ports',[]))==4 for a in group) for group in entries),'topo_paths':[x['topo_file_path'] for x in topos][:2]})
 except (ValueError,OSError):continue
result={'build':'PASS','cpu_wqe_test':'PASS','build_path':str(build),'artifacts':files,'rootinfo_candidates':candidates[:30],'hardware_tests_run':False}
(root/'build-ffd3a83.receipt.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))

"""Build isolated phase probes with the candidate's exact compiler flags; stop on the first failing phase."""
import hashlib,json,os,pathlib,re,shlex,subprocess,sys,threading,time,traceback
base=pathlib.Path(sys.argv[1]);root=base.parent;prefix=root.parent
source=root/'source/dispatch/dispatch-release';runtime=root/'runtime-install'
receipt=json.loads((root/'compile-result.json').read_text());assert receipt['revision']=='7081ebe3e853bec32fccf37e9beb7fb49ef38282'
def emit(x):print(json.dumps(x),flush=True)
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
for artifact in receipt['artifacts']:
 p=pathlib.Path(artifact['path']);assert digest(p)==artifact['sha256']
assert not (base/'run-receipt.json').exists(),'probe already attempted; inspect saved effects'
logs=base/'logs';logs.mkdir()
def step(argv,label):
 r=subprocess.run(list(map(str,argv)),capture_output=True,timeout=150)
 (logs/(label+'.stdout')).write_bytes(r.stdout);(logs/(label+'.stderr')).write_bytes(r.stderr)
 emit({'stage':label,'exit_code':r.returncode,'tail':(r.stdout+r.stderr).decode(errors='replace')[-4500:] if r.returncode else ''})
 assert r.returncode==0,label+' failed'
# The preceding probe's exception PC resolved to the generated mix_aic entry.
sdk=pathlib.Path('/usr/local/Ascend/cann-9.3.0')
for p in sorted(pathlib.Path('/root/ascend/log/debug/plog').glob('plog-*_202612032356*'))[-4:]:
 text=p.read_text(errors='replace')[-150000:]
 if 'phase-host' not in text:continue
 relevant=[s for s in text.splitlines() if '[ERROR]' in s]
 emit({'record':'previous_SIMT_exception','path':str(p),'evidence':[s[:1000] for s in relevant[:5]]})
make=root/'dispatch-build/CMakeFiles/ubx_dispatch_kernel.dir/build.make'
commands=[shlex.split(s.strip()) for s in make.read_text().splitlines() if 'bisheng' in s and 'kernel/dispatch.cpp' in s and ' -c ' in s]
assert len(commands)==1
command=commands[0]
command[command.index('-c')+1]=str(base/'ep16_phase_kernel.cpp')
command[command.index('-o')+1]=str(base/'phase_rel.o')
command.insert(1,'-I'+str(source/'kernel'))
assert '--npu-arch=dav-3510' in command
command.remove('--npu-arch=dav-3510')
command.append('--cce-auto-sync')
(base/'compile-command.json').write_text(json.dumps(command))
step(command,'kernel-compile')
step([pathlib.Path(command[0]).parent/'ld.lld','-m','aicorelinux','-Ttext=0',base/'phase_rel.o','--static','--allow-multiple-definition','-o',base/'phase.o'],'kernel-link')
for artifact,token in [(root/'dispatch-build/ubx_dispatch_ep16.o','ubx_ep16_first_hop_exchange'),(base/'phase.o','ubx_ep16_')]:
 r=subprocess.run(['readelf','-sW',str(artifact)],capture_output=True,text=True,timeout=10)
 relevant=[s for s in r.stdout.splitlines() if token in s]
 emit({'record':'kernel_symbols','artifact':str(artifact),'sha256':digest(artifact),'symbols':relevant[:18]})
 if artifact==base/'phase.o':assert not any('_mix_aic' in s for s in relevant),'candidate still contains mixed entries; no NPU probe launched'
step(['g++','-std=c++14','-DUBX_EP_SIZE=16','-I'+str(root/'source/src/include'),'-I'+str(source/'include'),
 '-I'+str(source/'third_party/TileXR/include'),'-I'+str(source/'tests/hardware'),'-I'+str(sdk/'include'),
 '-I'+str(sdk/'pkg_inc'),'-I'+str(sdk/'pkg_inc/runtime'),base/'ep16_phase_host.cpp','-L'+str(runtime/'lib'),
 '-L'+str(sdk/'lib64'),'-L/usr/local/Ascend/driver/lib64/driver','-Wl,-rpath,'+str(runtime/'lib'),
 '-ltile-comm','-lascendcl','-lruntime','-ldl','-pthread','-o',base/'phase-host'],'host-compile')
env=dict(os.environ)
for key in list(env):
 if key.startswith(('TILEXR_','UBX_','HCCL_')) or key in ('ASCEND_VISIBLE_DEVICES','ASCEND_RT_VISIBLE_DEVICES'):env.pop(key,None)
env.update(TILEXR_UDMA_ROOTINFO_PATH='/etc/new_hccl_rootinfo.json',TILEXR_LOG_LEVEL='info')
env['LD_LIBRARY_PATH']=':'.join([str(runtime/'lib'),'/usr/local/Ascend/driver/lib64/driver',env.get('LD_LIBRARY_PATH','')])
metadata={'revision':receipt['revision'],'devices':[0,1,2,3],'block_dim':36,'phase_names':['local_barriers','IPC_barriers','SIMT_UB_batch','URMA_payload_without_clock'],'hashes':{str(p):digest(p) for p in [base/'ep16_phase_kernel.cpp',base/'ep16_phase_host.cpp',base/'phase.o',base/'phase-host',runtime/'lib/libtile-comm.so']}}
metadata['phase_names'].append('entry_without_SyncAll')
(base/'run-receipt.json').write_text(json.dumps(metadata))
sys.path.insert(0,str(source/'tests/hardware'))
from control_plane import Gate,Handler,Server
from clock_calibration import wait_group
records=[]
for phase in (2,3):
 kernel=base/'phase.o'
 directory=base/('phase'+str(phase));directory.mkdir()
 probe=prefix/'urma-connect-c8cda59a7ffa'
 r=subprocess.run(['/usr/bin/python3',str(probe/'ops/npu_status.py'),str(probe/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=155)
 occupancy=json.loads(r.stdout);(directory/'occupancy.json').write_text(json.dumps(occupancy))
 emit({'stage':'occupancy','phase':phase,'checked_at':occupancy.get('checked_at'),'summary':occupancy.get('summary')})
 assert r.returncode==0 and occupancy.get('safe_to_use'),'server busy/unknown; phase not launched'
 port=21200+phase;comm_port=21300+phase*40
 commands=[('rank'+str(rank),[str(base/'phase-host'),str(rank),str(rank),str(comm_port),str(port),str(kernel),str(phase),'1']) for rank in range(4)]
 failure=None
 with Server(('127.0.0.1',port),Handler) as server:
  server.gate=Gate(str(port),4);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
  try:wait_group(commands,directory,env,60)
  except Exception as error:failure=str(error)
  finally:server.gate.abort('phase finished');server.shutdown();thread.join()
 ranks=[]
 for rank in range(4):
  p=directory/('rank'+str(rank)+'.log');text=p.read_text(errors='replace') if p.exists() else ''
  ranks.append({'rank':rank,'ready':'PHASE_READY rank='+str(rank) in text,'events':[s for s in text.splitlines() if 'PHASE_' in s or 'status=' in s][-5:],'tail':text[-1000:] if failure else ''})
 record={'phase':phase,'name':metadata['phase_names'][phase],'passed':failure is None and all(rank['ready'] for rank in ranks),'error':failure,'ranks':ranks}
 records.append(record);(base/'run-result.json').write_text(json.dumps(records));emit(record)
 assert record['passed'],'phase failed; inspect saved evidence before any new NPU work'

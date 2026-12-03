"""Keep the compiled v6 kernel unchanged and vary only Host SIMT UB launch configuration."""
import hashlib,json,os,pathlib,subprocess,sys,threading
base=pathlib.Path(sys.argv[1]);probe_base=base.parent;root=probe_base.parent;prefix=root.parent
source=root/'source/dispatch/dispatch-release';runtime=root/'runtime-install';sdk=pathlib.Path('/usr/local/Ascend/cann-9.3.0')
prior=json.loads((probe_base/'run-receipt.json').read_text())
assert prior['hashes'][str(probe_base/'phase.o')]=='a1ec9635ff9069ff87fd33289ba8c2ca38468352998545219c573e3db33170c2'
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def emit(x):print(json.dumps(x),flush=True)
for name,expected in prior['hashes'].items():assert digest(pathlib.Path(name))==expected
assert not (probe_base/'phase5/rank0.log').exists(),'previous phase may have run; inspect it before resuming'
assert not (base/'run-receipt.json').exists(),'launch configuration probe already attempted'
command=['g++','-std=c++14','-DUBX_EP_SIZE=16','-I'+str(root/'source/src/include'),'-I'+str(source/'include'),'-I'+str(source/'third_party/TileXR/include'),'-I'+str(source/'tests/hardware'),'-I'+str(sdk/'include'),'-I'+str(sdk/'pkg_inc'),'-I'+str(sdk/'pkg_inc/runtime'),str(base/'ep16_phase_host.cpp'),'-L'+str(runtime/'lib'),'-L'+str(sdk/'lib64'),'-L/usr/local/Ascend/driver/lib64/driver','-Wl,-rpath,'+str(runtime/'lib'),'-ltile-comm','-lascendcl','-lruntime','-ldl','-pthread','-o',str(base/'phase-host')]
r=subprocess.run(command,capture_output=True,timeout=90)
(base/'host-compile.stdout').write_bytes(r.stdout);(base/'host-compile.stderr').write_bytes(r.stderr)
emit({'stage':'host-compile','exit_code':r.returncode,'tail':r.stderr.decode(errors='replace')[-3000:] if r.returncode else ''});assert r.returncode==0
metadata={'kernel_sha256':digest(probe_base/'phase.o'),'host_sha256':digest(base/'phase-host'),'changed':'set task.localMemorySize from ACL_DEV_ATTR_UBUF_PER_VECTOR_CORE','devices':[0,1,2,3]}
(base/'run-receipt.json').write_text(json.dumps(metadata))
env=dict(os.environ)
for key in list(env):
 if key.startswith(('TILEXR_','UBX_','HCCL_')) or key in ('ASCEND_VISIBLE_DEVICES','ASCEND_RT_VISIBLE_DEVICES'):env.pop(key,None)
env.update(TILEXR_UDMA_ROOTINFO_PATH='/etc/new_hccl_rootinfo.json',TILEXR_LOG_LEVEL='info')
env['LD_LIBRARY_PATH']=':'.join([str(runtime/'lib'),'/usr/local/Ascend/driver/lib64/driver',env.get('LD_LIBRARY_PATH','')])
sys.path.insert(0,str(source/'tests/hardware'))
from control_plane import Gate,Handler,Server
from clock_calibration import wait_group
records=[]
for phase in (5,6,2,3):
 directory=base/('phase'+str(phase));directory.mkdir()
 probe=prefix/'urma-connect-c8cda59a7ffa'
 r=subprocess.run(['/usr/bin/python3',str(probe/'ops/npu_status.py'),str(probe/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=155)
 occupancy=json.loads(r.stdout);(directory/'occupancy.json').write_text(json.dumps(occupancy))
 emit({'stage':'occupancy','phase':phase,'checked_at':occupancy.get('checked_at'),'summary':occupancy.get('summary')})
 assert r.returncode==0 and occupancy.get('safe_to_use'),'server busy/unknown; phase not launched'
 port=21500+phase;comm_port=21600+phase*40
 commands=[('rank'+str(rank),[str(base/'phase-host'),str(rank),str(rank),str(comm_port),str(port),str(probe_base/'phase.o'),str(phase),'1']) for rank in range(4)]
 failure=None
 with Server(('127.0.0.1',port),Handler) as server:
  server.gate=Gate(str(port),4);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
  try:wait_group(commands,directory,env,60)
  except Exception as error:failure=str(error)
  finally:server.gate.abort('phase finished');server.shutdown();thread.join()
 ranks=[]
 for rank in range(4):
  p=directory/('rank'+str(rank)+'.log');text=p.read_text(errors='replace') if p.exists() else ''
  ranks.append({'rank':rank,'ready':'PHASE_READY rank='+str(rank) in text,'events':[s for s in text.splitlines() if any(v in s for v in ('PHASE_','LAUNCH_UB','VF_VALUE','CQ_STATUS'))][-5:],'tail':text[-1200:] if failure else ''})
 record={'phase':phase,'passed':failure is None and all(rank['ready'] for rank in ranks),'error':failure,'ranks':ranks}
 records.append(record);(base/'run-result.json').write_text(json.dumps(records));emit(record)
 assert record['passed'],'phase failed; inspect retained effects before further work'

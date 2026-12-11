"""Run one BS512 clock-aligned full-profile batch with scoped NPU process cleanup."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout,redirect_stderr
from pathlib import Path
import hashlib,json,os,re,shutil,signal,socket,sys,time,traceback
import subprocess

def occupants(device):
 text=subprocess.check_output(['npu-smi','info','-t','proc-mem','-i',str(device)],text=True,timeout=12)
 assert re.search(rf'NPU ID\s*:\s*{device}\b',text),'device identity indeterminate'
 pids={int(p) for p in re.findall(r'Process id\s*:\s*(\d+)',text,re.I)}
 assert pids or 'No process in device' in text,'occupancy indeterminate'
 return pids

def all_occupants():
 with ThreadPoolExecutor(max_workers=8) as pool:return set().union(*pool.map(occupants,range(16)))

def identity(pid):
 try:return (Path('/proc')/str(pid)/'stat').read_text().rsplit(') ',1)[1].split()[19]
 except (FileNotFoundError,ProcessLookupError):return None

def stop_observed_supervisor():
 # Target only the MPI proxy observed above the four alltoall_test occupants.
 # Match PID, start time, name and a current NPU descendant; never stop its login shell.
 expected_pid,expected_start,expected_name=1342526,'861914','hydra_pmi_proxy'
 if identity(expected_pid)!=expected_start:return {'supervisor_term_sent':0,'supervisor_kill_sent':0}
 stat=(Path('/proc')/str(expected_pid)/'stat').read_text()
 assert stat.split(' (',1)[1].rsplit(') ',1)[0]==expected_name
 related=False
 for child in all_occupants():
  current=child
  for _ in range(5):
   if current==expected_pid:related=True;break
   if current<=1:break
   try:current=int((Path('/proc')/str(current)/'stat').read_text().rsplit(') ',1)[1].split()[1])
   except (FileNotFoundError,ProcessLookupError):break
 assert related,'observed supervisor no longer owns an NPU occupant'
 report={'supervisor_term_sent':0,'supervisor_kill_sent':0}
 for sig,label in [(signal.SIGTERM,'supervisor_term_sent'),(signal.SIGKILL,'supervisor_kill_sent')]:
  if identity(expected_pid)!=expected_start:break
  try:os.kill(expected_pid,sig);report[label]+=1
  except ProcessLookupError:break
  time.sleep(2)
 return report

def release():
 counts={'term_sent':0,'kill_sent':0}
 for _ in range(5):
  pids=all_occupants()
  if not pids:
   # A newly launched benchmark may appear between samples; handle its actual PIDs
   # in this bounded cleanup rather than claiming the first empty sample is stable.
   time.sleep(2);pids=all_occupants()
   if not pids:return counts
  assert not pids.intersection({0,1,os.getpid(),os.getppid()})
  identities={p:identity(p) for p in pids}
  for sig,label in [(signal.SIGTERM,'term_sent'),(signal.SIGKILL,'kill_sent')]:
   for p,stamp in identities.items():
    if stamp is None or identity(p)!=stamp:continue
    try:os.kill(p,sig);counts[label]+=1
    except ProcessLookupError:pass
   time.sleep(3)
 assert not all_occupants(),'NPU occupation persists after cleanup'
 time.sleep(2);assert not all_occupants(),'NPU devices did not stay idle'
 return counts

def available_port():
 # Only the controller and four communicator bootstrap listeners consume fixed ports.
 # Probe serially; do not retain 1300 sockets or hide EMFILE as port occupancy.
 import errno
 for port in range(18000,46000,377):
  try:
   for offset in (0,23,42,64,214):
    with socket.socket() as probe:probe.bind(('0.0.0.0',port+offset))
   return port
  except OSError as error:
   if error.errno!=errno.EADDRINUSE:raise
 raise RuntimeError('required coordination port set unavailable')

def main():
 root=Path(sys.argv[1]);revision=sys.argv[2];attempt=int(sys.argv[3]);assert 1<=attempt<=99
 config=json.loads(sys.argv[4]) if len(sys.argv)>4 else {}
 percent=float(config.get('percent',32.5));assert percent in (0.0,32.5)
 tag='32p5' if percent==32.5 else '0'
 host=config.get('host','root@90.90.93.188');assert host in ('root@90.90.93.188','root@90.90.93.84','root@90.90.93.184','root@90.90.93.79')
 target84=host.endswith('.84');target184=host.endswith('.184')
 assert (root/'build-revision').read_text().strip()==revision
 assert (root/'build-status.txt').read_text().strip()=='complete 0'
 tail_diagnostics=config.get('tail_diagnostics',False);assert isinstance(tail_diagnostics,bool)
 saved_mode=(root/'build-tail-diagnostics').read_text().strip() if (root/'build-tail-diagnostics').exists() else 'OFF'
 assert saved_mode==('ON' if tail_diagnostics else 'OFF'),'build diagnostic mode differs'
 late_observe=config.get('nda_late_observe',False);assert isinstance(late_observe,bool)
 if late_observe:
  os.environ['UBX_EP16_NDA_LATE_OBSERVE']='1'
 else:os.environ.pop('UBX_EP16_NDA_LATE_OBSERVE',None)
 if 'kernel_reference_root' in config:
  assert late_observe,'retained kernels are only used by the late-observation experiment'
  reference=Path(config['kernel_reference_root'])
  assert reference==Path('/root/ubx-ep16-urma-904079d14f44') and reference!=root
  assert (reference/'build-revision').read_text().strip()=='904079d14f44ad990b995f453849021d4f528d25'
  assert (reference/'build-status.txt').read_text().strip()=='complete 0'
  provenance={}
  for name in ('ubx_dispatch_ep16.o','ubx_dispatch_round_barrier.o'):
   source=reference/'dispatch-build'/name;target=root/'dispatch-build'/name
   assert source.is_file() and target.is_file()
   backup=target.with_name(name+'.generated')
   if not backup.exists():shutil.copy2(target,backup)
   shutil.copy2(source,target)
   source_hash=hashlib.sha256(source.read_bytes()).hexdigest()
   assert hashlib.sha256(target.read_bytes()).hexdigest()==source_hash
   provenance[name]=source_hash
  (root/'retained-kernel-provenance.json').write_text(json.dumps({'reference':str(reference),'sha256':provenance}))
 if target184:
  previous=Path(config['clock_artifacts']);assert previous==Path('/root/ubx-ep32-source-00ed054.iNcRKRtv')
  clock_revision=(previous/'clock/.ubx-clock-revision').read_text().strip()
  assert clock_revision=='3c7195b5fc8bc1584fcb05f891bc32d07e359dff','unexpected retained clock revision'
  assert Path(config['clock_install'])==previous/'clock-install'
  for name in ('ubx_clock_calibrate','ubx_clock_wait.o'):
   source=previous/'build'/name;target=root/'dispatch-build'/name
   assert source.is_file()
   if target.exists():assert hashlib.sha256(target.read_bytes()).digest()==hashlib.sha256(source.read_bytes()).digest()
   else:shutil.copy2(source,target)
  symbols=subprocess.check_output(['readelf','-sW',str(root/'dispatch-build/ubx_clock_wait.o')],text=True,timeout=15)
  assert 'ubx_clock_probe' in symbols and 'TileXRClockSleepAt' in symbols,'retained clock ELF missing required entry'
  provenance={'revision':clock_revision,'source_root':str(previous),'artifacts':{name:hashlib.sha256((root/'dispatch-build'/name).read_bytes()).hexdigest() for name in ('ubx_clock_calibrate','ubx_clock_wait.o')}}
  (root/'clock-artifacts.json').write_text(json.dumps(provenance))
 assert not (target84 or target184) or all(k in config for k in ('qualification','rootinfo','clock_install'))
 if config.get('skip_qualification'):
  # The user requested operator-only testing and authorized NPU cleanup.
  assert target84 or target184 or host=='root@90.90.93.79'
 else:
  qualification=Path(config.get('qualification','/root/ubx-hccl-qualification/839f2fe249db2e7dab67/record.json'));assert qualification.is_file()
 label=f'bs512-full-nda{tag}-urma-{attempt}';case=root/label;assert not case.exists(),'case already exists; inspect retained evidence'
 phase=root/(label+'-phase.txt');cleanup={}
 def mark(value):phase.write_text(value)
 mark('preflight')
 qualification_status='retained_record'
 if host=='root@90.90.93.79':
  # The user explicitly requested an operator comparison on this host. Its retained
  # eight-card timeout does not qualify this sixteen-card run; preserve that gap.
  assert config.get('skip_qualification')
  saved=Path(config['qualification']);assert saved.is_file() and saved.stat().st_size<8192
  record=json.loads(saved.read_bytes())
  assert record['identity']['host']=='90.90.93.79'
  assert record['identity']['physical_devices']==[0,1,4,5,8,9,12,13]
  assert record['timed_out'] and record['success_rows']==0
  qualification_status='not_covered_retained_8card_timeout'
  (root/(label+'-qualification.json')).write_text(json.dumps(dict(status=qualification_status,record=str(saved),
   retained_devices=record['identity']['physical_devices'],requested_devices=list(range(16)))))
 route=Path(config.get('rootinfo','/root/ubx-urma-bandwidth-397a33d9c9fe/same_zone_across_4p-rootinfo.json'));assert route.is_file()
 copied=root/(label+'-rootinfo.json');copied.write_bytes(route.read_bytes())
 os.environ['TILEXR_UDMA_ROOTINFO_PATH']=str(copied)
 route_layout=config.get('route_layout','shared20');assert route_layout in ('shared16','shared20')
 group=['port_count:4']*(1 if route_layout=='shared16' else 2)+['local_peer_xor:1','local_peer_xor:2','local_peer_xor:3']
 os.environ['TILEXR_UDMA_QP_ROUTE_SPEC']=','.join(group*4)
 os.environ['TILEXR_UDMA_USE_PEER_MEM']='0'
 nics=config.get('nics',[f'hrn5_{device//2}' for device in range(16)])
 assert isinstance(nics,list) and len(nics)==16 and all(isinstance(nic,str) and re.fullmatch(r'[A-Za-z0-9_]+',nic) for nic in nics),'invalid logical-rank NIC list'
 assert all((Path('/sys/class/infiniband')/nic).exists() for nic in set(nics))
 mark('cleanup');cleanup['observed_supervisor']={'supervisor_term_sent':0,'supervisor_kill_sent':0} if host!='root@90.90.93.188' else stop_observed_supervisor()
 cleanup['before_calibration']=release()
 (root/(label+'-cleanup.json')).write_text(json.dumps(cleanup))
 mark('port selection');port=available_port()
 release_dir=root/'source/dispatch/dispatch-release';sys.path.insert(0,str(release_dir/'tests/hardware'))
 import run_dispatch_ep16 as runner
 original=runner.calibrate_local
 def calibrate_then_release(args,nics):
  mark('clock calibration');result=original(args,nics)
  mark('post-calibration cleanup');cleanup['after_calibration']=release()
  (root/(label+'-cleanup.json')).write_text(json.dumps(cleanup))
  mark('dispatch warmup and measured rounds');return result
 runner.calibrate_local=calibrate_then_release
 sys.argv=[str(release_dir/'tests/hardware/run_dispatch_ep16.py'),'--build',str(root/'dispatch-build'),
  '--case-dir',str(root/'fixtures/ep16'),'--output',str(case),'--port',str(port),
  '--bs','512','--profile-mode','full','--warmup','10','--measured','50',
  '--clock-install',config.get('clock_install','/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79/clock-install'),
  '--rdma-two-hop-percent',str(percent),'--nics',*nics]
 with (root/(label+'-controller.log')).open('w') as log,redirect_stdout(log),redirect_stderr(log):
  runner.main()
 mark('validate')
 summary=json.loads((case/'summary.json').read_bytes())
 assert summary['passed'] and summary['clock_aligned'] and summary['round_end_barrier']
 assert summary['stage_details_enabled'] and summary['profile_mode']=='full'
 assert (summary['bs'],summary['warmup'],summary['measured'],summary['rdma_two_hop_percent'])==(512,10,50,percent)
 trace=case/'dispatch.last.trace.json';data=trace.read_bytes();events=json.loads(data)['traceEvents']
 assert {(e['pid'],e['tid']) for e in events if e['name']=='Dispatch'}=={(r,c) for r in range(16) for c in range(56)}
 assert {e['pid'] for e in events if e['name']=='Round barrier'}==set(range(16))
 assert sum(1 for e in events if e.get('cat')=='internal')>0
 for rank in range(16):
  rows=[json.loads(line) for line in (case/f'rank{rank}/rounds.jsonl').read_text().splitlines()]
  assert len(rows)==60 and all(r['verified'] for r in rows)
 row=dict(passed=True,revision=revision,host=host,bs=512,percent=percent,tail_diagnostics=tail_diagnostics,route_layout=route_layout,backend='urma-payload-plus-directed-nda' if percent else 'urma-payload-plus-mem-relay',
  profile_mode='full',warmup=10,measured=50,clock_aligned=True,round_end_barrier=True,qualification_status=qualification_status,
  rank_mean_us=summary['rank_mean_us'],round_max_mean_us=summary['round_rank_max_mean_us'],
  round_max_p95_us=summary['round_rank_max_p95_us'],skew_us=summary['max_rank_start_skew_us'],
  route_sha256=summary['route_sha256'],event_count=summary['event_count'],trace=str(trace),
  trace_sha256=hashlib.sha256(data).hexdigest(),cleanup=cleanup)
 (root/(label+'-receipt.json')).write_text(json.dumps(row));mark('complete');print(json.dumps(row,separators=(',',':')))
if __name__=='__main__':
 try:main()
 except Exception:
  traceback.print_exc();raise SystemExit(1)

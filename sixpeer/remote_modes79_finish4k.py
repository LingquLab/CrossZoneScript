"""Run one packet/profile across 3, 9 and 12 peers, preserving each success."""
import hashlib,json,os,pathlib,random,shlex,signal,socket,subprocess,sys,time
from health import check_cards_idle
root=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc')
profile,size=sys.argv[1],int(sys.argv[2])
assert (profile=='a' and size==4096) or (profile in ['pair_fold','reduce8'] and size in [7168,8192,16384])
previous=root/f'formal-modes-{profile}-{size}-tail1'
output=root/f'formal-modes-{profile}-{size}-tail2';output.mkdir()
assert hashlib.sha256((root/'rootinfo-compatible.json').read_bytes()).hexdigest()=='23cbec71ad627fa3ac488a35c9600bdd96bcec5e1c010a901c7cf923813bdb1a'
setup='set -e\nsource /usr/local/Ascend/ascend-toolkit/set_env.sh\n'
setup+='export LD_LIBRARY_PATH='+shlex.quote(str(root/'urma-install/lib'))+':/usr/local/Ascend/driver/lib64:/root/deepep-build-validation/ep16-2x8p-5abd8cb157e1-host79-v1/source/third-party/shmem/install/shmem/lib:${LD_LIBRARY_PATH:-}\n'
setup+='export TILEXR_UDMA_ROOTINFO_PATH='+shlex.quote(str(root/'rootinfo-compatible.json'))+'\n'
def idle(name):
 observations=[];deadline=time.monotonic()+600
 while True:
  state=check_cards_idle();observations.append({'time':time.time(),**state})
  (output/(name+'-occupancy.json')).write_text(json.dumps(observations))
  if state['idle16']:return state
  assert time.monotonic()<deadline,'Devices occupied; next workload not started'
  time.sleep(5)
def free_port():
 for _ in range(100):
  base=random.SystemRandom().randrange(12000,58000);sockets=[]
  try:
   for delta in (0,20,60,200,240):
    sock=socket.socket();sockets.append(sock);sock.bind(('127.0.0.1',base+delta))
   return base
  except OSError:pass
  finally:
   for sock in sockets:sock.close()
 raise RuntimeError('No free port block')
records=json.loads((previous/'index.json').read_text())
assert len(records)==31 and all(item['row']['passed'] for item in records)
completed={(item['row']['peers'],item['row']['backend'],item['row']['repeat'],item['row']['bs_label']) for item in records}
assert len(completed)==len(records)
# 旧任务已退出；不允许与仍存活的同任务设备程序重叠。
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 try:command=(proc/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
 except OSError:continue
 assert not (str(root) in command and any(name in command for name in ['ubx_ep16_first_hop ', 'ubx_clock_calibrate ', 'run_ep16_sixpeer.py '])), 'Owned workload still active'
(output/'index.json').write_text(json.dumps(records,indent=2))
for peers in [3,9,12]:
 short,revision=('a1ae3eb','a1ae3eb0182265a07a730bbdf91bfb94ee1f71f1') if peers==9 else ('03592af','03592affa6d6ef2f96e7c45fee312ad856c9a128')
 smoke=json.loads((root/'smoke-all-modes-host79/receipt.json').read_text())
 assert smoke['status']=='PASS' and all(any(r['peers']==peers and r['backend']==backend and r['revision']==revision and r['passed'] for r in smoke['smoke']) for backend in ['mem','urma'])
 build=root/f'build-{short}-p{peers}'
 receipt=json.loads((root/f'build-{short}-p{peers}.receipt.json').read_text())
 for name,digest in receipt['artifacts'].items():assert hashlib.sha256((build/name).read_bytes()).hexdigest()==digest
 for backend in ['urma','mem']:
  for repeat in range(3):
   for bs in [256,512]:
    if (peers,backend,repeat,bs) in completed:continue
    name=f'p{peers}-{backend}-r{repeat}-bs{bs}';idle(name+'-pre');case=output/name;port=free_port()
    argv=['python3',str(root/f'source-{short}/dispatch/dispatch-release/tests/hardware/run_ep16_sixpeer.py'),'--build',str(build),'--clock-install',str(root/'clock-install'),'--output',str(case),'--backend',backend,'--peers',str(peers),'--profile',profile,'--token-bytes',str(size),'--bs',str(bs),'--repeats','1','--warmup','10','--measured','50','--port',str(port)]
    with (output/(name+'.log')).open('xb') as log:
     p=subprocess.Popen(['bash','-c',setup+shlex.join(argv)],stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
     try:code=p.wait(timeout=550)
     except subprocess.TimeoutExpired:
      os.killpg(p.pid,signal.SIGTERM)
      try:p.wait(timeout=10)
      except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait(timeout=10)
      raise
    assert code==0,name+' failed; inspect saved index without replay'
    row,=json.loads((case/'summary.json').read_text())
    tokens=bs//2 if profile=='a' else (bs*25//32 if profile=='pair_fold' else bs)//(2 if size==16384 else 1)
    assert row['passed'] and row['bytes_per_rank']==peers*tokens*size and row['directed_paths']==16*peers and row['warmup']==10 and row['measured']==50
    row.update(repeat=repeat,peers=peers,revision=revision)
    records.append({'row':row,'path':str(case/f'repeat0-bs{bs}'),'port':port})
    (output/'index.json').write_text(json.dumps(records,indent=2))
keys=['peers','backend','repeat','bs_label','token_bytes','tokens_per_peer','bytes_per_rank','forwarders_per_rank','mem_schedule','slowest_rank','per_card_effective_GBps','aggregate_effective_GBps','start_skew_us','revision']
assert len(records)==36
result={'status':'PASS','host':'90.90.93.79','profile':profile,'token_bytes':size,'output':str(output),'cases':36,'preserved_cases':31,'new_cases':5,'rows':[{key:item['row'][key] for key in keys} for item in records],'post':idle('final')}
(output/'receipt.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))

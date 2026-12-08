"""Preserve seven completed measurements and execute only the 29 missing matrix entries."""
import hashlib,json,os,pathlib,random,shlex,signal,socket,subprocess,sys,time
from health import check_cards_idle
root=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc');build=root/'build-68d5bb6'
revision='68d5bb6878a8f87c7674cce5055f8cc713929aaa'
smoke=json.loads((root/'smoke2.receipt.json').read_text());assert smoke['status']=='PASS' and smoke['revision']==revision
receipt=json.loads((root/'build-68d5bb6.receipt.json').read_text())
for name,digest in receipt['artifacts'].items():assert hashlib.sha256((build/name).read_bytes()).hexdigest()==digest
assert hashlib.sha256((root/'rootinfo-compatible.json').read_bytes()).hexdigest()==smoke['rootinfo']['sha256']
output=root/'full-tail-68d5bb6';output.mkdir()
records={}
for backend in ['mem','urma']:
 path=root/'full-68d5bb6'/('a-'+backend)/'summary.json'
 for row in json.loads(path.read_text()):
  assert row['passed'];key=('a',backend,row['repeat'],row['bs_label'])
  assert key not in records
  records[key]={'row':row,'path':str(path.parent/f"repeat{row['repeat']}-bs{row['bs_label']}")}
assert len(records)==7
setup='set -e\nsource /usr/local/Ascend/ascend-toolkit/set_env.sh\n'
setup+='export LD_LIBRARY_PATH='+shlex.quote(str(root/'urma-install/lib'))+':/usr/local/Ascend/driver/lib64:/root/deepep-build-validation/ep16-2x8p-5abd8cb157e1-host79-v1/source/third-party/shmem/install/shmem/lib:${LD_LIBRARY_PATH:-}\n'
setup+='export TILEXR_UDMA_ROOTINFO_PATH='+shlex.quote(str(root/'rootinfo-compatible.json'))+'\n'
def wait_idle(name):
 observations=[];deadline=time.monotonic()+120
 while True:
  state=check_cards_idle();observations.append({'time':time.time(),**state})
  (output/(name+'-occupancy.json')).write_text(json.dumps(observations))
  if state['idle16']:return state
  assert time.monotonic()<deadline,'Devices did not become idle within 120 seconds'
  time.sleep(5)
def free_port_block():
 for _ in range(100):
  base=random.SystemRandom().randrange(12000,58000);sockets=[]
  try:
   for delta in (0,20,60,200,240):
    sock=socket.socket();sockets.append(sock);sock.bind(('127.0.0.1',base+delta))
   return base
  except OSError:pass
  finally:
   for sock in sockets:sock.close()
 raise RuntimeError('No available communication port block')
def save_index():
 (output/'index.json').write_text(json.dumps([{'profile':key[0],'backend':key[1],'repeat':key[2],'bs':key[3],**value} for key,value in records.items()],indent=2))
save_index()
for profile,size in [('a',4096),('pair_fold',8192),('reduce8',8192)]:
 for backend in ['mem','urma']:
  for repeat in range(3):
   for bs in [256,512]:
    key=(profile,backend,repeat,bs)
    if key in records:continue
    name=f'{profile}-{backend}-r{repeat}-bs{bs}'
    wait_idle(name+'-pre');port=free_port_block();case=output/name
    argv=['python3',str(root/'source-68d5bb6/dispatch/dispatch-release/tests/hardware/run_ep16_sixpeer.py'),'--build',str(build),'--clock-install',str(root/'clock-install'),'--output',str(case),'--backend',backend,'--profile',profile,'--token-bytes',str(size),'--bs',str(bs),'--repeats','1','--warmup','10','--measured','50','--port',str(port)]
    with (output/(name+'.log')).open('xb') as log:
     p=subprocess.Popen(['bash','-c',setup+shlex.join(argv)],stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
     try:code=p.wait(timeout=550)
     except subprocess.TimeoutExpired:
      os.killpg(p.pid,signal.SIGTERM)
      try:p.wait(timeout=10)
      except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait(timeout=10)
      raise
    assert code==0,name+' failed; preserve the index and inspect logs'
    row,=json.loads((case/'summary.json').read_text());tokens=bs//2 if profile=='a' else bs*25//32 if profile=='pair_fold' else bs
    assert row['passed'] and row['bytes_per_rank']==6*tokens*size and row['directed_paths']==96 and row['measured']==50 and row['warmup']==10
    row['repeat']=repeat
    records[key]={'row':row,'path':str(case/f'repeat0-bs{bs}'),'port':port};save_index()
assert len(records)==36
sys.path.insert(0,str(root/'source-68d5bb6/dispatch/dispatch-release/tests/hardware'))
from run_ep16_sixpeer import incremental_bandwidth
results=[]
for profile in ['a','pair_fold','reduce8']:
 for backend in ['mem','urma']:
  rows=[records[(profile,backend,r,bs)]['row'] for r in range(3) for bs in [256,512]]
  slopes=incremental_bandwidth(rows);assert len(slopes)==3 and all(x['per_card_incremental_GBps'] is not None for x in slopes)
  compact=[]
  for row in rows:
   item={key:row[key] for key in ['traffic_profile','backend','bs_label','repeat','token_bytes','tokens_per_peer','bytes_per_rank','forwarders_per_rank','mem_schedule','slowest_rank','per_card_effective_GBps','aggregate_effective_GBps','start_skew_us']}
   if backend=='urma':
    item['wqe_to_doorbell_max_rank_mean_us']=max(x['wqe_to_doorbell']['mean_us'] for x in row['per_rank'].values())
    item['doorbell_to_cqe_max_rank_mean_us']=max(x['doorbell_to_cqe']['mean_us'] for x in row['per_rank'].values())
   compact.append(item)
  results.append({'profile':profile,'backend':backend,'rows':compact,'slopes':slopes})
final={'status':'PASS','host':'90.90.93.79','revision':revision,'output':str(output),'preserved_cases':7,'new_cases':29,'post':wait_idle('final'),'results':results}
(output/'receipt.json').write_text(json.dumps(final,indent=2));text=json.dumps(final);assert len(text.encode())<60000;print(text)

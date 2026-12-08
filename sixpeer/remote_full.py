"""Run the six fixed A/Combine configurations; retain all samples and three independent slopes."""
import hashlib,json,os,pathlib,shlex,signal,subprocess,time
from health import check_cards_idle
root=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc');build=root/'build-68d5bb6'
revision='68d5bb6878a8f87c7674cce5055f8cc713929aaa'
smoke=json.loads((root/'smoke2.receipt.json').read_text());assert smoke['status']=='PASS' and smoke['revision']==revision
receipt=json.loads((root/'build-68d5bb6.receipt.json').read_text())
for name,digest in receipt['artifacts'].items():assert hashlib.sha256((build/name).read_bytes()).hexdigest()==digest
assert hashlib.sha256((root/'rootinfo-compatible.json').read_bytes()).hexdigest()==smoke['rootinfo']['sha256']
output=root/'full-68d5bb6';output.mkdir()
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
results=[]
for profile,size in [('a',4096),('pair_fold',8192),('reduce8',8192)]:
 for backend in ['mem','urma']:
  name=profile+'-'+backend
  wait_idle(name+'-pre')
  case=output/name
  argv=['python3',str(root/'source-68d5bb6/dispatch/dispatch-release/tests/hardware/run_ep16_sixpeer.py'),'--build',str(build),'--clock-install',str(root/'clock-install'),'--output',str(case),'--backend',backend,'--profile',profile,'--token-bytes',str(size),'--bs','256','512','--repeats','3','--warmup','10','--measured','50','--port',str(22000+len(results)*4000)]
  with (output/(name+'.log')).open('xb') as log:
   p=subprocess.Popen(['bash','-c',setup+shlex.join(argv)],stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
   try:code=p.wait(timeout=1800)
   except subprocess.TimeoutExpired:
    os.killpg(p.pid,signal.SIGTERM)
    try:p.wait(timeout=10)
    except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait(timeout=10)
    raise
  assert code==0,name+' failed; preserve completed cases and inspect logs'
  rows=json.loads((case/'summary.json').read_text());slopes=json.loads((case/'incremental.json').read_text())
  assert len(rows)==6 and len(slopes)==3
  for row in rows:
   bs=row['bs_label'];tokens=bs//2 if profile=='a' else bs*25//32 if profile=='pair_fold' else bs
   assert row['passed'] and row['bytes_per_rank']==6*tokens*size and row['directed_paths']==96
   assert row['warmup']==10 and row['measured']==50
  assert all(row['per_card_incremental_GBps'] is not None for row in slopes)
  compact=[]
  for row in rows:
   item={key:row[key] for key in ['traffic_profile','backend','bs_label','repeat','token_bytes','tokens_per_peer','bytes_per_rank','forwarders_per_rank','mem_schedule','slowest_rank','per_card_effective_GBps','aggregate_effective_GBps','start_skew_us']}
   if backend=='urma':
    item['wqe_to_doorbell_max_rank_mean_us']=max(x['wqe_to_doorbell']['mean_us'] for x in row['per_rank'].values())
    item['doorbell_to_cqe_max_rank_mean_us']=max(x['doorbell_to_cqe']['mean_us'] for x in row['per_rank'].values())
   compact.append(item)
  result={'profile':profile,'backend':backend,'rows':compact,'slopes':slopes,'post':wait_idle(name+'-post')}
  results.append(result)
  (output/'completed.json').write_text(json.dumps(results,indent=2))
final={'status':'PASS','host':'90.90.93.79','revision':revision,'output':str(output),'rootinfo_sha256':smoke['rootinfo']['sha256'],'configurations':6,'cases':36,'results':results}
(output/'receipt.json').write_text(json.dumps(final,indent=2))
text=json.dumps(final);assert len(text.encode())<60000;print(text)

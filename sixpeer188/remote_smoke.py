import hashlib,json,os,pathlib,shlex,signal,subprocess,sys,time
from health import check_cards_idle
root=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc');build=root/'build-ffd3a83'
def wait_idle(phase):
 observations=[];deadline=time.monotonic()+120
 while True:
  state=check_cards_idle();observations.append({'time':time.time(),**state})
  (root/('smoke4-idle-'+phase+'.json')).write_text(json.dumps(observations))
  if state['idle16']:return state
  assert time.monotonic()<deadline,'Host79 remained busy or indeterminate for 120 seconds'
  time.sleep(5)
pre=wait_idle('start')
receipt=json.loads((root/'build-ffd3a83.receipt.json').read_text())
for name,digest in receipt['artifacts'].items():assert hashlib.sha256((build/name).read_bytes()).hexdigest()==digest
scripts=pathlib.Path(__file__).resolve().parent
sdk='/root/deepep-build-validation/frozen-A-sdk-host188-v1/shmem/lib'
setup='set -e\nsource /usr/local/Ascend/ascend-toolkit/set_env.sh\n'
setup+='export LD_LIBRARY_PATH='+shlex.quote(str(root/'urma-install/lib'))+':/usr/local/Ascend/driver/lib64:'+shlex.quote(sdk)+':${LD_LIBRARY_PATH:-}\n'
setup+='export TILEXR_UDMA_ROOTINFO_PATH='+shlex.quote(str(root/'rootinfo-compatible.json'))+'\n'
def run(name,argv,timeout):
 with (root/(name+'.log')).open('xb') as log:
  p=subprocess.Popen(['bash','-c',setup+shlex.join(argv)],stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  try:code=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=10)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait(timeout=10)
   raise
 assert code==0,name+' failed; inspect task-local log'
run('generate-topology',['python3',str(scripts/'generate_topology.py')],90)
run('normalize-rootinfo',['python3',str(scripts/'normalize_rootinfo.py')],30)
results=[]
for backend,size,bs,profile in [('mem',8192,512,'reduce8'),('urma',8192,512,'pair_fold'),('urma',7168,512,'reduce8'),('mem',16384,512,'reduce8'),('urma',16384,512,'pair_fold')]:
 wait_idle(profile+'-'+backend)
 output=root/f'smoke2-{profile}-{backend}-{size}'
 run(f'smoke2-{profile}-{backend}-{size}',['python3',str(root/'source-ffd3a83/dispatch/dispatch-release/tests/hardware/run_ep16_sixpeer.py'),'--build',str(build),'--clock-install',str(root/'clock-install'),'--output',str(output),'--backend',backend,'--profile',profile,'--token-bytes',str(size),'--bs',str(bs),'--repeats','1','--warmup','1','--measured','2'],550)
 rows=json.loads((output/'summary.json').read_text());assert len(rows)==1 and rows[0]['passed']
 row=rows[0];assert row['directed_paths']==96 and row['bytes_per_rank']==6*((400 if profile=='pair_fold' else 512)//(2 if size==16384 else 1))*size
 results.append({k:row[k] for k in ['traffic_profile','backend','bs_label','token_bytes','tokens_per_peer','bytes_per_rank','forwarders_per_rank','slowest_rank','per_card_effective_GBps','start_skew_us']})
post=check_cards_idle();assert post['idle16'],'Smoke workers did not release all devices'
result={'status':'PASS','revision':'ffd3a83121f9628f281cc39c1bba114b137c0dcb','pre':pre,'post':post,'rootinfo':json.loads((root/'rootinfo-compatible.receipt.json').read_text()),'smoke':results,'performance_conclusion':'NOT_ASSESSED_FROM_SMOKE'}
(root/'smoke2.receipt.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))

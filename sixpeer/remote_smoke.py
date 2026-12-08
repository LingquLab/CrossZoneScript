import hashlib,json,os,pathlib,shlex,signal,subprocess,sys
from health import check_cards_idle
root=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc');build=root/'build-d6eae82'
pre=check_cards_idle();assert pre['idle16'],'Host79 is not idle16; no workload started'
receipt=json.loads((root/'build-d6eae82.receipt.json').read_text())
for name,digest in receipt['artifacts'].items():assert hashlib.sha256((build/name).read_bytes()).hexdigest()==digest
scripts=pathlib.Path(__file__).resolve().parent
sdk='/root/deepep-build-validation/ep16-2x8p-5abd8cb157e1-host79-v1/source/third-party/shmem/install/shmem/lib'
setup='set -e\nsource /usr/local/Ascend/ascend-toolkit/set_env.sh\n'
setup+='export LD_LIBRARY_PATH='+shlex.quote(str(root/'urma-install/lib'))+':/usr/local/Ascend/driver/lib64:'+shlex.quote(sdk)+':${LD_LIBRARY_PATH:-}\n'
setup+='export TILEXR_UDMA_ROOTINFO_PATH='+shlex.quote(str(root/'rootinfo-current.json'))+'\n'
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
results=[]
for backend,size,bs in [('mem',4096,256),('urma',8192,512)]:
 assert check_cards_idle()['idle16'],'Device occupancy changed before smoke'
 output=root/f'smoke-{backend}-{size}'
 run(f'smoke-{backend}-{size}',['python3',str(root/'source-d6eae82/dispatch/dispatch-release/tests/hardware/run_ep16_sixpeer.py'),'--build',str(build),'--clock-install',str(root/'clock-install'),'--output',str(output),'--backend',backend,'--token-bytes',str(size),'--bs',str(bs),'--repeats','1','--warmup','1','--measured','2'],550)
 rows=json.loads((output/'summary.json').read_text());assert len(rows)==1 and rows[0]['passed']
 row=rows[0];assert row['directed_paths']==96 and row['bytes_per_rank']==3*bs*4096
 results.append({k:row[k] for k in ['backend','bs_label','token_bytes','tokens_per_peer','bytes_per_rank','forwarders_per_rank','slowest_rank','per_card_effective_GBps','start_skew_us']})
post=check_cards_idle();assert post['idle16'],'Smoke workers did not release all devices'
result={'status':'PASS','revision':'d6eae82f05bad7aa53a14054448ecb68f53a0b94','pre':pre,'post':post,'rootinfo':json.loads((root/'rootinfo-current.receipt.json').read_text()),'smoke':results,'performance_conclusion':'NOT_ASSESSED_FROM_SMOKE'}
(root/'smoke.receipt.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))

"""Check both backends for new peer mappings before formal measurements."""
import hashlib,json,os,pathlib,random,shlex,signal,socket,subprocess,time
from health import check_cards_idle
root=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc')
revision='03592affa6d6ef2f96e7c45fee312ad856c9a128'
output=root/'smoke-all-modes-host79';output.mkdir()
assert hashlib.sha256((root/'rootinfo-compatible.json').read_bytes()).hexdigest()=='23cbec71ad627fa3ac488a35c9600bdd96bcec5e1c010a901c7cf923813bdb1a'
setup='set -e\nsource /usr/local/Ascend/ascend-toolkit/set_env.sh\n'
setup+='export LD_LIBRARY_PATH='+shlex.quote(str(root/'urma-install/lib'))+':/usr/local/Ascend/driver/lib64:/root/deepep-build-validation/ep16-2x8p-5abd8cb157e1-host79-v1/source/third-party/shmem/install/shmem/lib:${LD_LIBRARY_PATH:-}\n'
setup+='export TILEXR_UDMA_ROOTINFO_PATH='+shlex.quote(str(root/'rootinfo-compatible.json'))+'\n'
def idle(name):
 state=check_cards_idle();(output/(name+'-occupancy.json')).write_text(json.dumps(state))
 assert state['idle16'],'Host79 is occupied; no next workload started'
 return state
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
records=[]
for peers in [3,9,12]:
 short,revision=('a1ae3eb','a1ae3eb0182265a07a730bbdf91bfb94ee1f71f1') if peers==9 else ('03592af','03592affa6d6ef2f96e7c45fee312ad856c9a128')
 build=root/f'build-{short}-p{peers}'
 receipt=json.loads((root/f'build-{short}-p{peers}.receipt.json').read_text())
 for name,digest in receipt['artifacts'].items():assert hashlib.sha256((build/name).read_bytes()).hexdigest()==digest
 for backend in ['urma','mem']:
  name=f'p{peers}-{backend}';idle(name+'-pre');case=output/name
  argv=['python3',str(root/f'source-{short}/dispatch/dispatch-release/tests/hardware/run_ep16_sixpeer.py'),'--build',str(build),'--clock-install',str(root/'clock-install'),'--output',str(case),'--backend',backend,'--peers',str(peers),'--profile','reduce8','--token-bytes','8192','--bs','512','--repeats','1','--warmup','2','--measured','3','--port',str(free_port())]
  with (output/(name+'.log')).open('xb') as log:
   p=subprocess.Popen(['bash','-c',setup+shlex.join(argv)],stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
   try:code=p.wait(timeout=550)
   except subprocess.TimeoutExpired:
    os.killpg(p.pid,signal.SIGTERM)
    try:p.wait(timeout=10)
    except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait(timeout=10)
    raise
  assert code==0,name+' failed; inspect saved logs without replay'
  row,=json.loads((case/'summary.json').read_text())
  assert row['passed'] and row['bytes_per_rank']==peers*512*8192 and row['directed_paths']==16*peers
  record={'revision':revision,'peers':peers,'backend':backend,'bytes_per_rank':row['bytes_per_rank'],'forwarders_per_rank':row['forwarders_per_rank'],'slowest_rank':row['slowest_rank'],'passed':True,'path':str(case)}
  records.append(record);(output/'index.json').write_text(json.dumps(records,indent=2))
result={'status':'PASS','host':'90.90.93.79','smoke':records,'post':idle('final'),'performance_conclusion':'NOT_ASSESSED_FROM_SMOKE'}
(output/'receipt.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))

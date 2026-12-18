
import json,os,pathlib,signal,subprocess,time
root=pathlib.Path(CFG['root']);data=pathlib.Path(CFG['data']);data.mkdir(parents=True,exist_ok=True)
out=data/CFG['label'];out.mkdir(exist_ok=True)
config=out/'config.json';config.write_text(json.dumps(CFG))
def owned():
 rows=[]
 for p in pathlib.Path('/proc').glob('[0-9]*'):
  try:
   env=(p/'environ').read_bytes().split(b'\0')
   if ('MEGAMOE_TEST_RUN_ID='+CFG['run_id']).encode() in env and ('MEGAMOE_TEST_ROOT='+str(root)).encode() in env:
    fields=(p/'stat').read_text().rsplit(')',1)[1].split();rows.append((int(p.name),fields[19]))
  except (OSError,ValueError,IndexError):pass
 return rows
def cleanup():
 for sig in [signal.SIGTERM,signal.SIGKILL]:
  for pid,start in owned():
   if (pid,start) in owned():
    try:os.kill(pid,sig)
    except ProcessLookupError:pass
  time.sleep(1)
env=dict(os.environ)
for key in list(env):
 if key.startswith(('DG_','DEEP_GEMM_')):env.pop(key)
env.update(WORLD_SIZE='8',RANK=str(CFG['node']),MASTER_ADDR='7.248.102.57',MASTER_PORT=str(CFG['port']),OMP_NUM_THREADS='1',PYTHONDONTWRITEBYTECODE='1',PYTHONUNBUFFERED='1',PYTHONPATH=CFG['source'],DG_JIT_CACHE_DIR=str(root/'jit'/CFG['kind']),HCCL_NPU_SOCKET_PORT_RANGE='auto',MEGAMOE_TEST_RUN_ID=CFG['run_id'],MEGAMOE_TEST_ROOT=str(root))
env.update(CFG.get('experiment_env',{}))
env.update(TMPDIR=str(root/'tmp'),TMP=str(root/'tmp'),TEMP=str(root/'tmp'))
with (out/'worker.log').open('x') as log:
 proc=subprocess.Popen(['/usr/local/python3.12.13/bin/python3','-B',str(root/'worker.py'),str(config)],cwd=CFG['source'],env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
 start=pathlib.Path('/proc',str(proc.pid),'stat').read_text().rsplit(')',1)[1].split()[19]
 (out/'owned.json').write_text(json.dumps({'pid':proc.pid,'start_time':start,'run_id':CFG['run_id'],'root':str(root)}))
 try:rc=proc.wait(timeout=CFG['timeout'])
 except subprocess.TimeoutExpired:rc=124;cleanup();proc.wait(timeout=10)
 time.sleep(1)
 for _ in range(3):
  if not owned():break
  cleanup()
 print(json.dumps({'node':CFG['node'],'rc':rc,'owned_remaining':len(owned()),'log':str(out/'worker.log')}))

"""Container supervisor for a prepared case. Actual JIT is blocked by compiler wrappers."""
import json,os,signal,subprocess,sys,time
from pathlib import Path
from constants import ARTIFACTS
ROOT=Path(__file__).parent
CANN='/usr/local/Ascend/cann-9.3.0.P257'

def main():
 branch,bs,mode,run_id,node,port=sys.argv[1:];task=Path(ARTIFACTS[branch]);output=ROOT/'results'/run_id;output.mkdir(parents=True,exist_ok=True)
 env={k:v for k,v in os.environ.items() if not k.startswith('DG_JIT_')}
 env.update(ASCEND_HOME_PATH=str(task/'jit/runtime-cann'),ASCEND_TOOLKIT_HOME=str(task/'jit/runtime-cann'),DG_JIT_CACHE_DIR=str(task/'jit'),DG_JIT_WITH_LINEINFO='0',DG_JIT_KERNEL_DEBUG_INFO='0',DG_JIT_DUMP_ASM='0',PYTHONPATH=str(task/'snapshot')+':'+str(task/'snapshot/tests'),PYTHONDONTWRITEBYTECODE='1',PYTHONUNBUFFERED='1',HCCL_SOCKET_IFNAME='=bond0.700',GLOO_SOCKET_IFNAME='bond0.700',HCCL_HOST_SOCKET_PORT_RANGE='auto',HCCL_CONNECT_TIMEOUT='180',HCCL_EXEC_TIMEOUT='180',OMP_NUM_THREADS='1')
 temporary=ROOT/'scratch'/('node'+node);temporary.mkdir(parents=True,exist_ok=True)
 env.update(TMPDIR=str(temporary),TMP=str(temporary),TEMP=str(temporary),XDG_CACHE_HOME=str(temporary/'cache'))
 env['LD_LIBRARY_PATH']=CANN+'/tools/hcc/aarch64-target-linux-gnu/lib64:'+env.get('LD_LIBRARY_PATH','')
 env['ASCEND_PROCESS_LOG_PATH']=str(output/'device-logs'/('node'+node))
 Path(env['ASCEND_PROCESS_LOG_PATH']).mkdir(parents=True,exist_ok=True)
 argv=[sys.executable,'-m','torch.distributed.run','--nnodes=8','--nproc-per-node=8','--node-rank='+node,'--master-addr=7.248.102.57','--master-port='+port,str(ROOT/'worker.py'),branch,bs,mode,run_id]
 with (output/('node'+node+'-worker.log')).open('w') as log:
  proc=subprocess.Popen(argv,cwd=task/'snapshot',env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  (output/('node'+node+'-supervisor.json')).write_text(json.dumps(dict(pid=proc.pid,argv=argv,run_id=run_id,started_at_epoch=time.time())))
  def stop(*unused):
   if proc.poll() is None:
    os.killpg(proc.pid,signal.SIGTERM)
    try:proc.wait(timeout=10)
    except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait(timeout=10)
  signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
  began=time.monotonic()
  while True:
   try:code=proc.wait(timeout=1);break
   except subprocess.TimeoutExpired:pass
   if (output/('abort-node'+node+'.json')).is_file():stop();code=125;break
   if time.monotonic()-began>=600:stop();code=124;break
 (output/('node'+node+'-exit.json')).write_text(json.dumps(dict(exit_code=code)))
 return code

if __name__=='__main__':raise SystemExit(main())

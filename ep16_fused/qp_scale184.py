import json,subprocess
from transport import find_ssh
CPP=r'''
#include <acl/acl.h>
#include <shmem.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>
int main(int argc,char**argv){
 int rank=atoi(argv[1]),dev=atoi(argv[2]);
 auto ck=[](int rc,const char*s){printf("%s rc=%d\n",s,rc);fflush(stdout);if(rc)exit(1);};
 ck(aclInit(nullptr),"aclInit");ck(aclrtSetDevice(dev),"set_device");
 ck(aclshmemx_set_conf_store_tls(false,nullptr,0),"tls");
 ck(aclshmemx_set_qp_num(ACLSHMEM_DATA_OP_ROCE,atoi(argv[4])),"qp_count");
 aclshmemx_init_attr_t a{};aclshmemx_uniqueid_t uid{};
 a.my_pe=rank;a.n_pes=16;a.local_mem_size=64ULL<<20;a.comm_args=&uid;
 snprintf(a.ip_port,sizeof(a.ip_port),"tcp://127.0.0.1:%s",argv[3]);
 a.option_attr.data_op_engine_type=static_cast<data_op_engine_type_t>(ACLSHMEM_DATA_OP_MTE|ACLSHMEM_DATA_OP_ROCE);
 a.option_attr.shm_init_timeout=40;a.option_attr.shm_create_timeout=40;a.option_attr.control_operation_timeout=40;
 ck(aclshmemx_init_attr(ACLSHMEMX_INIT_WITH_DEFAULT,&a),"shmem_init");
 ck(aclshmem_finalize(),"shmem_finalize");return 0;
}
'''
REMOTE=r'''
import json,pathlib,subprocess,shlex,os,signal
root=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host184-v1/ll-st-bs32-m256-clock-v1');cfg=json.loads((root/'prepare-receipt.json').read_text())
d=root/'qp-scale-diagnostic-v1';assert not d.exists();d.mkdir();(d/'probe.cpp').write_text(CPP)
prefix='source '+shlex.quote(cfg['cann']+'/set_env.sh')+' >/dev/null 2>&1\nexport LD_LIBRARY_PATH='+shlex.quote(cfg['sdk']+'/lib')+':"$LD_LIBRARY_PATH"\n'
def shell(a):return ['bash','--noprofile','--norc','-c',prefix+shlex.join(a)]
cmd=['g++','-std=c++17',str(d/'probe.cpp'),'-I'+cfg['cann']+'/include','-I'+cfg['sdk']+'/include','-L'+cfg['cann']+'/lib64','-L'+cfg['sdk']+'/lib','-lascendcl','-lshmem','-o',str(d/'probe')]
p=subprocess.run(shell(cmd),capture_output=True,text=True,timeout=90);(d/'build.stderr.log').write_text(p.stderr);assert p.returncode==0,'Probe compile failed: '+p.stderr[-1800:]
rows=[]
for qps,port in [(1,24954),(56,24955)]:
 pair=list(range(16))
 q=subprocess.run(shell(['python3',str(root/'check_npu_status.py'),str(root/'env_list.json'),'--wait-timeout','120','--interval','5']),capture_output=True,text=True,timeout=150);assert q.returncode==0,'Devices not idle before probe'
 jobs=[]
 for rank,dev in enumerate(pair):
  f=(d/('qp-'+str(qps)+'-device-'+str(dev)+'.log')).open('w');p=subprocess.Popen(shell([str(d/'probe'),str(rank),str(dev),str(port),str(qps)]),stdout=f,stderr=f,start_new_session=True);jobs.append((dev,p,f))
 for dev,p,f in jobs:
  try:rc=p.wait(timeout=90)
  except subprocess.TimeoutExpired:
   os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=10)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
   rc=124
  f.close();rows.append({'qp_per_peer':qps,'device':dev,'exit_code':rc,'log':(d/('qp-'+str(qps)+'-device-'+str(dev)+'.log')).read_text(errors='replace')[-2000:]})
print(json.dumps({'diagnostic_only':True,'world_size':16,'heap_bytes':67108864,'results':rows},separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input='CPP='+repr(CPP)+'\n'+REMOTE,text=True,capture_output=True,timeout=620)
if p.returncode:raise RuntimeError(p.stderr[-2200:])
print(p.stdout.strip())

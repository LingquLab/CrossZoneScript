# Copyright (c) 2026 TileXR Project.
# 对独立驱动的初始化崩溃增加阶段证据和可用时的GDB栈，不修改被测库。
from remote_preflight import ns,root
from pathlib import Path
import shlex,json,base64,hashlib,concurrent.futures
base='/cache/grouped-validation-d6ed91a6';evidence=root/'harness-debug';evidence.mkdir(exist_ok=True)
def call(i,cmd,data=None,timeout=120,label='query'):
 p=ns['cloud'](i,cmd,input=data,capture_output=True,timeout=timeout)
 (evidence/(label+'-node'+str(i)+'.out')).write_bytes(p.stdout);(evidence/(label+'-node'+str(i)+'.err')).write_bytes(p.stderr);return p
src=(Path(__file__).parent/'alltoall_verify.cpp').read_text()
src=src.replace('MPI_Init(&argc, &argv);','std::cerr<<"TRACE before MPI_Init"<<std::endl; MPI_Init(&argc, &argv); std::cerr<<"TRACE after MPI_Init"<<std::endl;')
src=src.replace('MPI_Comm local;','std::cerr<<"TRACE rank="<<rankId<<" before shared split"<<std::endl; MPI_Comm local;')
src=src.replace('OK(aclInit(nullptr));','std::cerr<<"TRACE rank="<<rankId<<" before aclInit"<<std::endl; OK(aclInit(nullptr));')
src=src.replace('OK(aclrtSetDevice(device));','std::cerr<<"TRACE rank="<<rankId<<" before setDevice"<<std::endl; OK(aclrtSetDevice(device));')
src=src.replace('if(!rankId) OK(HcclGetRootInfo(&root));','if(!rankId) { std::cerr<<"TRACE before HcclGetRootInfo"<<std::endl; OK(HcclGetRootInfo(&root)); std::cerr<<"TRACE after HcclGetRootInfo"<<std::endl; }')
src=src.replace('MPI_Bcast(&root,sizeof(root),MPI_BYTE,0,MPI_COMM_WORLD);','std::cerr<<"TRACE rank="<<rankId<<" before root Bcast"<<std::endl; MPI_Bcast(&root,sizeof(root),MPI_BYTE,0,MPI_COMM_WORLD); std::cerr<<"TRACE rank="<<rankId<<" after root Bcast"<<std::endl;')
src=src.replace('OK(HcclCommInitRootInfo(ranks,&root,rankId,&hc));','OK(HcclCommInitRootInfo(ranks,&root,rankId,&hc)); std::cerr<<"TRACE rank="<<rankId<<" after HCCL init"<<std::endl;')
p=call(0,'cat > '+base+'/scripts/alltoall_verify_debug.cpp',src.encode(),label='source');assert p.returncode==0
cmd='export LD_LIBRARY_PATH=/usr/local/openmpi/lib:/usr/local/Ascend/cann-9.2.2/aarch64-linux/lib64:${LD_LIBRARY_PATH:-}; mpicxx -g -O0 -std=c++17 '+base+'/scripts/alltoall_verify_debug.cpp -I'+base+'/baseline/off-v2/install/include -I/usr/local/Ascend/cann-9.2.2/aarch64-linux/include -L'+base+'/baseline/off-v2/install/lib -L/usr/local/Ascend/cann-9.2.2/aarch64-linux/lib64 -ltilexr-collectives -ltilexr-diagnostics -ltile-comm -lascendcl -lhccl -pthread -Wl,-rpath,'+base+'/baseline/off-v2/install/lib -o '+base+'/alltoall_verify_debug'
p=call(0,cmd,label='compile');assert p.returncode==0,p.stderr.decode(errors='replace')[-1500:]
p=call(0,'echo DBEGIN; base64 -w0 '+base+'/alltoall_verify_debug; echo; echo DEND',label='fetch')
binary=base64.b64decode(p.stdout.split(b'DBEGIN')[-1].split(b'DEND')[0]);assert binary[:4]==b'\x7fELF'
wrapper='#!/bin/bash\nif test "${OMPI_COMM_WORLD_RANK}" = 0 && command -v gdb >/dev/null; then exec gdb -batch -ex run -ex "thread apply all bt 10" --args '+base+'/alltoall_verify_debug "$@"; else exec '+base+'/alltoall_verify_debug "$@"; fi\n'
for i in range(4):
 p=call(i,'cat > '+base+'/alltoall_verify_debug; chmod 700 '+base+'/alltoall_verify_debug; printf %s '+shlex.quote(wrapper)+' > '+base+'/debug_rank.sh; chmod 700 '+base+'/debug_rank.sh',binary,label='deploy');assert p.returncode==0
mpi=(root/'mpi-command.txt').read_text();outdir=base+'/results/harness-debug-01'
p=call(0,'timeout --kill-after=10 70 '+mpi+' -x HCCL_SOCKET_IFNAME=enp39s0f4v0 -x HCCL_OP_EXPANSION_MODE=AI_CPU -x HCCL_CONNECT_TIMEOUT=120 -x HCCL_WHITELIST_DISABLE=1 '+base+'/rank_runner.sh '+outdir+' '+base+'/baseline/off-v2/install/lib '+base+'/debug_rank.sh hccl check 1048576 1 1 -1 20',timeout=90,label='run')
out=call(0,'tail -n 70 '+outdir+'/rank0.log; echo OTHER_RANK; tail -n 10 '+outdir+'/rank1.log',label='stack')
print(json.dumps({'run_code':p.returncode,'output':out.stdout.decode(errors='replace')[-15000:],'error':p.stderr.decode(errors='replace')[-1200:]}))

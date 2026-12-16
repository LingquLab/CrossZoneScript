# Copyright (c) 2026 TileXR Project.
# 捕获原始优化版独立测试程序崩溃栈，保留原二进制与产品库。
from remote_preflight import ns,root
import shlex,json
base='/cache/grouped-validation-d6ed91a6';evidence=root/'harness-debug'
wrapper='''#!/bin/bash
binary=/cache/grouped-validation-d6ed91a6/baseline/off-v2/alltoall_verify
if test "${OMPI_COMM_WORLD_RANK}" = 0; then
 exec gdb -batch -ex "set disable-randomization off" -ex run -ex "bt 12" -ex 'x/8i $pc' -ex 'info registers pc sp x0 x1 x2 x3 x4' --args "$binary" "$@"
else
 exec "$binary" "$@"
fi
'''
def call(i,cmd,timeout=90,label='original'):
 p=ns['cloud'](i,cmd,capture_output=True,timeout=timeout)
 (evidence/(label+'-node'+str(i)+'.out')).write_bytes(p.stdout);(evidence/(label+'-node'+str(i)+'.err')).write_bytes(p.stderr);return p
for i in range(4):
 p=call(i,'printf %s '+shlex.quote(wrapper)+' > '+base+'/gdb_original.sh; chmod 700 '+base+'/gdb_original.sh',label='wrapper')
 assert p.returncode==0
mpi=(root/'mpi-command.txt').read_text();outdir=base+'/results/harness-gdb-exact-env'
p=call(0,'timeout --kill-after=10 70 '+mpi+' -x HCCL_SOCKET_IFNAME=enp39s0f4v0 -x HCCL_OP_EXPANSION_MODE=AI_CPU -x HCCL_CONNECT_TIMEOUT=120 -x HCCL_WHITELIST_DISABLE=1 -x HCCL_EXEC_TIMEOUT=120 -x TILEXR_COMM_ID=10.255.4.84:29600 -x TILEXR_ENABLE_CREDIT_IPC=1 -x TILEXR_ENABLE_SDMA=1 -x TILEXR_UDMA_SHARED_QP_COUNT=39 -x TILEXR_A5_NO_CREDIT=0 '+base+'/rank_runner.sh '+outdir+' '+base+'/baseline/off-v2/install/lib '+base+'/gdb_original.sh hccl check 1048576 4 4 -1 20',timeout=90,label='original-run')
out=call(0,'tail -n 80 '+outdir+'/rank0.log; echo OTHER_RANK; tail -n 5 '+outdir+'/rank1.log',label='original-stack')
print(json.dumps({'run_code':p.returncode,'output':out.stdout.decode(errors='replace')[-14000:],'error':p.stderr.decode(errors='replace')[-1200:]}))

"""Wrap an MPI rank, retain its own official-test output, and report bounded correctness evidence."""
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

config=__CONFIG__
phase=sys.argv[1];assert phase in ('smoke','baseline')
rank=int(os.environ['PMI_RANK']);assert 0<=rank<16
root=Path(config['root'])/'qualification'
fd=os.environ.get('PMI_FD')
pass_fds=() if fd is None else (int(fd),)
for value in pass_fds:os.fstat(value)
if phase=='smoke':argv=[str(root/('mpi_hello-'+config['attempt']))]
else:argv=[str(root/'hccl_test/bin/all_reduce_test'),'-b','64K','-e','64K','-f','2','-d','fp32','-o','sum',
           '-p','8','-a','aiv_only','-n','5','-w','2','-c','2']
path=root/('%s-%s-rank%02d.log'%(phase,config['attempt'],rank))
command='''set -eu
source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
if [ -x "$toolchain-g++" ]; then
 stdlib=$("$toolchain-g++" -print-file-name=libstdc++.so.6)
 export LD_LIBRARY_PATH="$(dirname "$stdlib"):$LD_LIBRARY_PATH"
fi
export LD_LIBRARY_PATH='''+shlex.quote(str(root/'mpi/lib'))+''':"$LD_LIBRARY_PATH"
exec '''+shlex.join(argv)
with path.open('x') as log:
    p=subprocess.Popen(['bash','-c',command],stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,pass_fds=pass_fds)
    rc=p.wait()
text=path.read_text(errors='replace');lines=text.splitlines()
checks=[s[:280] for s in lines if any(w in s.lower() for w in ('check','correct','wrong','error','fail','success'))]
positive=[s[:280] for s in lines if re.search(r'(?:check|verif|correct).*(?:success|pass|correct)|(?:success|pass).*check',s,re.I)]
bad=[s[:280] for s in lines if re.search(r'(?i)(?:\berror\b|\bfailed\b|\bfailure\b|incorrect|mismatch)',s)
     and not re.search(r'(?i)(?:error(?:s|_count| count)?\s*[:=]?\s*0\b|0 errors)',s)]
record=dict(rank=rank,phase=phase,exit=rc,positive=positive[-6:],errors=bad[-6:],checks=checks[-8:],tail=lines[-6:])
if phase=='smoke':
    rows=[]
    for line in lines:
        try:value=json.loads(line)
        except ValueError:continue
        if isinstance(value,dict) and value.get('stage')=='mpi_hello':rows.append(value)
    record['hello']=rows
(root/('%s-%s-rank%02d.json'%(phase,config['attempt'],rank))).write_text(json.dumps(record,indent=2))
print(json.dumps(record),flush=True)
raise SystemExit(rc)

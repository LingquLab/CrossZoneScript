"""Compare two isolated BS64 cases using the original host binary and device ELF."""
import json
import shlex
from connection import connect, inputs
from dispatch_run import ROOT

NODE=r"""
import hashlib,json,sys,time
from pathlib import Path
root=Path.cwd()
out,idx,leader,port,chunk=sys.argv[1:]
idx=int(idx)
folder=root/out/('chunk'+chunk)
folder.mkdir()
def mark(name):
    with (folder/'milestones.log').open('a') as stream:
        print(f'{time.time():.6f} {name}',file=stream,flush=True)
mark('python-entered')
sys.path.insert(0,str(root/'src/tools/urma_coalesce_bench'))
import run as bench
from run_dispatch_nightly import build_matrix
matrix=[c for c in build_matrix('mem_split') if c.bs==64 and c.row_bytes==10240 and c.mesh_transport=='all_mem_chunk'+chunk]
assert len(matrix)==1
build=root/'build/urma_sgl'
exe=build/'urma_bench'
elf=build/'urma_coalesce_kernel.o'
expected={exe:'d33f2cab869d420126339aba41db618c51460e950fedf78e6e43e870ddafc7d8',
          elf:'f04ddbaaa9044eed7a803ca6d550f1ac8ddc0548b54347a87d859b99e104cad7'}
assert all(hashlib.sha256(p.read_bytes()).hexdigest()==h for p,h in expected.items())
_,settings=bench.parse_args(['--build',str(build),'--output',str(folder),'--nodes','8','--node-index',str(idx),
                            '--comm-ip',leader,'--port',port,'--timeout','120','--npu-proc-name',''],dispatch=True)
mark('inputs-verified')
# Record the rank worker PIDs and return codes for this job; preserve normal process/signal behavior.
base=bench.subprocess.Popen
class ObservedWorker(base):
    def __init__(self,argv,*args,**opts):
        super().__init__(argv,*args,**opts)
        with (folder/'workers.tsv').open('a') as stream:
            print(argv[1],self.pid,sep='\t',file=stream)
    def wait(self,*args,**opts):
        rc=super().wait(*args,**opts)
        with (folder/'exits.tsv').open('a') as stream:
            print(self.pid,rc,sep='\t',file=stream)
        return rc
bench.subprocess.Popen=ObservedWorker
mark('before-rank-launch')
rc=bench.run_dispatch_batches(settings,matrix,exe,elf,list(range(idx*8,idx*8+8)))
mark('branch-returned-'+str(rc))
sys.exit(rc)
"""
READ=r"""
import json,sys
from collections import Counter
from pathlib import Path
root=Path.cwd()/sys.argv[1]
chunk=sys.argv[2]
folder=root/('chunk'+chunk)
def lines(f):
    return f.read_text(errors='replace').splitlines() if f.is_file() else []
started=lines(folder/'workers.tsv')
exits=lines(folder/'exits.tsv')
milestones=[s.split(' ',1)[-1] for s in lines(folder/'milestones.log')]
logs=list(folder.glob('batches/*/rank*.log'))
counts=Counter()
errors=[]
for p in logs:
    content=lines(p)
    counts['nonempty']+=bool(content)
    for prefix in ('URMA_CASE_BEGIN ','URMA_SAMPLE ','URMA_CASE_PASS ','URMA_CASE_FAIL '):
        counts[prefix.strip()]+=sum(l.startswith(prefix) for l in content)
    errors.extend(l[:160] for l in content if l.startswith('FAIL '))
result=list(folder.glob('*/result.json'))
receipt=root/'launcher'/('chunk'+chunk)
print(json.dumps({'elapsed_s':round((receipt/'exit').stat().st_mtime-(receipt/'pid').stat().st_mtime,2),
    'milestones':milestones,'workers_started':len(started),'worker_exit_codes':sorted({int(s.split()[1]) for s in exits}),
    'rank_logs':len(logs),'markers':dict(counts),'errors':errors[:2], 'verified_results':len(result)}))
"""
JUMP=r"""
import json,sys,time,uuid
from concurrent.futures import ThreadPoolExecutor
from dispatch_cluster import ROOT,idle_node,node_command,read_nodes,remote,run_node_phase
scripts=json.loads(sys.stdin.readline())
nodes=read_nodes()
out='dispatch-ab-'+uuid.uuid4().hex[:10]
def stage(node):
    remote(node,node_command('mkdir -m 700 -- "$1" && cat > "$1/node.py"',out),input=scripts['node'].encode(),capture_output=True)
report={'directory':str(ROOT/out),'cases':{}}
with ThreadPoolExecutor(max_workers=8) as pool:
    list(pool.map(stage,nodes))
    for chunk in ('6144','6400'):
        consecutive=0
        deadline=time.monotonic()+90
        while consecutive<2 and time.monotonic()<deadline:
            states=list(pool.map(idle_node,nodes))
            consecutive=consecutive+1 if all(s=='idle' for s in states) else 0
            if consecutive<2: time.sleep(5)
        if consecutive<2:
            report['idle_wait']={'chunk':chunk,'states':states}
            break
        def run(item):
            index,node=item
            argv=['python3','-B','-u',out+'/node.py',out,str(index),nodes[0],'39450' if chunk=='6144' else '39454',chunk]
            rc=run_node_phase(node,out,'chunk'+chunk,argv)
            data=remote(node,node_command('exec python3 -B - "$@"',out,chunk),input=scripts['read'].encode(),capture_output=True)
            return {'node_exit':rc,**json.loads(data.stdout)}
        report['cases'][chunk]=list(pool.map(run,enumerate(nodes)))
        # If the known-good control is itself terminated, a target run in this window cannot isolate chunk size.
        if chunk=='6144' and any(n['node_exit'] in (137,143) for n in report['cases'][chunk]):
            report['stopped_after_control_signal']=True
            break
print(json.dumps(report))
"""
def main():
    args,_=inputs()
    with connect(args) as jump:
        jump.get_transport().set_keepalive(20)
        command=shlex.join(['bash','-c','cd "$1" && exec python3 -B -c "$2"','ab',ROOT,JUMP])
        stdin,stdout,stderr=jump.exec_command(command,timeout=650)
        stdin.write(json.dumps({'node':NODE,'read':READ})+'\n')
        stdin.channel.shutdown_write()
        data=stdout.read()
        if stdout.channel.recv_exit_status():
            tail=stderr.read().decode(errors='replace').splitlines()
            raise RuntimeError('Paired-case controller failed: '+(' '.join(tail[-1:])[:220]))
        report=json.loads(data)
        if not (report['cases'] or 'idle_wait' in report):
            raise RuntimeError('No diagnostic evidence')
        print(json.dumps(report))
if __name__=='__main__':
    main()

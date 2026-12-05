import os,json,subprocess
from pathlib import Path
worktree=Path('D:/workspace/TileXR/.worktrees/pr271-green-assessment-81bb1db4')
remote=r'''set -e
python3 - <<'PY'
import concurrent.futures,hashlib,json,socket,subprocess,re,time
from pathlib import Path
host=socket.gethostname()
other='141.62.19.63' if host=='B01-CPU1' else '141.62.19.18'
def call(args,timeout=12):
    try:
        r=subprocess.run(args,capture_output=True,text=True,timeout=timeout)
        return {'command':args,'exit_code':r.returncode,'stdout':r.stdout[:5500],'stderr':r.stderr[:800]}
    except subprocess.TimeoutExpired:return {'command':args,'timeout':True}
print(json.dumps({'host':host,'utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),'host_interfaces':call(['ip','-brief','address']),'route_to_peer':call(['ip','route','get',other]),'node_ssh':call(['ssh','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=5','root@'+other,'hostname']),'hccn_link_dev0':call(['/usr/bin/hccn_tool','-g','-link','-i','0','-u','1','-p','0']),'board_dev0':call(['npu-smi','info','-t','board','-i','0'])}))
def probe(i):return call(['npu-smi','info','-t','proc-mem','-i',str(i)])
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    print(json.dumps({'occupancy':list(pool.map(probe,range(8)))}))
root=Path('/home/z00946773/DC_test/dispatch_combine/run/scripts')
candidates=[]
for p in sorted(root.glob('*hccl_test*.log')):
    if re.search(r'(^|_)16p(_|\.)',p.name) and ('all_reduce' in p.name or 'alltoall' in p.name):
        lines=p.read_text(errors='replace').splitlines()
        selected=[x for x in lines if re.search('CANN|driver|firmware|version|success|fail|aiv_only|rank|hostfile|mpirun',x,re.I)]
        candidates.append({'path':str(p),'excerpt':'\n'.join(selected)[:1800],'tail':'\n'.join(lines[-4:])[:700]})
        if len(candidates)==5:break
bench=Path('/usr/local/Ascend/cann-9.2.0/tools/hccl_test/bin/all_reduce_test')
print(json.dumps({'sixteen_rank_qualification_candidates':candidates,'benchmark_sha256':hashlib.sha256(bench.read_bytes()).hexdigest(),'scope':'read-only; no tests or remote writes'}))
PY
'''
cmd=[os.environ.get('COMSPEC','cmd.exe'),'/d','/c',str(worktree/'tools/tssh/tssh.cmd'),'-C','green-daf-assessment','--connect-timeout','8','--timeout','90','-I','--','bash','-s']
r=subprocess.run(cmd,input=remote.encode(),capture_output=True,timeout=110)
print(json.dumps({'exit_code':r.returncode,'output':r.stdout.decode('utf-8',errors='replace')[:48000],'stderr':r.stderr.decode('utf-8',errors='replace')[:1000]}))
raise SystemExit(0 if r.returncode==0 else 3)

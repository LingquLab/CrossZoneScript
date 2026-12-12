"""Read the eight final SSH statuses and check whether the interrupted node jobs still exist."""
from concurrent.futures import ThreadPoolExecutor
import json
from connection import connect, execute, inputs
from dispatch_run import ROOT

NODE = r"""
import json,sys
from pathlib import Path
root=Path(sys.argv[1])
workers=0
launchers=0
for p in Path('/proc').glob('[0-9]*'):
    try:
        exe=(p/'exe').resolve(strict=True)
        workers+=exe==root/'build/urma_sgl/urma_bench'
        if (p/'cwd').resolve(strict=True)==root and 'run_dispatch_nightly.py' in (p/'cmdline').read_bytes().decode(errors='replace'):
            launchers+=1
    except OSError:
        continue
phase=root/'results/ratio_bs32_128'
print('T7 '+json.dumps({'workers':workers,'nightly_processes':launchers,'rank_logs':len(list(phase.glob('batches/*/rank*.log'))),
        'checkpoint':len(list(phase.glob('resume_state_node*.json'))),'results':len(list(phase.glob('*/result.json')))}))
"""
def main():
    args,nodes=inputs()
    with connect(args) as jump, jump.open_sftp() as sftp:
        events={}
        for i,node in enumerate(nodes):
            with sftp.open(ROOT+"/ratio_bs32_128-node%d.log"%i,"rb") as f:
                f.seek(max(0,f.stat().st_size-3500))
                lines=f.read().decode(errors="replace").splitlines()
            signals=[x.strip()[:230] for x in lines if any(t in x.lower() for t in (
                "connection", "closed", "reset", "pipe", "timed out", "unreachable","killed","disconnect","ssh:","timeout","error:"))]
            events[node]=signals[-2:]
        def node_state(node):
            try:
                return json.loads(execute(jump,node,["python3","-",ROOT],data=NODE.encode(),timeout=25)[-1])
            except Exception as e:
                return {"node_check_error":type(e).__name__,"message":str(e)[:100]}
        with ThreadPoolExecutor(max_workers=3) as pool:
            states=dict(zip(nodes,pool.map(node_state,nodes)))
        print(json.dumps({"ssh_log_evidence":events,"node_state":states}))
if __name__=="__main__":
    main()

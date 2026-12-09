"""Sample NPU process IDs privately; export counts, not other process identities."""
import concurrent.futures,re,subprocess,time
from pathlib import Path

_known_owner_ids={}

def observe_processes(owner):
    def descendants():
        rows={};identities={}
        for p in Path('/proc').iterdir():
            if not p.name.isdigit():continue
            try:lines=(p/'status').read_text().splitlines()
            except (OSError,ProcessLookupError):continue
            parent=next((s.split()[1] for s in lines if s.startswith('PPid:')),None)
            aliases=next((s.split()[1:] for s in lines if s.startswith('NSpid:')),[])
            rows[int(p.name)]=int(parent) if parent else -1
            identities[int(p.name)]={int(p.name),*(int(x) for x in aliases)}
        own={owner};changed=True
        while changed:
            new={pid for pid,parent in rows.items() if parent in own};changed=not new<=own;own.update(new)
        aliases=set().union(*(identities.get(pid,{pid}) for pid in own))
        # Device contexts may be registered by a worker thread rather than its
        # process leader. Include task IDs and namespace aliases for our tree.
        for pid in own:
            try:tasks=list((Path('/proc')/str(pid)/'task').iterdir())
            except OSError:continue
            for task in tasks:
                aliases.add(int(task.name))
                try:lines=(task/'status').read_text().splitlines()
                except OSError:continue
                for line in lines:
                    if line.startswith(('NSpid:','NStgid:')):aliases.update(map(int,line.split()[1:]))
        return aliases
    before=descendants()
    def probe(device):
        try:q=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=5)
        except (OSError,subprocess.TimeoutExpired):return device,set(),False
        pids={int(x) for x in re.findall(r'Process id\s*:\s*(\d+)',q.stdout,re.I)}
        recognized=q.returncode==0 and (bool(pids) or re.search(r'NPU ID\s*:\s*'+str(device)+r'\b',q.stdout))
        return device,pids,bool(recognized)
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:rows=list(pool.map(probe,range(16)))
    own=_known_owner_ids.setdefault(owner,set())
    own.update(before|descendants())
    # Preserve classification evidence locally while processes still exist.
    unknown={pid for d,pids,ok in rows for pid in pids-own}
    identity_evidence={}
    for pid in unknown:
        try:
            lines=(Path('/proc')/str(pid)/'status').read_text().splitlines()
            identity_evidence[str(pid)]={line.split(':',1)[0]:line.split(':',1)[1].strip()
                for line in lines if line.startswith(('Pid:','PPid:','Tgid:','NSpid:','NStgid:'))}
        except OSError:identity_evidence[str(pid)]={'state':'not_visible_at_sample'}
    return dict(known_owner_ids=sorted(own),unclassified_identity_evidence=identity_evidence,monotonic=time.monotonic(),owner_pid=owner,device_processes={str(d):sorted(pids) for d,pids,ok in rows},unclassified_devices=[d for d,pids,ok in rows if pids-own],unrecognized_devices=[d for d,pids,ok in rows if not ok])

def record_observation(root,state,owner):
    import json
    sample=observe_processes(owner)
    with (root/'private-process-observations.jsonl').open('a') as f:f.write(json.dumps(sample)+'\n')
    summary=state.setdefault('process_observation',dict(samples=0,unclassified_devices=[],unrecognized_devices=[]))
    summary['samples']+=1
    for key in ['unclassified_devices','unrecognized_devices']:summary[key]=sorted(set(summary[key])|set(sample[key]))

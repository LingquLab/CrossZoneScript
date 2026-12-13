"""Normalize container supervisor PID to host PID before tracing NPU owners."""
from pathlib import Path


def identity(pid, proc_root=Path('/proc')):
    p=proc_root/str(pid)
    stat=(p/'stat').read_text();tail=stat[stat.rfind(')')+2:].split()
    status=(p/'status').read_text().splitlines()
    nspid=next((list(map(int,s.split()[1:])) for s in status if s.startswith('NSpid:')),None)
    if not nspid or nspid[0]!=pid:raise ValueError('Missing host NSpid identity')
    return dict(pid=pid,ppid=int(tail[1]),pgid=int(tail[2]),start_ticks=int(tail[19]),
                namespace_pids=nspid,pid_namespace=(p/'ns/pid').readlink().as_posix(),
                argv=(p/'cmdline').read_bytes().decode(errors='replace').strip('\0').split('\0'))


def inspect_ownership(status,record,namespace,root,run_id,proc_root=Path('/proc'),cached=None):
    pids=sorted({pid for d in status['devices'] for pid in d['pids']})
    result=dict(own_pids=[],unknown_pids=[],supervisor_host_identity=None,proofs=[])
    if not pids:return result
    try:
        assert record['run_id']==run_id
        worker=str(root/'worker.py')
        assert worker in record['argv'] and run_id in record['argv'] and 'torch.distributed.run' in record['argv']
        candidates=[]
        ids=[str(cached['pid'])] if cached else [p.name for p in proc_root.iterdir() if p.name.isdecimal()]
        for key in ids:
            try:
                p=proc_root/key
                if p.joinpath('ns/pid').readlink().as_posix()!=namespace:continue
                item=identity(int(key),proc_root)
                if item['namespace_pids'][-1]!=record['pid']:continue
                if worker not in item['argv'] or run_id not in item['argv'] or 'torch.distributed.run' not in item['argv']:continue
                if cached and (item['pid'],item['start_ticks'])!=(cached['pid'],cached['start_ticks']):continue
                candidates.append(item)
            except (OSError,ValueError):continue
        assert len(candidates)==1,'Supervisor host mapping is absent or ambiguous'
        supervisor=candidates[0]
        result['supervisor_host_identity']={k:v for k,v in supervisor.items() if k!='argv'}
        for pid in pids:
            chain=[];current=pid;seen=set();confirmed=False
            try:
                for _ in range(24):
                    if not current or current in seen:break
                    seen.add(current);item=identity(current,proc_root)
                    chain.append({k:v for k,v in item.items() if k!='argv'})
                    if item['pid_namespace']!=namespace:break
                    if current==supervisor['pid']:
                        confirmed=item['start_ticks']==supervisor['start_ticks'];break
                    current=item['ppid']
            except (OSError,ValueError):pass
            result['own_pids' if confirmed else 'unknown_pids'].append(pid)
            result['proofs'].append(dict(pid=pid,classification='own' if confirmed else 'unknown',parent_chain=chain))
    except (AssertionError,KeyError,TypeError,OSError,ValueError) as exc:
        result['unknown_pids']=pids;result['mapping_error']=str(exc)[:180]
    return result

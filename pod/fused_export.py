"""Green-local Perfetto archive for a single completed fused-inline run."""
import statistics, argparse,base64,csv,hashlib,io,json,re,tarfile
from pathlib import Path
from prepare import jump
from check_pod import run_jump
from concurrent.futures import ThreadPoolExecutor

def save(path, data):
    if path.exists():
        assert path.read_bytes()==data
    else:
        path.write_bytes(data)

def collect(i):
    base=a['root']+'/'+a['run']+'/traces/case001_bs1024_shared1'
    names=[f'rank{r:04d}_timer.{ext}' for r in range(8*i,8*i+8) for ext in ('json','csv')]
    cmd=f"ssh -T -o BatchMode=yes -o ConnectTimeout=7 root@7.248.102.{57+i} 'docker exec deepep_test tar czf - -C {base} "+' '.join(names)+"' | base64 -w0"
    data=base64.b64decode(run_jump(a,cmd,timeout=160).strip(),validate=True)
    with tarfile.open(fileobj=io.BytesIO(data),mode='r:gz') as f:
        assert f.getnames()==names
        for name in names:
            save(dest/name,f.extractfile(name).read())
    return len(data)

def analyze(r):
    src=dest/f'rank{r:04d}_timer.json'
    native=json.loads(src.read_bytes())
    m=native['metadata']
    align=m['clock_alignment']
    offset=align['offset_cycles']-m['origin_cycle']
    assert m['timer_protocol']==11 and m['cycles_per_us']==1000
    tracks={'AIV_DISPATCH_WAIT':0,'AIV_DISPATCH_SYNC':1,'AIC_GMM1_WAIT':2,'AIV1_SCHED_POLL':3}
    if r==0:
        for core in range(32):
            for f,j in tracks.items():
                tid=1000+core*4+j
                native['traceEvents'].append(dict(ph='M',name='thread_name',pid=r,tid=tid,args=dict(name=f'group_{core:02d}_{f}')))
                native['traceEvents'].append(dict(ph='M',name='thread_sort_index',pid=r,tid=tid,args=dict(sort_index=core*10+6+j)))
        for e in native['traceEvents']:
            if e['name']=='thread_sort_index' and e['tid']<1000:
                t=e['tid']
                e['args']['sort_index']=t//6*10+t%6
    times={}
    sync={}
    issue={}
    rows={}
    with src.with_suffix('.csv').open(encoding='utf8') as infile:
        for x in csv.DictReader(infile):
            assert int(x['rank'])==r
            f=x['family']
            t0=int(x['start_cycle'])+offset
            t1=int(x['end_cycle'])+offset
            core=int(x['core'])
            if f in tracks and r==0:
                args=dict(index=int(x['local_index']))
                if x['routed_tile']:args['routed_tile']=int(x['routed_tile'])
                native['traceEvents'].append(dict(ph='X',pid=r,tid=1000+4*core+tracks[f],name=f,
                       cat=x['category'],ts=t0/1000,dur=(t1-t0)/1000,args=args))
            if f=='AIV_DISPATCH_SYNC':
                sync.setdefault(int(x['routed_tile']),[]).append(t1)
            if f=='AIC_GMM1_ISSUE' and x['routed_tile']:
                issue.setdefault(int(x['routed_tile']),[]).append(t0)
            if f in ('KERNEL_TIMING','AIV_DISPATCH_MTE_TOKEN_SEND','AIV_DISPATCH_MTE_BARRIER','AIV_DISPATCH_WRITE_ISSUE','AIV_COMBINE_BLOCK','AIC_GMM1_ISSUE'):
                times.setdefault(f,[]).append((t0,t1))
                if x['rows']:rows[f]=rows.get(f,0)+int(x['rows'])
    assert len(sync)==24 and all(len(v)==32 for v in sync.values())
    if r==0:
        m['extra_tracks']=list(tracks)
        save(dest/'rank0_dispatch_detail.json',json.dumps(native,separators=(',',':')).encode())
    def span(f):
        return [min(x[0] for x in times[f]),max(x[1] for x in times[f])]
    return dict(rank=r,origin=m['origin_cycle'],bound_ns=align['error_bound_cycles'],kernel=span('KERNEL_TIMING'),
                mte=span('AIV_DISPATCH_MTE_TOKEN_SEND'),urma=span('AIV_DISPATCH_WRITE_ISSUE'),
                combine=span('AIV_COMBINE_BLOCK'),gmm1=span('AIC_GMM1_ISSUE'),rows=rows,
                sync=[max(sync[k]) for k in sorted(sync)],issues={k:min(v) for k,v in issue.items()})

def overview(data):
    events=[]
    for d in data:
        r=d['rank']
        events.append(dict(ph='M',pid=r,tid=0,name='process_name',args=dict(name=f'Rank {r:02d}')))
        for tid,key in enumerate(['kernel','mte','urma','sync','gmm1','combine']):
            events.append(dict(ph='M',pid=r,tid=tid,name='thread_name',args=dict(name=key)))
            if key=='sync':
                for b,t in enumerate(d[key]):
                    events.append(dict(ph='i',s='t',pid=r,tid=tid,ts=t/1000,name=f'Last DispatchSync end B{b:02d}'))
            else:
                left,right=d[key]
                events.append(dict(ph='X',pid=r,tid=tid,ts=left/1000,dur=(right-left)/1000,name=key+' span'))
    save(dest/'ep64_overview.json',json.dumps(dict(traceEvents=events),separators=(',',':')).encode())

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--args-file')
    a=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf8'))
    assert re.fullmatch('dispatch-3a04090e-f[0-9]{2}',a['run'])
    assert a['root']=='/dev/shm/dispatch-3a04090e-825eb9fe3-fused01'
    record=jump(a,"from pathlib import Path\nprint(Path('/tmp/dispatch-3a04090e/"+a['run']+"/status.json').read_text())",30)
    assert record['state']=='PASS' and record['revision']==a['sha'] and record['owned_remaining']==[0]*8
    dest=Path('D:/project/moegaMoePod/打点记录')/('EP64-BS1024-inline-825eb9f-'+a['run'][-3:])
    dest.mkdir(parents=True,exist_ok=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        sizes=list(pool.map(collect,range(8)))
    data=list(map(analyze,range(64)))
    assert len({d['origin'] for d in data})==1
    overview(data)
    save(dest/'metrics_ns.json',json.dumps(data,indent=1).encode())
    for name in ('ep64_overview.json','rank0_dispatch_detail.json'):
        assert json.loads((dest/name).read_bytes())['traceEvents']
    hashes={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in dest.iterdir() if f.suffix in ['.csv','.json']}
    save(dest/'sha256.txt',''.join(v+'  '+k+'\n' for k,v in sorted(hashes.items())).encode())
    print(json.dumps(dict(run=a['run'],directory=str(dest),files=len(hashes),max_bound_ns=max(d['bound_ns'] for d in data),
                   rank0=data[0],overview_sha=hashes['ep64_overview.json'],
                   median_kernel_us=statistics.median(d['kernel'][1]-d['kernel'][0] for d in data)/1000,
                   median_relative_us={k:statistics.median(d[k][i]-d['kernel'][0] for d in data)/1000
                     for k,i in [('mte',0),('urma',0),('gmm1',0),('sync',-1),('combine',0)]},
                   median_last_submit_us=statistics.median(d['urma'][1]-d['kernel'][0] for d in data)/1000,
                   row_counts=sorted({tuple(d['rows'].values()) for d in data}))))

from pkmap import prepare,p
import statistics,re,concurrent.futures
def main():
    d=p.Path.cwd()/'runs/pktf2-owned/2/execution'
    for _ in range(300):
        state=p.json.loads((d/'execution.json').read_text(encoding='utf-8-sig'))
        if state.get('status')=='EXITED':break
        p.time.sleep(4)
    else:raise SystemExit('owned pending')
    raw=(d/'stdout.log').read_text(errors='replace')
    assert state['exit_code']==0 and raw.count('validated 32 ')==8 and 'extra_rebuilt_5' in raw
    key,digest=re.search(r'deployed (host-[a-f0-9]{8}Owned) ([a-f0-9]{64})',raw).groups()
    ref=(p.root/'reference.txt').read_text().strip()
    with p.tempfile.TemporaryDirectory() as tmp:
        dst=p.Path(tmp)
        prepare(dst)
        p.sys.path.insert(0,tmp)
        f=dst/'whfast.py'
        f.write_text(f.read_text().replace('1073741.824/t','rank_bytes/(1000*t)'))
        import whcombined as c
        w=c.w
        print('sizes',w.cache.name,key,flush=True)
        def verify(i):
            assert digest.encode() in w.call(i,'sha256sum '+w.root+'/'+key+'/lib/libtile-comm.so')
        with concurrent.futures.ThreadPoolExecutor(4) as pool:list(pool.map(verify,range(4)))
        base=c.whfast.transform
        runs=[]
        for idx,(size,peer) in enumerate([('512b_peer',512),('512k_rank',16384),('4m_rank',131072),('16m_rank',524288)]):
            def select(s,*args):
                assert 'alltoall_full_32p_1gib_rank_npu.json' in s and '33554432' in s
                return base(s.replace('1gib_rank_npu.json',size+'_npu.json').replace('33554432',str(peer)),*args)
            c.whfast.transform=select
            c.whfast.rank_bytes=peer*32
            data={}
            for folder in ([ref,key] if idx%2==0 else [key,ref]):
                t=p.time.monotonic()
                scores=c.whfast.run(w,folder,w.base,5)
                data[folder]=statistics.median(scores[1:])
                runs.append([size,folder,scores,p.time.monotonic()-t])
                (w.cache/'sizes.json').write_text(p.json.dumps(runs))
            print(size,'rank bytes',peer*32,'last4 GBps',data,'gain pct',round((data[key]/data[ref]-1)*100,2),flush=True)
if __name__=='__main__':main()

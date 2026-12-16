from pkmap import prepare,p
import textwrap,statistics
def main():
    with p.tempfile.TemporaryDirectory() as tmp:
        dst=p.Path(tmp)
        prepare(dst)
        p.sys.path.insert(0,tmp)
        f=dst/'whfast.py'
        s=f.read_text()
        s=s[:s.index("    times=rows[-1]")]+"""    records=[x for x in rows if x.get('stage')=='passed']
    assert len(records)==len(group) and [x['kib'] for x in records]==group
    return records
"""
        f.write_text(s)
        import whcombined as c
        original=c.whfast.transform
        def multi(*args):
            s=original(*args)
            a=s.index('args=[',s.index('def prepare(host):'))
            b=s.index("'''",a)
            part=s[a:b].replace("stage='passed',validated_ranks=32","stage='passed',kib=kib,wall=round(time.monotonic()-started,2),validated_ranks=32")
            start="""base_case=json.loads(case.read_text())
assert base_case['world_size']==32 and base_case['dtype']=='int32'
for kib in GROUP:
    started=time.monotonic()
    case=folder/('case'+str(kib)+'.json')
    spec=dict(base_case,id='alltoall_full_32p_'+str(kib)+'k_rank',elements_per_peer=kib*8)
    case.write_text(json.dumps(spec))
    output=folder/('controller'+str(kib))
"""
            return s[:a]+start.replace('GROUP',repr(c.whfast.group))+textwrap.indent(part,'    ')+s[b:]
        c.whfast.transform=multi
        w=c.w
        print('small repeat',w.cache.name,flush=True)
        folders=['host-92cc8a77Final','host-527f9972Owned']
        c.whfast.group=[16,4096]
        c.whfast.run(w,folders[0],w.base,5,True)
        receipt=p.Path.cwd()/'runs/pktf2-medium/1/execution/execution.json'
        for _ in range(240):
            if receipt.exists() and p.json.loads(receipt.read_text(encoding='utf-8-sig')).get('status')=='EXITED':break
            p.time.sleep(5)
        else:raise SystemExit('sizes pending')
        for idx in [1,0,0,1]:
            folder=folders[idx]
            c.whfast.group=[16,4096] if not hasattr(c,'second') else [512,16384]
            if c.whfast.group==[16,4096] and idx==0:c.second=True
            records=c.whfast.run(w,folder,w.base,5)
            for r in records:
                assert len(r['us'])==5 and min(r['us'])>0 and r['validated_ranks']==32
                print(folder,r['kib'],r['us'],'median_us',statistics.median(r['us'][1:]),'last4 GBps',statistics.median(r['kib']*1024/(t*1000) for t in r['us'][1:]),'wall_s',r['wall'],flush=True)
if __name__=='__main__':main()

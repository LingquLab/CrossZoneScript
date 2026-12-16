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
    assert len(records)==4 and [x['mib'] for x in records]==[64,128,256,512]
    return records
"""
        f.write_text(s)
        import whcombined as c
        original=c.whfast.transform
        def multi(*args):
            s=original(*args)
            a=s.index('args=[',s.index('def prepare(host):'))
            b=s.index("'''",a)
            part=s[a:b].replace("stage='passed',validated_ranks=32","stage='passed',mib=mib,wall=round(time.monotonic()-started,2),validated_ranks=32")
            start="""base_case=json.loads(case.read_text())
assert base_case['world_size']==32 and base_case['dtype']=='int32'
for mib in [64,128,256,512]:
    started=time.monotonic()
    case=folder/('case'+str(mib)+'.json')
    spec=dict(base_case,id='alltoall_full_32p_'+str(mib)+'m_rank',elements_per_peer=mib*8192)
    case.write_text(json.dumps(spec))
    output=folder/('controller'+str(mib))
"""
            return s[:a]+start+textwrap.indent(part,'    ')+s[b:]
        c.whfast.transform=multi
        w=c.w
        print('medium',w.cache.name,flush=True)
        folders=['host-92cc8a77Final','host-527f9972Owned']
        c.whfast.run(w,folders[0],w.base,5,True)
        receipt=p.Path.cwd()/'runs/pktf2-sizes/1/execution/execution.json'
        for _ in range(240):
            if receipt.exists() and p.json.loads(receipt.read_text(encoding='utf-8-sig')).get('status')=='EXITED':break
            p.time.sleep(5)
        else:raise SystemExit('sizes pending')
        for folder in folders:
            records=c.whfast.run(w,folder,w.base,5)
            for r in records:
                assert len(r['us'])==5 and min(r['us'])>0 and r['validated_ranks']==32
                print(folder,r['mib'],r['us'],'last4 GBps',statistics.median(r['mib']*1048576/(t*1000) for t in r['us'][1:]),'wall_s',r['wall'],flush=True)
if __name__=='__main__':main()

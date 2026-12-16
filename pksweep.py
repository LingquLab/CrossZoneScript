from pktest import prepare,root,sys,tempfile,Path,time,json
import statistics,subprocess
schedule=[4,1,2,8]+[1,2,8,4,2,4,1,8,4,8,2,1,8,1,4,2]+[4,8,2,1,1,2,8,4]
def switch(h,unused):
    import whfan
    s=whfan.fan(h,8)
    s=s.replace('constexpr int lanes = 8;', 'const int lanes = pkLanes;').replace('Sender senders[lanes-1]','Sender senders[7]').replace('for (auto &s : senders) {','for (int j=0; j<lanes-1; ++j) { auto &s=senders[j];')
    assert 'const int lanes = pkLanes;' in s
    return 'static thread_local int pkLanes=1;\n'+s
def main():
    with tempfile.TemporaryDirectory() as tmp:
        dst=Path(tmp)
        prepare(dst)
        sys.path.insert(0,tmp)
        ref=(root/'reference.txt').read_text().strip()
        assert ref=='host-92cc8a77Final'
        for p in dst.glob('wh*.py'):
            p.write_text(p.read_text(encoding='utf8').replace('host-2f9260aaFinal',ref),encoding='utf8')
        import whcombined as c
        path=dst/'whorder.py'
        s=path.read_text(encoding='utf8')
        src="""    static thread_local unsigned launches = 0;
    const unsigned index = launches++;
    static constexpr int schedule[] = {SCHEDULE};
    if (rankSize_ == 32 && rank_ == 0) {
        unsigned b = index < 31 ? 0 : (index-31)/100;
        pkLanes = b < sizeof(schedule)/sizeof(schedule[0]) ? schedule[b] : 1;
        if (index >= 31 && (index-31)%100 == 0) {
            struct Record {
                unsigned indexes[28]{};
                int lanes[28]{};
                long long magic[28]{};
                unsigned count=0;
                ~Record() {
                    FILE *sink=fopen("AUDIT","a");
                    if (sink) {
                        for (unsigned i=0;i<count;++i) fprintf(sink,"%u %d %lld\\n",indexes[i],lanes[i],magic[i]);
                        fclose(sink);
                    }
                }
            };
            static thread_local Record log;
            if (b<28) {
                log.indexes[b]=index;
                log.lanes[b]=pkLanes;
                log.magic[b]=magic_.load();
                log.count=b+1;
            }
        }
    }
""".replace('SCHEDULE',','.join(map(str,schedule)))
        s=s.replace('    for label,expr in orders.items():',"""    audit=env['root']+'/'+tag+'-audit'
    extra="""+repr(src)+""".replace('AUDIT',audit)
    anchor='    return magic_.fetch_add(1);'
    assert src.count(anchor)==1
    src='#include <cstdio>'+chr(10)+src.replace(anchor,extra+anchor)
    for label,expr in orders.items():""")
        path.write_text(s,encoding='utf8')
        code=(dst/'whcombined.py').read_text(encoding='utf8')
        code=code[:code.index("    tag=ns['main']()")]+"""    ns.update(orders={'Sweep':8},ordered=switch)
    return ns['main']()
"""
        env={'__file__':str(dst/'whcombined.py'),'switch':switch}
        code=code[code.index('def main():'):]
        env.update(vars(c))
        exec(compile(code,'driver','exec'),env)
        receipt=Path.cwd()/'runs/pktf2-pairs/1/execution/execution.json'
        for _ in range(200):
            if receipt.exists() and json.loads(receipt.read_text(encoding='utf-8-sig')).get('status')=='EXITED':break
            time.sleep(5)
        else:raise SystemExit('pairs pending')
        t=time.monotonic()
        tag=env['main']()
        print('build_s',round(time.monotonic()-t,2),tag,flush=True)
        start=time.monotonic()
        scores=c.whfast.run(c.w,tag+'Sweep',c.w.base,len(schedule))
        elapsed=time.monotonic()-start
        audit=c.w.fetch(0,'cat '+c.w.root+'/'+tag+'-audit').decode().splitlines()
        rows=[list(map(int,x.split())) for x in audit]
        print('audit count',len(rows),'first,last',rows[:1],rows[-1:],flush=True)
        assert rows==[[31+100*i,k,32+100*i] for i,k in enumerate(schedule)]
        print('wall_s',round(elapsed,2),'batches',len(scores),'schedule',schedule)
        for k in sorted(set(schedule)):
            values=[v for i,(a,v) in enumerate(zip(schedule,scores)) if i>=4 and a==k]
            print('lanes',k,'n',len(values),'median',statistics.median(values),'range',min(values),max(values))
if __name__=='__main__':main()

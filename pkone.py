from pktest import prepare,sys,tempfile,Path,root,time,json
import concurrent.futures as cf,statistics
def instrument(src,path):
    a=src.index('int LaunchA5FullAllToAll(')
    before=src[:a]
    body=src[a:]
    marks="""    struct Trace {
        long long values[731][10] {};
        unsigned count=0, id=0;
        ~Trace() {
            char file[256];
            std::snprintf(file,sizeof(file),"TRACE/%u.csv",id);
            if (auto *f=std::fopen(file,"w")) {
                for(unsigned j=0;j<count && j<731;++j) {
                    for(auto v:values[j]) std::fprintf(f,"%lld ",v);
                    std::fputc(10,f);
                }
                std::fclose(f);
            }
        }
    };
    static thread_local Trace trace;
    trace.id=rank;
    auto *row=trace.values[trace.count % 731];
    auto stamp=[row](int i){row[i]=std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();};
    stamp(0);
""".replace('TRACE',path)
    a=body.index('    InternalResourceGuard resourceGuard')
    body=body[:a]+marks+body[a:]
    start=body.index('    auto *workspace =',a)
    for i,anchor in [(1,'    int localStatus = aclrtSynchronizeStream'),(2,'    if (!reuse32)'),(3,'    ret = TileXRCommAgreeInternalStatus(comm, localStatus);'),(4,'    FullKernelArgs args'),(5,'    localStatus = LaunchA5FullAllToAllKernel'),(6,'    if (localStatus == TILEXR_SUCCESS) {'),(7,'    ret = TileXRCommAgreeInternalStatus(comm, localStatus);'),(8,'    runtime->fullFailed =')]:
        pos=body.index(anchor,start if i>=3 else a)
        snippet='    stamp(%d);\n'%i
        if i==8:snippet+='    ++trace.count;\n'
        body=body[:pos]+snippet+body[pos:]
        if i>=3:start=pos+len(snippet)+len(anchor)
        elif i==2:start=body.index('    auto *workspace =',pos)
    body=body.replace('if (aclrtSynchronizeStream(stream) != ACL_SUCCESS ||','int done = aclrtSynchronizeStream(stream);\n        stamp(9);\n        if (done != ACL_SUCCESS ||',1)
    return '#include <chrono>\n#include <cstdio>\n'+before+body
def main():
    with tempfile.TemporaryDirectory() as tmp:
        dst=Path(tmp);prepare(dst);sys.path.insert(0,tmp)
        import whcombined as c
        w=c.w
        owned='host-527f9972Owned'
        source=(dst/'k2h02.py').read_text()
        script=source[source.index('def deploy('):source.index('def run(')].replace('/tilexr/install-off ', '/'+owned+' ')
        env=vars(w).copy()
        exec(script,env)
        if b'volume_ok' in w.call(0,'if test -w /home/ma-user/work; then echo volume_ok; fi'):
            env['build']='/home/ma-user/work/tilexr-opt/pktf2/host-cache-55c9329a'
        for name in ['reverse','resume']:
            receipt=Path.cwd()/('runs/pktf2-'+name+'/1/execution/execution.json')
            for _ in range(90):
                state=json.loads(receipt.read_text(encoding='utf-8-sig')).get('status') if receipt.exists() else None
                if state not in ('RUNNING','QUEUED','STARTING'):break
                time.sleep(5)
            else:raise SystemExit('prior active')
            print(name,state,flush=True)
        def healthy(i):
            data=w.call(i,'npu-smi info; sha256sum '+w.root+'/'+owned+'/lib/libtile-comm.so').lower()
            assert b'ed3e6e33a4a563c6f98fa5fbfdfa427add3982f4f0952e65033287c284c426c6' in data
            return data.count(b'no running processes')==data.count(b' ok ')==8
        with cf.ThreadPoolExecutor(4) as pool:
            for _ in range(12):
                if all(list(pool.map(healthy,range(4)))):break
                time.sleep(15)
            else:raise SystemExit('busy')
        src=w.fetch(0,'cat '+env['build']+'/source/src/collectives/host/collective_launcher.cpp').decode()
        src=w.scoped(src)
        assert w.sha(src.encode())=='8339349e1dbd25b49d8785c7a749247ad4baf4c650d9eecd112eef5846686f3d'
        key=w.tag+'One'
        print('one GiB',key,flush=True)
        env['deploy']('One',instrument(src,w.root+'/'+key))
        c.measure(key)
        def read(i):
            data=w.fetch(i,'cd '+w.root+'/'+key+' && cat *.csv')
            (w.cache/('timing%d.txt'%i)).write_bytes(data)
            rows=[list(map(int,l.split())) for l in data.splitlines()]
            assert len(rows)==8*731
            return [rows[k:k+731] for k in range(0,len(rows),731)]
        with cf.ThreadPoolExecutor(4) as pool:ranks=sum(pool.map(read,range(4)),[])
        for lo,hi in [(31,131),(331,731)]:
            print('interval',lo,hi,'us mean, median, mean-round-max, p95-round-max')
            for name,a,b in [('runtime',0,1),('presync',1,2),('prepare',2,3),('preagree',3,4),('launch',4,6),('sync',6,9),('readcheck',9,7),('postagree',7,8),('total',0,8)]:
                v=[[(r[j][b]-r[j][a])/1000 for r in ranks] for j in range(lo,hi)]
                flat=sum(v,[]);assert min(flat)>=0
                mx=sorted(map(max,v))
                print(name,*[round(x,2) for x in (statistics.mean(flat),statistics.median(flat),statistics.mean(mx),mx[int(len(mx)*.95)-1])])
if __name__=='__main__':main()

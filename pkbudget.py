import pkpoll as old
from pkpoll import pkdeps,pkowned,inspect,statistics,schedule
import concurrent.futures as cf
def variant(out,key,w):
    comm,h,cpp=old.variant(out,key,w)
    src=cpp.decode().replace('(pkMode==2 || pkMode==8) && ','').replace('(pkMode==4 || pkMode==8)','pkMode!=1').replace('microseconds(240)','microseconds(pkMode==2?120:pkMode==4?240:400)')
    i=src.index('{',src.index('::GatherStatus('))+1
    src='#include <cstdio>\n#include <ctime>\n'+src[:i]+r'''
    struct Stats {
        long long cpu[9]{}, count[9]{};
        int rank=0;
        ~Stats() {
            char path[256];
            snprintf(path,sizeof(path),"DIR/cpu-%d.dat",rank);
            if (auto *f=fopen(path,"w")) {
                for(int m:{1,2,4,8}) fprintf(f,"%d %d %lld %lld\n",rank,m,count[m],cpu[m]);
                fclose(f);
            }
        }
    };
    static thread_local Stats stats;
    stats.rank=rank_;
    struct Timer {
        Stats &s;
        int m;
        static long long now(){
            timespec t{};
            clock_gettime(CLOCK_THREAD_CPUTIME_ID,&t);
            return 1000000000LL*t.tv_sec+t.tv_nsec;
        }
        long long begin=now();
        ~Timer(){s.cpu[m]+=now()-begin;++s.count[m];}
    } timer{stats,pkMode};
'''.replace('DIR',w.root+'/'+key)+src[i:]
    return [comm,h,src.encode()]
def screen(c,key,w):
    print('modes 1/2/4/8 cache on + poll budget 0/120/240/400 us')
    values=c.whfast.run(w,key,w.base,28)
    rows=w.fetch(0,'cat '+w.root+'/'+key+'-audit').decode().splitlines()
    assert [list(map(int,r.split())) for r in rows]==[[31+100*i,m] for i,m in enumerate(schedule)]
    assert len(values)==28
    def load(i):
        return [list(map(int,l.split())) for l in w.fetch(i,'cat '+w.root+'/'+key+'/cpu-*.dat').decode().splitlines()]
    with cf.ThreadPoolExecutor(4) as pool:data=sum(pool.map(load,range(4)),[])
    for m,b in zip([1,2,4,8],[0,120,240,400]):
        v=[x for i,x in enumerate(values) if i>=4 and schedule[i]==m]
        cpu=[(r,t/n/1000) for r,k,n,t in data if k==m and n>=1400]
        assert sorted(r for r,t in cpu)==list(range(32))
        print('budget',b,'GBps',statistics.median(v),min(v),max(v),'client_cpu_us_per_agree',statistics.mean(t for r,t in cpu if r))
if __name__=='__main__':
    s=inspect.getsource(pkowned.main).split('        results=')[0]
    s=s.replace('        sub=','        out=variant(out,key,w)\n        sub=')
    env=dict(vars(pkowned),prepare=pkdeps.rebuild,variant=variant,screen=screen)
    exec(s+'        screen(c,key,w)\n',env)
    env['main']()

from pathlib import Path
import traceback
p=Path(__file__).with_name('k2h02.py')
s=p.read_text().split('def main():')[0].replace('host-03c3c3ffH01','host-4c6669aeH02').replace("if label=='H01'","if label=='H02'")
exec(compile(s,str(p),'exec'))
def affinity(src,label):
    start=src.index('    InternalResourceGuard resourceGuard',src.index('int LaunchA5FullAllToAll('))
    snippet="""
    static thread_local bool attempted = false;
    if (!attempted && ranks == 32U) {
        attempted = true;
        cpu_set_t mask, chosen;
        CPU_ZERO(&chosen);
        int selected = -1;
        if (sched_getaffinity(0, sizeof(mask), &mask) == 0 && CPU_COUNT(&mask)>=8) {
            int index = (rank % 8U) * CPU_COUNT(&mask) / 8;
            for (int cpu = 0; cpu < CPU_SETSIZE; ++cpu) {
                if (!CPU_ISSET(cpu, &mask)) continue;
                if (index-- == 0) { selected=cpu; CPU_SET(cpu,&chosen); break; }
            }
            if (selected >= 0 && sched_setaffinity(0, sizeof(chosen), &chosen) != 0) selected=-1;
        }
        char path[256];
        std::snprintf(path, sizeof(path), "DIR/%u.pin",rank);
        if (auto *f=std::fopen(path,"w")) {
            std::fprintf(f,"%d%c",selected,10);
            std::fclose(f);
        }
    }
""".replace('DIR',root+'/'+tag+label)
    if label=='Compact':
        snippet=snippet.replace('(rank % 8U) * CPU_COUNT(&mask) / 8','(rank % 8U) + (CPU_COUNT(&mask) - 8) / 2')
    return '#include <sched.h>\n#include <cstdio>\n'+src[:start]+snippet+src[start:]
def main():
    print('experiment',tag,flush=True)
    src=h02(candidate(init()))
    assert sha(src.encode())=='1a40d34b7d48e19ca7b5808828add4765adc96025a4f912896f07f9d32ae8ef7'
    for label in ['Spread','Compact']:deploy(label,affinity(src,label))
    scores={k:[] for k in ['H02','Spread','Compact']}
    for n,label in enumerate(['H02','Spread','Compact','Compact','Spread','H02','Spread','H02','Compact']):
        scores[label].append(run(label,n))
        if label!='H02' and len(scores[label])==1:
            for i in range(4):
                pins=list(map(int,fetch(i,'cat '+root+'/'+tag+label+'/*.pin').split()))
                assert len(pins)==len(set(pins))==8 and min(pins)>=0
            print(label,'all 32 launch threads pinned, distinct per node')
        (cache/'scores.json').write_text(json.dumps(scores))
    print('median',{k:statistics.median(v) for k,v in scores.items()})
if __name__=='__main__':
    try:main()
    except Exception as exc:print('STOP',type(exc).__name__,[(f.name,f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-7:]])

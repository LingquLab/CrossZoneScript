from pathlib import Path
import traceback
p=Path(__file__).with_name('k2h02.py')
s=p.read_text().split('def main():')[0]
exec(compile(s,str(p),'exec'))
def query(src,label,trace):
    start=src.index('    localStatus = LaunchA5FullAllToAllKernel(args, stream);')
    end=src.index('    runtime->fullFailed =',start)
    query="""
        if (ranks == 32U && !prewarmRequired) {
            const auto until = std::chrono::steady_clock::now() + std::chrono::milliseconds(10);
            do {
                aclrtStreamStatus state = ACL_STREAM_STATUS_NOT_READY;
                if (aclrtStreamQuery(stream, &state) != ACL_SUCCESS || state == ACL_STREAM_STATUS_COMPLETE) break;
                PAUSE
            } while (std::chrono::steady_clock::now() < until);
        }
""".replace('PAUSE','usleep(25);' if label=='Q25' else '')
    before=after=''
    if trace:
        before="""
    static thread_local long long samples[131][4] {};
    static thread_local unsigned iter = 0U;
    auto tick = [](clockid_t id) -> long long {
        timespec ts {};
        clock_gettime(id, &ts);
        return ts.tv_sec * 1000000000LL + ts.tv_nsec;
    };
    auto* row = samples[iter % 131];
    auto cpu = tick(CLOCK_THREAD_CPUTIME_ID);
    auto wall = tick(CLOCK_MONOTONIC);
"""
        after="""
    row[0] = tick(CLOCK_MONOTONIC) - wall;
    row[1] = tick(CLOCK_THREAD_CPUTIME_ID) - cpu;
    if (++iter == 131) {
        char path[256];
        std::snprintf(path, sizeof(path), "DEST/%u.stats",rank);
        if (auto *f=std::fopen(path,"w")) {
            for (unsigned i=31;i<131;++i) std::fprintf(f,"%lld %lld %lld %lld%c",samples[i][0],samples[i][1],samples[i][2],samples[i][3],10);
            std::fclose(f);
        }
    }
""".replace('DEST',root+'/'+tag+label+'T')
    body=src[start:end]
    marker='        if (aclrtSynchronizeStream(stream) != ACL_SUCCESS ||'
    assert body.count(marker)==1
    if label!='Qref':body=body.replace(marker,query+marker)
    if trace:
        body=body.replace('            for (uint32_t sender =','            row[2] = tick(CLOCK_MONOTONIC) - wall;\n            for (uint32_t sender =')
        body=body.replace('    ret = TileXRCommAgreeInternalStatus(comm, localStatus);','    row[3] = tick(CLOCK_MONOTONIC);\n    ret = TileXRCommAgreeInternalStatus(comm, localStatus);\n    row[3] = tick(CLOCK_MONOTONIC) - row[3];')
    return '#include <chrono>\n#include <cstdio>\n#include <ctime>\n'+src[:start]+before+body+after+src[end:]
def metrics(label):
    ranks=[]
    for i in range(4):
        data=fetch(i,'cd '+root+'/'+tag+label+'T && cat *.stats')
        (cache/(label+str(i)+'.stats')).write_bytes(data)
        rows=[list(map(int,line.split())) for line in data.splitlines()]
        assert len(rows)==800
        ranks.extend(rows[k:k+100] for k in range(0,800,100))
    for c in range(4):
        v=[x[c]/1000 for rr in ranks for x in rr]
        w=sorted(max(rank[j][c] for rank in ranks)/1000 for j in range(100))
        print(label,['launch_to_agree','thread_cpu','launch_to_readback','agreement'][c],'mean, mean_max, p95_max, worst us',*[round(z,2) for z in [statistics.mean(v),statistics.mean(w),w[94],w[-1]]])
def main():
    print('experiment',tag,flush=True)
    src=h02(candidate(init()))
    assert sha(src.encode())=='1a40d34b7d48e19ca7b5808828add4765adc96025a4f912896f07f9d32ae8ef7'
    for label in ['Qref','Q25','Q0']:
        deploy(label+'T',query(src,label,True))
        deploy(label,query(src,label,False) if label!='Qref' else src)
    for i,k in enumerate(['Qref','Q25','Q0']):
        run(k+'T',i)
        try:metrics(k)
        except Exception as exc:print('metrics failed',type(exc).__name__)
    scores={k:[] for k in ['Qref','Q25','Q0']}
    for n,label in enumerate(['Qref','Q25','Q0','Q0','Q25','Qref','Q25','Qref','Q0'],3):
        scores[label].append(run(label,n))
        (cache/'scores.json').write_text(json.dumps(scores))
    print('median',{k:statistics.median(v) for k,v in scores.items()})
if __name__=='__main__':
    try:main()
    except Exception as exc:print('STOP',type(exc).__name__,[(f.name,f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-7:]])

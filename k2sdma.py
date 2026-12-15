from pathlib import Path
import traceback
p=Path(__file__).with_name('k2device.py')
s=p.read_text().split('def prepare(')[0]
exec(compile(s,str(p),'exec'))
def prepare(label,src):
    target=build+'/'+tag+label+'-src'
    call(0,'set -e; cd '+build+'; cp -a source/src/collectives/kernels '+target)
    path=target+'/tilexr_alltoall_urma_jetty_peers_progress_kernel.cpp'
    raw=fetch(0,'cat '+path)
    assert sha(raw)=='be99f0d4eb39832d6f3f549232efaf4a31c54060c3a9f6df7005cc5ee4593ac2'
    needle=b'ctx.comm->rankSize == 16U ? 2U : 1U'
    assert raw.count(needle)==1
    put(0,path,raw.replace(needle,b'(ctx.comm->rankSize == 16U || ctx.comm->rankSize == 32U) ? 2U : 1U'))
    deploy(label,src)
    print('device',label,hashes[label])
def main():
    print('experiment',tag,flush=True)
    src=h02(candidate(init()))
    assert sha(src.encode())=='1a40d34b7d48e19ca7b5808828add4765adc96025a4f912896f07f9d32ae8ef7'
    prepare('S2',src)
    prepare('S2N2',src.replace('args.progress.notifyInterval = 8U;', 'args.progress.notifyInterval = 2U;'))
    scores={k:[] for k in hashes}
    for n,label in enumerate(['H02','S2','S2N2','S2N2','S2','H02','S2','H02','S2N2']):
        scores[label].append(run(label,n))
        (cache/'scores.json').write_text(json.dumps(scores))
    print('median',{k:statistics.median(v) for k,v in scores.items()})
if __name__=='__main__':
    try:main()
    except Exception as exc:print('STOP',type(exc).__name__,[(f.name,f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-7:]])

from pathlib import Path
import traceback
p=Path(__file__).with_name('k2device.py')
s=p.read_text().split('def prepare(')[0].replace('k2-templates','whcl5-templates').replace('hyperinstance-k2sqb','hyperinstance-whcl5').replace('[7,3,6,4]','[7,2,8,1]').replace('host-4c6669aeH02','host-2f9260aaFinal').replace('H02','Ref')
exec(compile(s,str(p),'exec'))
f=Path(__file__).with_name('k2final.py').read_text(encoding='utf-8')
exec(f[f.index('def scoped('):f.index('\ndef main():')])
variants={'Offset':'position + die + sourceLane + peerLane','Reverse':'position * (1U + die) + sourceLane + peerLane','Skew':'position + sourceLane + peerLane * 2U + die'}
def prepare(label,src):
    target=build+'/'+tag+label+'-src'
    call(0,'set -e; cd '+build+'; cp -a source/src/collectives/kernels '+target)
    header=target+'/alltoall_jetty_peers_prefill.h'
    h=fetch(0,'cat '+header).decode()
    needle='position + sourceLane + peerLane'
    assert h.count(needle)==1
    put(0,header,h.replace(needle,variants[label]).encode())
    deploy(label,src)
    print('device',label,hashes[label],flush=True)
def main():
    global build
    print('experiment',tag,flush=True)
    if b'volume_ok' in call(0,'if test -w /home/ma-user/work; then echo volume_ok; fi'):
        build='/home/ma-user/work/tilexr-opt/whcl5/host-cache-55c9329a'
    src=scoped(init())
    assert sha(src.encode())=='8339349e1dbd25b49d8785c7a749247ad4baf4c650d9eecd112eef5846686f3d'
    for i in range(4):
        assert b'fe8c38e4d0e80c1b523a7eb302fbd0bd67458ce352bbbc2e13f8c7e12ab6ece2' in call(i,'sha256sum '+root+'/host-2f9260aaFinal/lib/'+lib)
    for label in variants:prepare(label,src)
    scores={k:[] for k in hashes}
    for n,label in enumerate(['Ref','Offset','Reverse','Skew','Skew','Reverse','Offset','Ref','Reverse','Ref','Skew','Offset']):
        scores[label].append(run(label,n))
        (cache/'scores.json').write_text(json.dumps(scores))
    print('median',{k:statistics.median(v) for k,v in scores.items()})
if __name__=='__main__':
    try:main()
    except Exception as exc:print('STOP',type(exc).__name__,[(f.name,f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-7:]])

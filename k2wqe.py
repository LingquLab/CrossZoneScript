from pathlib import Path
import traceback
p=Path(__file__).with_name('k2device.py')
s=p.read_text().split('def prepare(')[0].replace("'host-4c6669aeH02' if label=='H02' else tag+label","{'H02':'host-4c6669aeH02','N2':'host-184ef365N2'}.get(label,tag+label)")
exec(compile(s,str(p),'exec'))
hashes['N2']=base
def prepare(kib,src):
    label='W'+str(kib)
    target=build+'/'+tag+label+'-src'
    call(0,'set -e; cd '+build+'; cp -a source/src/collectives/kernels '+target)
    for file,needle in [('full','return 16U * 1024U;'),('prefill','wqeBytes != 16U * 1024U')]:
        header=target+'/alltoall_jetty_peers_'+file+'.h'
        h=fetch(0,'cat '+header).decode()
        assert h.count(needle)==1
        put(0,header,h.replace(needle,needle.replace('16U',str(kib)+'U')).encode())
    needle='if (wqeBytes == 16U * 1024U) args.progress.notifyInterval = 8U;'
    assert src.count(needle)==1 and 1024%(32*kib)==0
    deploy(label,src.replace(needle,'if (ranks == 32U && bytes >= 8U * 1024U * 1024U) args.progress.notifyInterval = %dU;'%(1024//(32*kib))))
    print('device',label,hashes[label])
try:
    print('experiment',tag,flush=True)
    src=h02(candidate(init()))
    assert sha(src.encode())=='1a40d34b7d48e19ca7b5808828add4765adc96025a4f912896f07f9d32ae8ef7'
    for i in range(4):
        assert b'd719e078ddae8f3841af685a314536ff15994397e060730c281955b6b7d71d38' in call(i,'sha256sum '+root+'/host-184ef365N2/lib/'+lib)
    for kib in (32,8): prepare(kib,src)
    scores={k:[] for k in hashes}
    for n,label in enumerate(['H02','N2','W32','W8','W8','W32','N2','H02','W32','H02','W8','N2']):
        scores[label].append(run(label,n))
        (cache/'scores.json').write_text(json.dumps(scores))
    print('median',{k:statistics.median(v) for k,v in scores.items()})
except Exception as exc:
    print('STOP',type(exc).__name__,[(f.name,f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-7:]])

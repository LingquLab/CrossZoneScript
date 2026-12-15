import whjetty as w
import time,json,statistics,traceback
w.tag='host-04e9f30f'
w.hashes.update(Offset='c1b23eac26c34b195c9bae695f76ce49333984c0895e1b08fd9b880266313458',Reverse='88291a00fde4bea1b175202fd831e658fb2e03ed53f407b3983b4a9efcf0065d',Skew='e632a31f8759ab47d483d39f26a4f27fefc22256c0f02741e181f6a24ba702c4')
def ready():
    for attempt in range(6):
        counts=[]
        for i in range(4):
            s=w.call(i,'npu-smi info',timeout=30).decode(errors='ignore')
            counts.append((s.lower().count('no running processes'),s.count(' OK ')))
        print('idle/healthy',counts,flush=True)
        if counts==[(8,8)]*4:return True
        if attempt<5:time.sleep(35)
    return False
def main():
    old=w.r.parent/w.tag
    scores=json.loads((old/'scores.json').read_text())
    assert {k:len(v) for k,v in scores.items()}==dict(Ref=1,Offset=1,Reverse=2,Skew=2)
    print('resume',w.cache.name)
    if not ready():
        print('not ready')
        return
    for i in range(4):
        for k,digest in w.hashes.items():
            folder='host-2f9260aaFinal' if k=='Ref' else w.tag+k
            assert digest.encode() in w.call(i,'sha256sum '+w.root+'/'+folder+'/'+w.kernel)
    for n,k in enumerate(['Offset','Ref','Reverse','Ref','Skew','Offset'],6):
        if n!=6 and not ready():return
        scores[k].append(w.run(k,n))
        (w.cache/'scores.json').write_text(json.dumps(scores))
    print('median',{k:statistics.median(v) for k,v in scores.items()})
if __name__=='__main__':
    try:main()
    except Exception as exc:print('STOP',type(exc).__name__,[(f.name,f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-7:]])

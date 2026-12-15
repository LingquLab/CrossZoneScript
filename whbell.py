import whjetty as w
from whresume import ready
from pathlib import Path
import json, statistics, time
w.tag=w.cache.name
w.hashes={'Ref':w.base}
def patch(s,n):
    anchor='    for (uint32_t round = 0U; round < count; round += kGrain) {'
    branch='            else {\n                ctx.QueueStore(queue->headAddr, head);'
    assert s.count(anchor)==s.count(branch)==1
    s=s.replace(anchor,'#if TILEXR_JETTY_PEERS_FULL && !TILEXR_SIM\n    uint32_t pending = 0U;\n#endif\n'+anchor)
    a=s.index('                // The sender owns this SQ.')
    s=s[:a]+'                pending = 0U;\n'+s[a:]
    return s.replace(branch,'''            else if (drain || completed == 1U || ++pending >= %dU) {
                pending = 0U;
                ctx.QueueStore(queue->headAddr, head);'''%n)
def main():
    receipt=Path.cwd()/'runs/whcl5-offset/1/execution/execution.json'
    for _ in range(180):
        if receipt.exists():
            state=json.loads(receipt.read_text(encoding='utf-8-sig'))
            if state.get('status')=='EXITED':
                assert state['exit_code']==0
                break
        time.sleep(10)
    else:raise SystemExit('offset pending')
    print('bell',w.tag,flush=True)
    if not ready():raise SystemExit('busy')
    w.build='/home/ma-user/work/tilexr-opt/whcl5/host-cache-55c9329a'
    src=w.scoped(w.init())
    assert w.sha(src.encode())=='8339349e1dbd25b49d8785c7a749247ad4baf4c650d9eecd112eef5846686f3d'
    for n in [2,4]:
        k='DB'+str(n)
        target=w.build+'/'+w.tag+k+'-src'
        w.call(0,'cd '+w.build+' && cp -a source/src/collectives/kernels '+target)
        f=target+'/tilexr_alltoall_urma_jetty_peers_progress_kernel.cpp'
        raw=w.fetch(0,'cat '+f)
        assert w.sha(raw)=='be99f0d4eb39832d6f3f549232efaf4a31c54060c3a9f6df7005cc5ee4593ac2'
        w.put(0,f,patch(raw.decode(),n).encode())
        w.deploy(k,src)
        print(k,w.hashes[k],flush=True)
    scores={k:[] for k in w.hashes}
    for i,k in enumerate('Ref DB2 DB4 DB4 DB2 Ref DB2 Ref DB4'.split()):
        if not ready():raise SystemExit('busy')
        scores[k].append(w.run(k,i))
        (w.cache/'scores.json').write_text(json.dumps(scores))
    print('median',{k:statistics.median(v) for k,v in scores.items()})
if __name__=='__main__':main()

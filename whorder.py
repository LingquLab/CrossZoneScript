from pathlib import Path
def ordered(h,expr):
    a=h.index('    template <typename T> int AllGather(')
    b=h.index('    int GetNodeNum()',a)
    c=h.index('    template <typename T> int ServerRecvSend(')
    d=h.index('    int rank_ =',c)
    gather=h[a:b].replace('AllGather(', 'GatherStatus(').replace('ServerRecvSend(', 'DistributeStatus(')
    server=h[c:d].replace('ServerRecvSend(', 'DistributeStatus(')
    anchor='for (int i = 1; i < rankSize_; ++i) {\n            if (Send('
    assert server.count(anchor)==1
    server=server.replace(anchor,'''for (int step = 1; step < rankSize_; ++step) {
            const int i = rankSize_ == 32 ? ('''+expr+''') : step;
            if (Send(''')
    return h[:a]+gather+h[a:c]+server+h[c:]
orders={'Interleave':'(step % 4) * 8 + step / 4','FarFirst':'32 - step'}
def main():
    import whresume, time, json
    receipt=Path.cwd()/'runs/whcl5-bell/2/execution/execution.json'
    for _ in range(180):
        if receipt.exists():
            state=json.loads(receipt.read_text(encoding='utf-8-sig'))
            if state.get('status')=='EXITED':
                if state['exit_code']!=0:raise SystemExit('bell failed')
                break
        time.sleep(10)
    else:raise SystemExit('bell pending')
    s=Path(__file__).with_name('k2socket.py').read_text()
    s=s[:s.index('def socket_source')]+s[s.index('def deploy'):s.index('def main():')]
    for a,b in [('k2-templates','whcl5-templates'),('hyperinstance-k2sqb','hyperinstance-whcl5'),('[7,3,6,4]','[7,2,8,1]'),('host-4c6669aeH02','host-2f9260aaFinal'),('H02','Ref'),('tilexr_sock_exchange.cpp.o','tilexr_comm.cpp.o')]:
        assert a in s
        s=s.replace(a,b)
    env={}
    exec(s,env)
    env['build']='/home/ma-user/work/tilexr-opt/whcl5/host-cache-55c9329a'
    build=env['build']
    call,fetch,put,tag,sha=[env[k] for k in ('call','fetch','put','tag','sha')]
    print('order',tag,flush=True)
    if not whresume.ready():raise SystemExit('busy')
    base=Path(__file__).with_name('k2socket.py').read_text()
    exec(base[base.index("    if b'COMMCACHE'"):base.index('    src,header=')].replace('    ','',1),env)
    raw=fetch(0,'cat '+build+'/source/src/comm/tilexr_comm.cpp')
    header=fetch(0,'cat '+build+'/source/src/comm/tools/socket/tilexr_sock_exchange.h')
    assert sha(raw)=='6b7d3b605ddbb4f8425a7f89dda8e8b33f3b5b281e75ea92d43f39a8f6cb36a3'
    assert sha(header)=='ce95e27bd7f69c254814d987b7d4bd1a8fe3404f52a9756a167cc65f57b0c0b8'
    src=raw.decode().replace('#include "tools/socket/tilexr_sock_exchange.h"','#include "order_status.h"')
    a=src.index('int TileXRComm::AgreeInternalStatus(')
    src=src[:a]+src[a:].replace('socketExchange_->AllGather(', 'socketExchange_->GatherStatus(',1)
    for label,expr in orders.items():
        folder=build+'/'+tag+label
        call(0,'mkdir -p '+folder)
        put(0,folder+'/order_status.h',ordered(header.decode(),expr).encode())
        env['deploy'](label,src)
    scores={k:[] for k in ['Ref',*orders]}
    for n,k in enumerate('Ref Interleave FarFirst FarFirst Interleave Ref Interleave Ref FarFirst'.split()):
        if not whresume.ready():raise SystemExit('busy')
        scores[k].append(env['run'](k,n))
        (env['cache']/'scores.json').write_text(env['json'].dumps(scores))
    print('median',{k:env['statistics'].median(v) for k,v in scores.items()})
if __name__=='__main__':main()

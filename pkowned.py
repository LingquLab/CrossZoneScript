from pkmap import prepare,p
import hashlib,shlex,statistics
def main():
    with p.tempfile.TemporaryDirectory() as tmp:
        dst=p.Path(tmp)
        prepare(dst)
        p.sys.path.insert(0,tmp)
        import whcombined as c
        w=c.w
        ref=(p.root/'reference.txt').read_text().strip()
        assert ref=='host-92cc8a77Final'
        start=p.time.monotonic()
        s=(dst/'k2socket.py').read_text()
        s=s[:s.index('def socket_source')]+s[s.index('def deploy'):s.index('def run(')]
        s=s.replace('k2-templates','pktf2-templates').replace('hyperinstance-k2sqb','hyperinstance-pktf2').replace('[7,3,6,4]','[6,1,5,4]')
        s=s.replace('incs=(-ILABEL ', 'incs=(-ILABEL -ILABEL/tools/socket -I/usr/local/Ascend/cann-9.2.2/aarch64-linux/pkg_inc/runtime/runtime ')
        s=s.replace("! -name 'tilexr_sock_exchange.cpp.o'", "! -name 'tilexr_sock_exchange.cpp.o' ! -name 'tilexr_comm.cpp.o'")
        s=s.replace('g++ -shared','g++ "${incs[@]}" $flags -fPIC -c LABEL/tools/socket/tilexr_sock_exchange.cpp -o LABEL-sock.o\ng++ -shared').replace('-o LABEL.so LABEL.o','-o LABEL.so LABEL.o LABEL-sock.o')
        env={}
        exec(s,env)
        if b'volume_ok' in w.call(0,'if test -w /home/ma-user/work; then echo volume_ok; fi'):
            env['build']='/home/ma-user/work/tilexr-opt/pktf2/host-cache-55c9329a'
        build=env['build']
        key=env['tag']+'Owned'
        print('candidate',key,flush=True)
        cmd="cd "+build+"/source/src/comm && cat tilexr_comm.cpp && echo PKDIV && cat tools/socket/tilexr_sock_exchange.h && echo PKDIV && cat tools/socket/tilexr_sock_exchange.cpp"
        data=w.fetch(0,cmd).split(b'PKDIV\n')
        assert len(data)==3
        out=[]
        for raw,(before,after,changes) in zip(data,edits):
            assert w.sha(raw)==before
            lines=raw.decode().splitlines(keepends=True)
            for index,count,repl in reversed(changes):lines[index:index+count]=[repl]
            updated=''.join(lines).encode()
            assert w.sha(updated)==after
            out.append(updated)
        print('3 source hashes verified',flush=True)
        sub=build+'/'+key+'/tools/socket'
        w.call(0,'mkdir -p '+sub)
        for ext,raw in zip(['h','cpp'],out[1:]):w.put(0,sub+'/tilexr_sock_exchange.'+ext,raw)
        try:env['deploy']('Owned',out[0].decode())
        except RuntimeError:
            import re
            for f in env['cache'].glob('failure*'):
                print(re.findall(r'(?:fatal )?error: [^\n]{1,155}',f.read_text(errors='replace'))[:5],flush=True)
            raise
        print('build_s',round(p.time.monotonic()-start,2),flush=True)
        results={'O':[],'R':[]}
        for k in 'ORROORRO':
            results[k].append(c.measure(key if k=='O' else ref))
            (w.cache/'owned.json').write_text(p.json.dumps(results))
        for name,f in [('first',lambda x:x[0]),('steady',lambda x:statistics.median(x[-4:]))]:
            gains=[100*(f(i)/f(r)-1) for i,r in zip(results['O'],results['R'])]
            print(name,{k:statistics.median(map(f,v)) for k,v in results.items()},gains,statistics.median(gains))
edits=[('6b7d3b605ddbb4f8425a7f89dda8e8b33f3b5b281e75ea92d43f39a8f6cb36a3', 'f78bf1d92e7387cbb338091251142ee6cbf74fadd134add877300a08c855b06c', [(1749, 2, '    const int exchangeRet = socketExchange_->GatherStatus(local, allStatus.data());\n')]), ('ce95e27bd7f69c254814d987b7d4bd1a8fe3404f52a9756a167cc65f57b0c0b8', 'c8775644455f4780bb52003c2de2855c7a0fb52c6cb1d1af81b2617616aab0d9', [(84, 0, '    int GatherStatus(int32_t local, int32_t *statuses);\n'), (196, 0, '    struct StatusSender;\n    std::unique_ptr<StatusSender[]> statusSenders_;\n    bool serialStatus_ = false;\n    int SendStatuses(const int32_t *statuses, int begin, int end) const;\n\n')]), ('047b634ecf1cc2458777d2cd51890aff0a44bbf97fa45e08624004a1b9933bd1', 'c56a3e542921cde2e2e2d15f149403ef5eef62cfd43e955223a2538176c557c3', [(15, 0, '#include <condition_variable>\n#include <mutex>\n#include <thread>\n'), (65, 0, '\nnamespace {\nconstexpr int STATUS_RANKS = 32;\nconstexpr int STATUS_WIDTH = 8;\nconstexpr int STATUS_HELPERS = STATUS_RANKS / STATUS_WIDTH - 1;\n}\n\n// 每个辅助线程负责连续的 8 个 rank。调用者等待所有线程完成后才复用状态数组。\nstruct TileXRSockExchange::StatusSender {\n    mutex lock;\n    condition_variable changed;\n    const TileXRSockExchange *owner = nullptr;\n    const int32_t *pending = nullptr;\n    int begin = 0;\n    int result = TILEXR_SUCCESS;\n    bool stop = false;\n    thread worker;\n\n    StatusSender() : worker([this] {\n        unique_lock<mutex> guard(lock);\n        for (;;) {\n            changed.wait(guard, [this] { return pending || stop; });\n            if (stop) return;\n            guard.unlock();\n            const int ret = owner->SendStatuses(pending, begin, begin + STATUS_WIDTH);\n            guard.lock();\n            result = ret;\n            pending = nullptr;\n            changed.notify_one();\n        }\n    }) {}\n\n    ~StatusSender()\n    {\n        {\n            lock_guard<mutex> guard(lock);\n            stop = true;\n        }\n        changed.notify_one();\n        worker.join();\n    }\n\n    void Start(const TileXRSockExchange *exchange, const int32_t *statuses, int first)\n    {\n        lock_guard<mutex> guard(lock);\n        owner = exchange;\n        begin = first;\n        pending = statuses;\n        changed.notify_one();\n    }\n\n    int Wait()\n    {\n        unique_lock<mutex> guard(lock);\n        changed.wait(guard, [this] { return !pending; });\n        return result;\n    }\n};\n\nint TileXRSockExchange::SendStatuses(const int32_t *statuses, int begin, int end) const\n{\n    int result = TILEXR_SUCCESS;\n    for (int i = begin; i < end; ++i) {\n        if (Send(clientFds_[i], statuses, STATUS_RANKS * sizeof(int32_t), 0) <= 0) {\n            TILEXR_LOG(ERROR) << "状态发送失败，rank=" << i;\n            result = TILEXR_ERROR_INTERNAL;\n        }\n    }\n    return result;\n}\n\nint TileXRSockExchange::GatherStatus(int32_t local, int32_t *statuses)\n{\n    // 首次交换沿用原有连接初始化流程，客户端报文格式保持不变。\n    if (!isInit_ || !IsServer() || rankSize_ != STATUS_RANKS || serialStatus_) {\n        return AllGather(&local, 1, statuses);\n    }\n    if (!statusSenders_) {\n        try {\n            statusSenders_.reset(new StatusSender[STATUS_HELPERS]);\n        } catch (const std::exception &error) {\n            TILEXR_LOG(WARN) << "创建状态发送线程失败，回退到串行发送：" << error.what();\n            serialStatus_ = true;\n            return AllGather(&local, 1, statuses);\n        }\n    }\n    if (ConfigureIoTimeout(0) != TILEXR_SUCCESS) return TILEXR_ERROR_INTERNAL;\n    statuses[0] = local;\n    for (int i = 1; i < rankSize_; ++i) {\n        if (Recv(clientFds_[i], statuses + i, sizeof(local), MSG_WAITALL) <= 0)\n            return TILEXR_ERROR_INTERNAL;\n    }\n    for (int i = 0; i < STATUS_HELPERS; ++i) {\n        statusSenders_[i].Start(this, statuses, (i + 1) * STATUS_WIDTH);\n    }\n    int result = SendStatuses(statuses, 1, STATUS_WIDTH);\n    for (int i = 0; i < STATUS_HELPERS; ++i) {\n        if (statusSenders_[i].Wait() != TILEXR_SUCCESS) result = TILEXR_ERROR_INTERNAL;\n    }\n    return result;\n}\n'), (357, 0, '    statusSenders_.reset();\n')])]
if __name__=='__main__':main()

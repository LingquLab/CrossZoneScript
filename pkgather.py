import pksweep as p
def gather(h,unused):
    import whfan
    s=whfan.fan(h,4)
    a=s.index('        for (int i = 1;',s.index('int DistributeStatus('))
    b=s.index('        if (rankSize_ == 32',a)
    original=s[a:b]
    s=s[:a]+s[b:]
    s=s.replace('int status = 0;', 'int status = 0;\n                bool receiving = false;')
    s=s.replace('if (owner->Send(owner->clientFds_[i], buf, 32 * sizeof(T), 0) <= 0)', '''if ((receiving ? owner->Recv(owner->clientFds_[i], buf+i, sizeof(T), MSG_WAITALL) :
                                owner->Send(owner->clientFds_[i], buf, 32 * sizeof(T), 0)) <= 0)''')
    s=s.replace('            constexpr int lanes = 4;\n            static thread_local Sender senders[lanes-1];','''            static thread_local Sender senders[7];
            auto transfer = [&](int lanes, bool receiving) -> int {''')
    s=s.replace('s.owner = this;','s.receiving = receiving; s.owner = this;')
    s=s.replace('if (Send(clientFds_[i], recvBuf, 32 * sizeof(T), 0) <= 0)', '''if ((receiving ? Recv(clientFds_[i], recvBuf+i, sizeof(T), MSG_WAITALL) :
                        Send(clientFds_[i], recvBuf, 32 * sizeof(T), 0)) <= 0)''')
    s=s.replace('for (auto &s : senders) {','for (int j=0; j<lanes-1; ++j) { auto &s=senders[j];')
    anchor='            return result;\n        }\n        for (int step'
    assert s.count(anchor)==1
    s=s.replace(anchor,'''            return result;
            };
            const int rc = transfer(pkLanes, true);
            if (rc != TILEXR_SUCCESS) return rc;
            return transfer(4, false);
        }
'''+original+'        for (int step')
    return 'static thread_local int pkLanes=1;\n'+s
def fast(dst):
    prepare_base(dst)
    f=dst/'whorder.py'
    s=f.read_text()
    s=s.replace('    if not whresume.ready():raise SystemExit(\'busy\')',"""    import concurrent.futures
    def healthy(i):
        output=call(i,'npu-smi info',timeout=40).lower()
        return output.count(b'no running processes')==8 and output.count(b' ok ')==8
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        assert all(pool.map(healthy,range(4)))""")
    a=s.index('    raw=fetch(')
    b=s.index('    assert sha(raw)',a)
    s=s[:a]+'''    raw,header=fetch(0,'cd '+build+'/source/src/comm && cat tilexr_comm.cpp && echo __PKSEP__ && cat tools/socket/tilexr_sock_exchange.h').split(b'__PKSEP__\\n')
'''+s[b:]
    f.write_text(s)
    f=dst/'k2socket.py'
    s=f.read_text()
    a=s.index("        call(i,'cp -a ")
    b=s.index('    with concurrent.futures',a)
    s=s[:a]+'''        dest=path+'/lib/'+lib
        cmd='set -e; cp -a '+root+'/host-92cc8a77Final '+path+'; cat > '+dest+'.part; echo '+sha(data)+'  '+dest+'.part | sha256sum -c -; mv '+dest+'.part '+dest+'; sha256sum '+path+'/'+kernel
        assert base.encode() in call(i,cmd,data,200)
'''+s[b:]
    f.write_text(s)
prepare_base=p.prepare
if __name__=='__main__':
    print('receive lanes 1/2/4/8, send lanes 4',flush=True)
    p.switch=gather
    p.prepare=fast
    p.main()

from pkgather import p,fast
def mapped(h,unused):
    import whfan
    s=whfan.fan(h,4)
    s=s.replace('struct Sender {','''struct Sender {
                int mode = 1;
                static int target(int i, int mode) {
                    if (mode == 2) return (i % 8) * 4 + i / 8;
                    if (mode == 4) return ((i / 8 + i % 8) % 4) * 8 + i % 8;
                    if (mode == 8) return 32 - i;
                    return i;
                }''')
    s=s.replace('owner->clientFds_[i]', 'owner->clientFds_[target(i, mode)]')
    s=s.replace('s.owner = this;', 's.mode = pkLanes; s.owner = this;')
    s=s.replace('Send(clientFds_[i], recvBuf, 32 * sizeof(T)', 'Send(clientFds_[Sender::target(i,pkLanes)], recvBuf, 32 * sizeof(T)')
    assert s.count('target(')==3
    return 'static thread_local int pkLanes=1;\n'+s
def prepare(dst):
    fast(dst)
    f=dst/'whorder.py'
    s=f.read_text()
    a=s.index('    base=Path(__file__)')
    b=s.index('    raw,header=',a)
    s=s[:a]+s[b:]
    s=s.replace("cd '+build+'/source/src/comm && cat", "cd '+build+' && test -f .comm-ready && cd source/src/comm && cat")
    s=s.replace("        call(0,'mkdir -p '+folder)","        assert folder.startswith(build+'/host-')")
    s=s.replace("        put(0,folder+'/order_status.h',ordered(header.decode(),expr).encode())","""        data=ordered(header.decode(),expr).encode()
        dest=folder+'/order_status.h'
        call(0,'set -e; mkdir '+folder+'; cat > '+dest+'; echo '+sha(data)+'  '+dest+' | sha256sum -c -',data,100)""")
    f.write_text(s)
if __name__=='__main__':
    print('4 senders, 1 contiguous 2 striped 4 rotated 8 reverse',flush=True)
    p.switch=mapped
    p.prepare=prepare
    p.main()

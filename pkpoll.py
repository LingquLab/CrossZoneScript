import pkdeps,pkowned,inspect,statistics
from pksweep import schedule

def variant(out,key,w):
    comm,h,cpp=[x.decode() for x in out]
    anchor='    return magic_.fetch_add(1);'
    assert comm.count(anchor)==1
    comm='#include <cstdio>\nnamespace TileXR { extern thread_local int pkMode; }\n'+comm.replace(anchor,r'''
    static thread_local unsigned iteration=0;
    const unsigned n=iteration++;
    constexpr int modes[]={MODES};
    const unsigned batch=n<31?0:(n-31)/100;
    TileXR::pkMode=batch<28?modes[batch]:1;
    if(rank_==0 && n>=31 && (n-31)%100==0){
        if(auto *fp=fopen("AUDIT","a")){
            fprintf(fp,"%u %d\n",n,TileXR::pkMode);
            fclose(fp);
        }
    }
'''.replace('MODES',','.join(map(str,schedule))).replace('AUDIT',w.root+'/'+key+'-audit')+anchor)
    h=h.replace('bool isInit_ = false;', 'mutable bool zeroTimeout_ = false;\n    bool isInit_ = false;')
    cpp='#include <chrono>\nnamespace TileXR { thread_local int pkMode=1; }\n'+cpp
    a=cpp.index('    timeval timeout {};',cpp.index('::ConfigureIoTimeout('))
    b=cpp.index('    return TILEXR_SUCCESS;',a)
    cpp=cpp[:a]+'''    if ((pkMode==2 || pkMode==8) && !timeoutMs && zeroTimeout_) return TILEXR_SUCCESS;
    zeroTimeout_=false;
'''+cpp[a:b]+'''    zeroTimeout_=timeoutMs==0;
'''+cpp[b:]
    a=cpp.index('    if (!isInit_ || !IsServer()')
    cpp=cpp[:a]+'''    if (isInit_ && !IsServer() && rankSize_==32 && (pkMode==4 || pkMode==8)) {
        if (ConfigureIoTimeout(0)!=TILEXR_SUCCESS || Send(fd_,&local,sizeof(local),0)<=0)
            return TILEXR_ERROR_INTERNAL;
        const auto end=std::chrono::steady_clock::now()+std::chrono::microseconds(240);
        auto *buf=reinterpret_cast<unsigned char*>(statuses);
        size_t left=sizeof(local)*32;
        do {
            const auto n=::recv(fd_,buf,left,MSG_DONTWAIT);
            if(n>0){
                buf+=n;
                left-=n;
                if(!left) return TILEXR_SUCCESS;
            } else if(n==0 || (errno!=EAGAIN && errno!=EWOULDBLOCK && errno!=EINTR)) {
                return TILEXR_ERROR_INTERNAL;
            }
        } while(std::chrono::steady_clock::now()<end);
        return Recv(fd_,buf,left,MSG_WAITALL)>0 ? TILEXR_SUCCESS : TILEXR_ERROR_INTERNAL;
    }
'''+cpp[a:]
    return [x.encode() for x in (comm,h,cpp)]

def screen(c,key,w):
    values=c.whfast.run(w,key,w.base,28)
    rows=w.fetch(0,'cat '+w.root+'/'+key+'-audit').decode().splitlines()
    assert [list(map(int,r.split())) for r in rows]==[[31+100*i,m] for i,m in enumerate(schedule)]
    assert len(values)==28
    for m,label in zip([1,2,4,8],['Owned','cache','poll240','both']):
        v=[x for i,x in enumerate(values) if i>=4 and schedule[i]==m]
        print(label,len(v),statistics.median(v),min(v),max(v))
if __name__=='__main__':
    s=inspect.getsource(pkowned.main).split('        results=')[0]
    s=s.replace('        sub=','        out=variant(out,key,w)\n        sub=')
    env=dict(vars(pkowned),prepare=pkdeps.rebuild,variant=variant,screen=screen)
    exec(s+'        screen(c,key,w)\n',env)
    env['main']()

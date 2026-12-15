import subprocess,sys,re,json,shlex,base64,hashlib,traceback,statistics,concurrent.futures,uuid
from pathlib import Path
r=Path.cwd()/'k2-templates/runs'
p=r/'huabei3-32p-three-bench-stage/1/execution/script.py'
ns={'__file__':str(p)}
exec(p.read_text(encoding='utf-8').split('sources =')[0].replace('"l00929943@"+host','"root@"+host'),ns)
root='/root/huabei3-alltoall-32p-55c9329a'
origin='/home/l00929943/tilexr-full-wqe16k-55c9329a-gitarch/candidate'
build=root+'/host-cache-55c9329a'
lib='libtile-comm.so'
kernel='lib/tilexr/kernels/tilexr_alltoall_urma_jetty_peers_full_kernel.o'
base='809cc885b77536cdf7e112280bb5798dcea14b0483b794606b79c9f1be600c1c'
tag='host-'+uuid.uuid4().hex[:8]
cache=r.parent/tag
cache.mkdir()
sha=lambda b:hashlib.sha256(b).hexdigest()
def call(i,cmd,data=None,timeout=100):
    if i<0:
        a=ns['legacy']('7.248.102.57',cmd,capture_output=True,timeout=timeout)
    else:
        a=ns['cloud'](i,'test $(hostname) = hyperinstance-k2sqb-%05d || exit 47; '%[7,3,6,4][i]+cmd,input=data,capture_output=True,timeout=timeout)
    if a.returncode:
        (cache/('failure'+str(i))).write_bytes(a.stdout+a.stderr)
        print('exit',i,a.returncode,[l[:185] for l in (a.stderr+a.stdout).decode(errors='ignore').splitlines() if re.search('header=|CXX_FLAGS|CXX_DEFINES|undefined symbol|error:|not found|No such|cannot find|undefined reference|Permission denied|not a directory|failed|Error:',l,re.I) and not re.search('key|secret|token|password|pem',l,re.I)][:10])
        raise RuntimeError('command')
    return a.stdout
def fetch(i,cmd):
    b=call(i,"set -eo pipefail; echo K2BEGIN; ("+cmd+") | base64; echo K2END",timeout=200)
    return base64.b64decode(b.split(b'K2BEGIN')[-1].split(b'K2END')[0])
def put(i,path,data):
    call(i,'set -e; cat > '+path+'.part; echo '+sha(data)+'  '+path+'.part | sha256sum -c -; mv '+path+'.part '+path,data,200)
def socket_source(src,header,label):
    assert sha(src.encode())=='047b634ecf1cc2458777d2cd51890aff0a44bbf97fa45e08624004a1b9933bd1'
    assert sha(header.encode())=='ce95e27bd7f69c254814d987b7d4bd1a8fe3404f52a9756a167cc65f57b0c0b8'
    if label in ('H03','H05'):
        src=src.replace('#include <netinet/in.h>','#include <netinet/in.h>\n#include <netinet/tcp.h>')
        for needle,fd in [('        clientFds_[rank] = fd;', 'fd'),('    if (Send(fd_, &rank_,','fd_')]:
            indent=needle[:len(needle)-len(needle.lstrip())]
            extra=['const int immediate = 1;',f'if (setsockopt({fd}, IPPROTO_TCP, TCP_NODELAY, &immediate, sizeof(immediate)) != 0) {{','    TILEXR_LOG(WARN) << "TCP_NODELAY: " << strerror(errno);','}']
            assert src.count(needle)==1
            src=src.replace(needle,''.join(indent+l+'\n' for l in extra)+needle)
    if label in ('H04','H05'):
        header=header.replace('    bool isInit_ = false;','    bool isInit_ = false;\n    mutable bool defaultTimeoutSet_ = false;')
        src=src.replace('    timeval timeout {};','''    // 仅复用当前连接上已成功设置的默认值。部分失败时必须重新设置所有连接。
    if (timeoutMs == 0 && defaultTimeoutSet_) return TILEXR_SUCCESS;
    defaultTimeoutSet_ = false;
    timeval timeout {};''',1)
        a=src.index('    return TILEXR_SUCCESS;',src.index('int TileXRSockExchange::ConfigureIoTimeout'))
        src=src[:a]+'    defaultTimeoutSet_ = timeoutMs == 0;\n'+src[a:]
        src=src.replace('int TileXRSockExchange::Prepare()\n{','int TileXRSockExchange::Prepare()\n{\n    defaultTimeoutSet_ = false;')
    return src,header
def deploy(label,s):
    key=tag+label
    put(0,build+'/'+key+'.cpp',s.encode())
    script="""source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1
set -eo pipefail
cd BUILD
obj=build-off/src/comm/CMakeFiles/tile-comm.dir
libs=ROOT/tilexr/install-off/lib
incs=(-ILABEL -Ibuild-off/src/comm/include -Isource/src/comm/tools/socket -Isource/include -Isource/src/comm -Isource/src/common -Isource/src/collectives/kernels -Isource/src/collectives/host -Isource/3rdparty/spdlog/include)
links=(-L"$libs" -L/usr/local/Ascend/driver/lib64/driver -L/usr/local/Ascend/driver/lib64/common)
for dir in "$ASCEND_HOME_PATH" "$ASCEND_TOOLKIT_HOME" /usr/local/Ascend/{cann-9.2.2,cann,ascend-toolkit/latest}; do
    test -n "$dir" || continue
    for sub in "$dir/aarch64-linux" "$dir" "$dir/arm64-linux"; do
        test -d "$sub/include" || continue
        incs+=("-I$sub/include" "-I$sub/pkg_inc" "-I$sub/pkg_inc/runtime" "-I$sub/include/driver")
        links+=("-L$sub/lib64")
    done
done
header=$(find -L /usr/local/Ascend/cann-9.2.2 -name acl_base.h -path '*/acl/*' -print -quit 2>/dev/null || true)
if test -n "$header"; then incs+=("-I${header%/acl/acl_base.h}"); fi
flags=$(sed -n 's/^CXX_[A-Z]* = //p' "$obj/flags.make" | sed 's|ORIGIN|BUILD|g')
echo "header=$header"
grep -E '^CXX_(DEFINES|FLAGS)' "$obj/flags.make"
ls "$libs" | grep '^libtile'
g++ "${incs[@]}" $flags -fPIC -c LABEL.cpp -o LABEL.o
mapfile -t others < <(find "$obj" -name '*.cpp.o' ! -name 'tilexr_sock_exchange.cpp.o')
if (( ${#others[@]} < 5 )); then echo "error: object count ${#others[@]}" >&2; exit 51; fi
g++ -shared -Wl,-soname,libtile-comm.so -o LABEL.so LABEL.o "${others[@]}" "${links[@]}" -lascendcl -lruntime -lprofapi -lascend_hal -ldl -pthread $(if grep -q libnnopbase "$obj/link.txt"; then echo -lnnopbase; fi)
LD_LIBRARY_PATH="$libs:$LD_LIBRARY_PATH" ldd -r LABEL.so > LABEL.ldd 2>&1
if grep -E 'undefined symbol|not found' LABEL.ldd; then exit 52; fi
""".replace('ORIGIN',origin).replace('BUILD',build).replace('ROOT',root).replace('LABEL',key)
    result=call(0,'bash -c '+shlex.quote(script),timeout=240)
    print([l for l in result.decode(errors='ignore').splitlines() if l.startswith('header=')])
    data=fetch(0,'cat '+build+'/'+key+'.so')
    assert data.startswith(b'\x7fELF')
    path=root+'/'+key
    def worker(i):
        call(i,'cp -a '+root+'/host-4c6669aeH02 '+path)
        put(i,path+'/lib/'+lib,data)
        assert base.encode() in call(i,'sha256sum '+path+'/'+kernel)
    with concurrent.futures.ThreadPoolExecutor(4) as pool:list(pool.map(worker,range(4)))
    print('deployed',key,sha(data),flush=True)
def run(label,n,quick=False):
    d=r/'huabei3-32p-tilexr-perf'
    name=tag+label+'.py'
    s=(d/'1/execution/script.py').read_text(encoding='utf-8')
    if label!='B':
        assert 'tilexr/install-off' in s
        s=s.replace('tilexr/install-off','host-4c6669aeH02' if label=='H02' else tag+label)
    if quick:
        assert '"--warmup","30","--iterations","100"' in s
        s=s.replace('"--warmup","30","--iterations","100"','"--warmup","5","--iterations","20"')
    (d/'1/execution'/name).write_text(s,encoding='utf-8')
    b=d/'3/execution'/name
    b.write_text((b.parent/'script.py').read_text(encoding='utf-8').replace('"script.py"','"'+name+'"'),encoding='utf-8')
    a=subprocess.run([sys.executable,'-X','utf8',str(b)],capture_output=True,timeout=900)
    (cache/(str(n)+'.log')).write_bytes(a.stdout+a.stderr)
    rows=[json.loads(l) for l in a.stdout.decode(errors='ignore').splitlines() if l.startswith('{')]
    print(n,label,quick,a.returncode,[{k:v for k,v in j.items() if k in ['stage','idle','validated_ranks','acl_event_max_rank_us','rank_GBps','categories']} for j in rows],flush=True)
    if a.returncode:print('launcher',re.findall('line [0-9]+|[a-zA-Z]+Error',a.stderr.decode(errors='ignore'))[-12:])
    assert a.returncode==0 and any(j.get('stage')=='passed' and j.get('validated_ranks')==32 for j in rows)
    return next(j['rank_GBps'] for j in rows if j.get('stage')=='passed')
def main():
    print('experiment',tag,flush=True)
    for i in range(4):
        assert b'd24857f835022ed4bac7b978e6ae589f7eda6faf210c6cb13356304cbc545c05' in call(i,'sha256sum '+root+'/host-4c6669aeH02/lib/libtilexr-collectives.so')
    if b'COMMCACHE' not in call(0,'cd '+build+' && if test -f .comm-ready; then echo COMMCACHE; fi'):
        pkg=fetch(-1,'cd '+origin+' && tar czf - build-off/src/comm/CMakeFiles/tile-comm.dir build-off/src/comm/include')
        assert pkg.startswith(bytes([31,139]))
        put(0,build+'/comm.tgz',pkg)
        call(0,'cd '+build+' && tar xzf comm.tgz && touch .comm-ready')
    src,header=[fetch(0,'cat '+build+'/source/src/comm/tools/socket/tilexr_sock_exchange.'+ext).decode() for ext in ('cpp','h')]
    for label in ['H03','H04','H05']:
        cpp,h=socket_source(src,header,label)
        call(0,'mkdir -p '+build+'/'+tag+label)
        put(0,build+'/'+tag+label+'/tilexr_sock_exchange.h',h.encode())
        deploy(label,cpp)
    for i,label in enumerate(['H03','H04','H05']):run(label,i,True)
    scores={k:[] for k in ['H02','H03','H04','H05']}
    for n,label in enumerate(['H02','H03','H04','H05','H05','H04','H03','H02','H04','H02','H05','H03'],3):
        scores[label].append(run(label,n))
        (cache/'scores.json').write_text(json.dumps(scores))
    print('median',{k:statistics.median(v) for k,v in scores.items()})
if __name__=='__main__':
    try:main()
    except Exception as exc:
        print('STOP',type(exc).__name__,[(f.name,f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-7:]])

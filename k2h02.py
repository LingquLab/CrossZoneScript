import subprocess,sys,re,json,shlex,base64,hashlib,traceback,statistics,concurrent.futures,uuid
from pathlib import Path
r=Path.cwd()/'k2-templates/runs'
p=r/'huabei3-32p-three-bench-stage/1/execution/script.py'
ns={'__file__':str(p)}
exec(p.read_text(encoding='utf-8').split('sources =')[0].replace('"l00929943@"+host','"root@"+host'),ns)
root='/root/huabei3-alltoall-32p-55c9329a'
origin='/home/l00929943/tilexr-full-wqe16k-55c9329a-gitarch/candidate'
build=root+'/host-cache-55c9329a'
lib='libtilexr-collectives.so'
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
def init():
    for i in range(4):
        assert base.encode() in call(i,'cd '+root+'/tilexr/install-off && sha256sum '+kernel)
    call(0,'mkdir -p '+build)
    if b'K2READY' not in call(0,'cd '+build+'; if test -f .ready; then echo K2READY; fi'):
        pkg=fetch(-1,'cd '+origin+' && tar czf - source/include source/src source/3rdparty/spdlog/include build-off/src/collectives/CMakeFiles/tilexr-collectives.dir')
        assert pkg.startswith(bytes([31,139]))
        print('cache',len(pkg),sha(pkg))
        put(0,build+'/source.tgz',pkg)
        call(0,'cd '+build+' && tar xzf source.tgz && touch .ready')
    src=fetch(0,'cat '+build+'/source/src/collectives/host/collective_launcher.cpp')
    assert sha(src)=='5c1be73673b62e67bc742be947650739fcb44855c5bb527a531e21a743f7cf92'
    return src.decode()
def candidate(s):
    a=s.index('    ret = TileXRCommAgreeInternalStatus(comm, localStatus);',s.index('int LaunchA5FullAllToAll('))
    b=s.index('    auto *workspace',a)
    s=s[:a]+'''    // 所有 rank 一起推进 magic，即使本地预填失败也要保持序号一致。
    // 启动前统一汇总预填、magic 和状态区清零的错误。
    int64_t magic = 0;
    ret = TileXRCommNextMagic(comm, &magic);
    if (localStatus == TILEXR_SUCCESS) {
        localStatus = ret != TILEXR_SUCCESS ? ret :
            (magic <= 0 || magic > (INT32_MAX - 2) / 3 ? TILEXR_ERROR_INTERNAL : TILEXR_SUCCESS);
    }
'''+s[b:]
    assert sha(s.encode())=='f8d8552c11446da508c59bcc9cb4d1371c5102f4c9b51b234d43e7e4553349e1'
    return s
def instrument(s):
    a=s.index('int LaunchA5FullAllToAll(')
    head='#include <chrono>\n#include <cstdio>\n'+s[:a]
    s=s[a:]
    s=s.replace('    InternalResourceGuard resourceGuard', '''    static thread_local long long marks[160][15] {};
    static thread_local unsigned iter = 0;
    auto* row = marks[iter % 160];
    auto stamp = [row](unsigned i) { row[i] = std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count(); };
    stamp(0);
    InternalResourceGuard resourceGuard''')
    a=s.index('    ret = TileXRCommAgreeInternalStatus(comm, aclrtSynchronizeStream')
    b=s.index('    if (ret != TILEXR_SUCCESS)',a)
    s=s[:a]+'''    stamp(1);
    int syncResult = aclrtSynchronizeStream(stream);
    stamp(2);
    ret = TileXRCommAgreeInternalStatus(comm, syncResult == ACL_SUCCESS ? TILEXR_SUCCESS : TILEXR_ERROR_MKIRT);
    stamp(3);
'''+s[b:]
    for i,needle in [(4,'    ret = TileXRCommAgreeInternalStatus(comm, localStatus);'),(5,'    int64_t magic = 0;'),(6,'    auto *workspace ='),(8,'    FullKernelArgs args'),(9,'    localStatus = LaunchA5FullAllToAllKernel'),(10,'    if (localStatus == TILEXR_SUCCESS) {'),(13,'    runtime->fullFailed =')]:
        assert needle in s
        s=s.replace(needle,'    stamp('+str(i)+');\n'+needle,1)
    a=s.index('    ret = TileXRCommAgreeInternalStatus(comm, localStatus);',s.index('stamp(6)'))
    s=s[:a]+'    stamp(7);\n'+s[a:]
    a=s.rindex('    ret = TileXRCommAgreeInternalStatus(comm, localStatus);')
    s=s[:a]+'    stamp(12);\n'+s[a:]
    s=s.replace('if (aclrtSynchronizeStream(stream) != ACL_SUCCESS ||','int done = aclrtSynchronizeStream(stream);\n        stamp(11);\n        if (done != ACL_SUCCESS ||')
    s=s.replace('            for (uint32_t sender =','            stamp(14);\n            for (uint32_t sender =',1)
    s=s.replace('    stamp(13);','''    stamp(13);
    if (++iter == 131) {
        char path[256];
        std::snprintf(path, sizeof(path), "TRACEPATH/%u.csv", rank);
        if (auto *f = std::fopen(path, "w")) {
            for (unsigned j=0;j<iter;++j) {
                for (auto v:marks[j]) std::fprintf(f,"%lld ",v);
                std::fputc(10,f);
            }
            std::fclose(f);
        }
    }'''.replace('TRACEPATH',root+'/'+tag+'T'))
    return head+s
def deploy(label,s):
    key=tag+label
    put(0,build+'/'+key+'.cpp',s.encode())
    script="""source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1
set -eo pipefail
cd BUILD
obj=build-off/src/collectives/CMakeFiles/tilexr-collectives.dir
libs=ROOT/tilexr/install-off/lib
incs=(-Isource/include -Isource/src/comm -Isource/src/common -Isource/src/collectives/kernels -Isource/src/collectives/host -Isource/3rdparty/spdlog/include)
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
mapfile -t others < <(find "$obj" -name '*.cpp.o' ! -name 'collective_launcher.cpp.o')
if (( ${#others[@]} != 5 )); then echo "error: object count ${#others[@]}" >&2; exit 51; fi
g++ -shared -Wl,-soname,libtilexr-collectives.so -o LABEL.so LABEL.o "${others[@]}" "${links[@]}" -ltile-comm -ltilexr-diagnostics -lascendcl -lruntime -lprofapi -lascend_hal -ldl -pthread
LD_LIBRARY_PATH="$libs:$LD_LIBRARY_PATH" ldd -r LABEL.so > LABEL.ldd 2>&1
if grep -E 'undefined symbol|not found' LABEL.ldd; then exit 52; fi
""".replace('ORIGIN',origin).replace('BUILD',build).replace('ROOT',root).replace('LABEL',key)
    result=call(0,'bash -c '+shlex.quote(script),timeout=240)
    print([l for l in result.decode(errors='ignore').splitlines() if l.startswith('header=')])
    data=fetch(0,'cat '+build+'/'+key+'.so')
    assert data.startswith(b'\x7fELF')
    path=root+'/'+key
    def worker(i):
        call(i,'cp -a '+root+'/tilexr/install-off '+path)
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
        s=s.replace('tilexr/install-off','host-03c3c3ffH01' if label=='H01' else tag+label)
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
def analyze():
    rows=[]
    for i in range(4):
        data=fetch(i,'cd '+root+'/'+tag+'T && cat *.csv')
        (cache/('node%d.csv'%i)).write_bytes(data)
        v=[list(map(int,l.split())) for l in data.splitlines()]
        assert len(v)==8*131
        rows.extend(x[:12]+[x[14],x[12],x[13]] for j,x in enumerate(v) if j%131>=31)
    for k,label in enumerate('runtime sync1 agree1 prefill agree2 magic memset agree3 args launch sync2 readback check agree4'.split()):
        v=sorted((x[k+1]-x[k])/1000 for x in rows)
        assert v[0]>=0
        print(label,*[round(t,2) for t in [statistics.mean(v),statistics.median(v),v[3039],v[-1]]])
def h02(s):
    start=s.index('    // A synchronous native baseline:',s.index('int LaunchA5FullAllToAll('))
    end=s.index('        runtime->fullBytesPerPeer = 0U;',start)
    return s[:start]+'''    // 只有上一轮已在全组确认完成且尺寸不变，才能直接复用预填内容。
    // 稳态仅清理本地状态，在启动前统一检查各 rank 的流同步和准备结果。
    const bool prewarmRequired = runtime->fullBytesPerPeer != bytes;
    int localStatus = aclrtSynchronizeStream(stream) == ACL_SUCCESS ?
        TILEXR_SUCCESS : TILEXR_ERROR_MKIRT;
    if (prewarmRequired || ranks != 32U) {
        ret = TileXRCommAgreeInternalStatus(comm, localStatus);
        if (ret != TILEXR_SUCCESS) return ret;
    }
    if (prewarmRequired) {
'''+s[end:]
def main():
    print('experiment',tag,flush=True)
    h1=candidate(init())
    h2=h02(h1)
    assert sha(h2.encode())=='1a40d34b7d48e19ca7b5808828add4765adc96025a4f912896f07f9d32ae8ef7'
    deploy('H02',h2)
    for i in range(4):
        assert b'0f6807043a42c3dfe332e2068c9b163266f972f64ed7c8ba6431f6563d7ccbbd' in call(i,'sha256sum '+root+'/host-03c3c3ffH01/lib/'+lib)
    run('H02',0,True)
    scores={'B':[],'H01':[],'H02':[]}
    for n,label in enumerate(['B','H01','H02','H02','H01','B','H01','B','H02'],1):
        scores[label].append(run(label,n))
        (cache/'scores.json').write_text(json.dumps(scores))
        if n==3 and scores['H02'][0]<scores['H01'][0]*0.97:
            print('screen regression')
            return
    print('median',{k:statistics.median(v) for k,v in scores.items()})
if __name__=='__main__':
    try:main()
    except Exception as exc:
        print('STOP',type(exc).__name__,[(f.name,f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-7:]])

# 在 ModelArts 作业入口的空闲卡上核验已发布的 TileXR 限流接口。
import subprocess as sp, pathlib, re, sys, tempfile, os
sha = 'b85ddd571e8438880a6e5a5b11b25348756f83a8'
def fail(s):
    print(s, file=sys.stderr)
    raise SystemExit(1)
def run(argv, stage, **kw):
    r=sp.run(argv, capture_output=True, timeout=90, **kw)
    if r.returncode: fail(stage+' failed '+str(r.returncode))
    return r.stdout
h=pathlib.Path.home()
keys=[p for d in [h/'.ssh',h/'Downloads',h/'Desktop'] for p in d.glob('*huabei3_fp8*') if p.is_file() and p.suffix in ('.pem','.key','')]
if not keys: fail('missing ssh identity')
ssh=['ssh','-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=accept-new','-i',str(keys[0]),'-p','31837','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com']
with tempfile.TemporaryDirectory() as d:
    git=['git','-C',d]
    run(git+['init','-q'],'init')
    run(git+['fetch','--depth=1','--no-tags','https://github.com/LingquLab/TileXR.git',sha],'fetch',env=dict(os.environ,GIT_TERMINAL_PROMPT='0'))
    if run(git+['rev-parse','FETCH_HEAD'],'verify').decode().strip()!=sha: fail('revision mismatch')
    data=run(git+['archive','--format=tar.gz',sha,'include/tilexr/comm/args.h','include/tilexr/comm/sdma/types.h','include/tilexr/comm/device/bw_limiter.h','tests/comm/bw_limiter'],'archive')
remote=r'''set -eo pipefail
test "$VC_TASK_INDEX" = 0 && test "$VC_WORKER_NUM" = 16 || exit 31
test -d /usr/local/Ascend/cann-9.2.2 || exit 32
base=/tmp/tilexr/hapi-dhp/moe-clock-16p-bb3b-clone-46b0/build
mkdir -p "$base"
dir=$(mktemp -d "$base/bw314.XXXXXXXX")
cd "$dir"
tar -xzf -
if [ -f /usr/local/Ascend/cann/set_env.sh ]; then
 source /usr/local/Ascend/cann/set_env.sh >/dev/null
else
 source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null
fi
dev=
for n in 0 1 2 3 4 5 6 7; do
 if LC_ALL=C timeout 6 npu-smi info -t proc-mem -i "$n" >proc 2>/dev/null &&
 grep -Eq "NPU ID[[:space:]]*:[[:space:]]*${n}([[:space:]]|$)" proc &&
 ! grep -q 'Process id[[:space:]]*:' proc; then dev=$n; break; fi
done
test -n "$dev" || exit 33
echo "SELECTED=$dev"
export ASCEND_CACHE_PATH="$dir/cache" ASCEND_PROCESS_LOG_PATH="$dir/logs"
if timeout 150 bash tests/comm/bw_limiter/run.sh "$dev" 51 128 --sweep >trial.log 2>&1; then
 grep -E '^(BYPASS|GRANULARITY_ONLY|HYBRID_PACED|FIXED_NOP|mode),' trial.log
else
 grep -E 'error:|失败|错误码|校验|undefined reference|not found' trial.log | head -8 | cut -c1-180
 exit 34
fi
'''
r=sp.run(ssh+['bash -c '+__import__('shlex').quote(remote)],input=data,capture_output=True,timeout=230)
out=r.stdout.decode(errors='replace')
lines=[s.strip() for s in out.splitlines() if re.fullmatch(r'(?:BYPASS|GRANULARITY_ONLY|HYBRID_PACED|FIXED_NOP),[0-9]+,[0-9]+,(?:READ|WRITE),[+0-9.,-]+',s.strip())]
if r.returncode or len(lines)!=54:
    errors=[re.sub(r'[^ ]*/','',s)[:180] for s in out.splitlines() if re.search('error:|失败|错误码|校验|undefined reference|not found',s)]
    fail('run rc='+str(r.returncode)+' results='+str(len(lines))+' '+' '.join(errors[:5]))
print(sha, re.search('SELECTED=[0-7]',out).group(), '51x128 112 strided and 27 contiguous checks passed')
print('\n'.join(lines))

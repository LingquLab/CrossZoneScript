from connection import jump
from prepare import work
worker = r"""source /opt/pr3/runtime.env.sh >/dev/null 2>&1 || :
set +u
set -e
export LD_PRELOAD=$("$CXX" -print-file-name=libstdc++.so.6)
test -f "$LD_PRELOAD"
cd /run/pr3-out/ep64-4386490d/"$1"/src
out=$(dirname "$PWD")/results
export HOME=$(dirname "$PWD")/home DG_JIT_CACHE_DIR=$(dirname "$PWD")/jit
export ASCEND_PROCESS_LOG_PATH=$HOME/log PYTHONPATH=$PWD:$PWD/tests OMP_NUM_THREADS=1
export WORLD_SIZE=8 MASTER_ADDR=7.248.102.57 MASTER_PORT=$3 RANK=$2
export TILEXR_UDMA_ROOTINFO_PATH=/etc/hccl_rootinfo.json
mkdir -p "$HOME/log" "$out" "$DG_JIT_CACHE_DIR"
python3 -c 'import deep_gemm._C as c,os;assert c.__file__.startswith(os.getcwd()+"/");print("verified",c.__file__,flush=True)'
bs=$(echo "$1"|cut -d- -f2)
cap=256
sdk=/opt/pr3/TileXR
source_dir=$sdk/source
install_dir=$sdk/install
if test "$bs" -ge 512; then
cap=$bs
sdk=/run/pr3-ep32-build/dispatch-sized-11e3d086e1ba
source_dir=$sdk/sdk-source
install_dir=$sdk/sdk-install
sed -i 's/TileXRCommInitRankWithSharedQpDomain.argtypes = \[/TileXRCommInitRankWithSharedQpDomainSize.argtypes = [ct.c_int, /;s/TileXRCommInitRankWithSharedQpDomain(domain, group.size()/TileXRCommInitRankWithSharedQpDomainSize(domain, 2600, group.size()/' tests/megamoe_tilexr_dispatch.py
grep -q 'SharedQpDomainSize(domain, 2600' tests/megamoe_tilexr_dispatch.py
fi
exec python3 -u tests/test_mega_moe.py --comm-backend tilexr --num-processes 8 \
 --tilexr-source "$source_dir" --tilexr-install "$install_dir" \
 --hidden 5120 --intermediate-hidden 2304 --num-experts 384 --num-topk 6 \
 --num-shared-experts 1 --activation-clamp 10 --routing balanced --low-latency 1 \
 --out-dtype bfloat16 --tilexr-rounds 3 --clock-align 1 --clock-align-lead-us 200000 --align-mode at-first \
 --skip-baseline --skip-prof --op-mode full --combine-policy mte --dispatch-urma-write \
 --num-tokens "$bs" --num-max-tokens-per-rank "$cap" \
 --tilexr-domain 40 --samples-dir "$out" --measure-timer --dispatch-phase-dir "$out/phase"
"""
script = r"""
set -u
ssh -nT -o BatchMode=yes root@7.248.102.57 'runc --root /run/pr3-portable-state exec deepep-tilexr-pr3 bash -c "nm -D /run/pr3-ep32-build/dispatch-sized-11e3d086e1ba/sdk-install/lib64/libtile-comm.so | grep TileXRCommInitRankWithShared; grep -n SharedQpDomain /run/pr3-ep32-build/dispatch-sized-11e3d086e1ba/test-source/tests/megamoe_tilexr_dispatch.py | head -4"'
fanout(){
 local pids=() failed=0
 for n in {57..64}; do
 (
 ssh -T -o BatchMode=yes -o ConnectTimeout=10 root@7.248.102.$n "bash -s -- $1 $n $tag $id $hash $port" <<'NODE'
set -eo pipefail
umask 077
phase=$1; n=$2; tag=$3; id=$4; hash=$5; port=$6
w=WORK
p=/run/deepep-tilexr-pr3/out/ep64-4386490d/$tag
dest=$w/$tag/node$n
run(){ runc --root /run/pr3-portable-state exec deepep-tilexr-pr3 "$@" </dev/null; }
case "$phase" in
stage)
 mkdir -p "$p/src" "$w/$tag"
 mkdir "$dest"
 echo "$hash  $w/$id-built.tar.gz" | sha256sum -c - >/dev/null
 tar xzf "$w/$id-built.tar.gz" -C "$p/src"
 cat > "$p/worker.sh" <<'WORKER'
WORKER_COMMAND
WORKER
 run bash -c "test -r /run/pr3-out/ep64-4386490d/$tag/worker.sh && test -r /etc/hccl_rootinfo.json && test -e /opt/pr3/TileXR/install/lib64/libtile-comm.so"
 ;;
idle)
 test "$(ls /dev/davinci[0-7] | wc -l)" = 8
 timeout 12 npu-smi info | awk '/Process id/{p=1} p && /^\|[[:space:]]*[0-9]/ {n++} END{if(!p || n>0){print "node","'"$n"'","table",p+0,"busy",n+0;exit 1}}'
 ;;
launch)
 rc=0
 run timeout -k 20 900 bash /run/pr3-out/ep64-4386490d/$tag/worker.sh "$tag" "$((n-57))" "$port" >"$p/out.log" 2>&1 || rc=$?
 echo "$rc" > "$dest/rc"
 cp "$p/out.log" "$dest/"
 if test -d "$p/results"; then cp -r "$p/results" "$dest/"; fi
 echo "$tag node$n rc=$rc"
 if test "$rc" != 0 && test "$n" = 57; then
 grep -Ei 'error:|fatal:|failed:|not found|No such file|assertion|undefined symbol' "$p/out.log" | cut -c1-190 | head -2 || :
 fi
 exit "$rc"
 ;;
esac
NODE
 ) &
 pids+=($!)
 done
 for pid in "${pids[@]}"; do wait "$pid" || failed=1; done
 return "$failed"
}
port=29701
for bs in 64 128 256 512 1024; do
for pair in fd2f546:21e2ba8c07512c404440267aaa705222f0dcfe4a3998544457a89894e1513756 6bc6452:ea0f30831679ee0d545c097b6c694ca249d37dade8f0bbe0cc8437c890e7c356; do
 id=${pair%:*}; hash=${pair#*:}
 if [[ "$bs" = 1024 || "$bs" = 64 ]] && test "$id" = 6bc6452; then continue; fi
 tag=c105-$bs-$id
 port=$((port+2))
 if ! fanout stage; then echo "$tag stage_failed"; continue; fi
 ready=0
 deadline=$((SECONDS+7200))
 while (( SECONDS < deadline && SECONDS < 14400 )); do
 if fanout idle >/dev/null; then ready=$((ready+1)); else ready=0; fi
 if test "$ready" = 2; then break; fi
 if test $ready -ge 1; then sleep 5; else sleep 10; fi
 done
 if test "$ready" != 2; then echo "$tag busy_or_unknown"; break 2; fi
 if fanout launch; then echo "$tag all_workers_ok"; else echo "$tag workers_failed"; fi
 sleep 4
 if fanout idle; then echo "$tag idle_after"; else echo "$tag not_idle_after"; fi
done
done
""".replace('WORKER_COMMAND',worker).replace('WORK\n',work+'\n')
script += r"""
ssh -T -o BatchMode=yes root@7.248.102.57 'cd WORK && python3 -' <<'PY'
from pathlib import Path
import json, math, statistics
hashes={}
for d in sorted(Path('.').glob('c105-*')):
    files=list(d.glob('node*/results/rank*_tilexr_dispatch.json'))
    print(d.name,len(files),'ranks')
    if len(files)!=64: continue
    groups={}
    for f in files:
        for r in json.loads(f.read_text()):
            bs=r['tokens_per_rank']
            rank=r['rank']
            assert r['world_size']==64 and r['cleanup_completed'] and r['dispatch']=='tilexr-udma-write'
            assert all(r[k]=='PASS' for k in ('finite_output','repeated_output','expert_counts'))
            assert r['combine']=='mte'
            m=r['measurement']
            assert m['clock_align'] and r['clock_align'] and r['clock_alignment'] and not m['timer'] and m['warmups']==10 and len(m['samples'])==30
            assert rank not in groups.setdefault(bs,{})
            groups[bs][rank]=r
    for bs,g in sorted(groups.items()):
        assert set(g)==set(range(64))
        times=[]
        for i in range(30):
            samples=[r['measurement']['samples'][i] for r in g.values()]
            assert all(math.isfinite(s['duration_us']) and s['duration_us']>0 and s['iteration']==i+1 for s in samples)
            times.append(max(s['duration_us'] for s in samples))
        keys=[g[i]['output_sha256'] for i in range(64)]
        print(d.name,'clock_align=1',len(g[0]['clock_alignment']),bs,'min/p50/p95/max',*[round(x,3) for x in (min(times),statistics.median(times),sorted(times)[27]*0.45+sorted(times)[28]*0.55,max(times))],
              'dropped',sum(r['phase_trace']['dropped'] for r in g.values()),
              'new_events_ranks',sum(set((62,63,64))<=set(r['phase_trace']['events']) for r in g.values()),
              'hash_diff',sum(x!=y for x,y in zip(keys,hashes.setdefault(bs,keys))))

PY
""".replace('WORK',work)
raise SystemExit(jump(script,15700))


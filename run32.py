from link32 import jump,prefix
from pathlib import Path
import secrets
tag='mte32-'+secrets.token_hex(4)
code=r'''
set -e
source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null
export PATH=/usr/local/python3.12.13/bin:$PATH
repo=$(echo /share/deepep-test-r207-*/workspace/urma-packet-probe-92a5508)
export PYTHONPATH=$repo:$PYTHONPATH PYTHONDONTWRITEBYTECODE=1
d=/dev/shm/TAG
mkdir -p "$d/tests"
cd "$d"
ln -s "$repo/deep_gemm" deep_gemm
export TMPDIR=$d ASCEND_PROCESS_LOG_PATH=$d/log DG_JIT_CACHE_DIR=$d/cache
cd tests
FILES
python3 -c 'import mte_order as m; m.build(m.Path.cwd())' >compile.log 2>&1 || { head -22 compile.log; exit 2; }
echo compiled
export MTE_BINARY=$PWD/probe.o HCCL_SOCKET_IFNAME==bond0.700 HCCL_HOST_SOCKET_PORT_RANGE=auto GLOO_SOCKET_IFNAME=bond0.700 ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7 OMP_NUM_THREADS=1
rc=0
timeout -k 12 170 python3 -m torch.distributed.run --nnodes 4 --nproc-per-node 8 --node-rank "$1" --master-addr "$2" --master-port PORT mte_order.py --lanes 16 --rounds 512 --modes C1 FAN1 FAN8 FAN16 >run.log 2>&1 || rc=$?
echo status=$rc
grep -E 'incomplete|bad_rows=[1-9]|Error:|Exception:|failed with' run.log |head -3|cut -c1-290
grep -oE '(C1|FAN[0-9]+) pair=[0-9]+->[0-9]+ samples=[0-9]+ bad_rows=[0-9]+' run.log | awk '/pair=.*samples=.*bad_rows=/{n[$1]++;split($3,a,"=");s[$1]+=a[2];split($4,b,"=");bad[$1]+=b[2]}END{for(m in n)print m,n[m],s[m],bad[m]}'
exit $rc
'''
files=''
for f in ['mte_order.asc','mte_order.py']:
    files+="cat >"+f+" <<'SRC'\n"+Path(__file__).with_name(f).read_text()+"\nSRC\n"
code=code.replace('FILES',files).replace('TAG',tag).replace('PORT mte_order',str(29000+secrets.randbelow(800))+' mte_order')
jump(prefix+r'''
echo TAG
for k in 1 2; do
for i in 65 66 67 68; do
n=$(node $i "npu-smi info|grep -c 'No running'" </dev/null || true)
[[ "$n" == 8 ]] || { echo busy $i "$n"; exit 0; }
done
sleep 2
done
pids=()
for i in 65 66 67 68; do
(
rc=0
out=$(node $i docker exec -i megamoe_hzy_p257 bash -s -- $((i-65)) "$base.65" 2>&1 <<'BODY'
CODE
BODY
) || rc=$?
printf 'node%s rc=%s\n%s\n' "$i" "$rc" "$(echo "$out"|grep -v 'Authorized users'|head -c 1350)"
exit $rc
) &
pids+=($!)
done
rc=0
for p in "${pids[@]}"; do wait "$p" || rc=1; done
exit $rc
'''.replace('TAG',tag).replace('CODE',code),240)

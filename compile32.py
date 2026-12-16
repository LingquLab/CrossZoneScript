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
'''
files=''
for f in ['mte_order.asc','mte_order.py']:
    files+="cat >"+f+" <<'SRC'\n"+Path(__file__).with_name(f).read_text()+"\nSRC\n"
code=code.replace('FILES',files).replace('TAG',tag).replace('PORT mte_order',str(29000+secrets.randbelow(800))+' mte_order')
jump(prefix+r'''
echo TAG
pids=()
for i in 65; do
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
'''.replace('TAG',tag).replace('CODE',code),70)

from connection import jump
from prepare import work
code=r"""
ssh -T -o BatchMode=yes root@7.248.102.57 'bash -s' <<'NODE'
exec 2>&1
set -eo pipefail
trap 'echo build_script_error_line=$LINENO' ERR
umask 077
w=WORK
h=/run/deepep-tilexr-pr3/out/ep64-4386490d
mkdir -p "$h"
df -h "$h" | awk 'NR==2{print "free",$4}'
run(){ runc --root /run/pr3-portable-state exec deepep-tilexr-pr3 "$@" </dev/null; }
run bash -c 'for d in /opt/pr3/TileXR /run/pr3-ep32-build/dispatch-sized-*; do echo "$d"; ls -1 "$d" | head -15; find "$d" -name libtile-comm.so -o -path "*/tilexr/comm/types.h" | head -10; grep -h "COMM_BUFFER_SIZE =" "$d"/*/include/tilexr/comm/types.h; done'
cat > "$h/sizes.py" <<'PY'
import deep_gemm._C as c
kw={'fast_wqe': True} if getattr(c,'_tilexr_fast_wqe_version',0) else {}
for bs in [32,64,128,256,512,1024]:
 print(bs,c.get_symm_buffer_size_for_mega_moe(64,384,bs,6,5120,2304,'fp8xfp4','swiglu',1,0,True,**kw)[0])
PY
for id in 6bc6452 fd2f546; do
echo "$id"
run bash -c 'cd /run/pr3-out/ep64-4386490d/$1; source ../env.sh; export HOME=$PWD/home PYTHONPATH=$PWD; python3 ../sizes.py' bash "$id" || :
done
NODE
"""
raise SystemExit(jump(code.replace('WORK',work),120))

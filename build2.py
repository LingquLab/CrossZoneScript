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
run bash -c 'g++ --version | head -1; ls -1 /opt/pr3; ls -1 /run/pr3-topology | head; echo cann=$ASCEND_HOME_PATH; command -v ninja; find /opt/pr3 -name libtile-comm.so | head' 2>/dev/null || :
for sha in 6bc6452d6f17374bff24a7558ff3b89c1beeefd5 fd2f5464e3a54dc46d51148019290728f1142bbe; do
 id=$(echo "$sha"|cut -c1-7)
 if test -s "$w/$id-built.tar.gz"; then echo "$id existing"; sha256sum "$w/$id-built.tar.gz"; continue; fi
 if test -e "$w/$id-build.log"; then echo "$id previous"; grep -Ei 'import_ok|error:|not found|no such file' "$w/$id-build.log" | head -6 || :; continue; fi
 echo "$id preparing"
 mkdir -p "$h/$id"
 tar xzf "$w/$sha.tar.gz" -C "$h/$id"
 for dep in deep-jit magic_enum; do mkdir -p "$h/$id/third-party/$dep"; cp -rL "$w/../fast-wqe-v2-sgl-07fc93a/third-party/$dep/include" "$h/$id/third-party/$dep/"; done
 cat >"$h/$id/build.sh" <<'BUILD'
set -e
cd /run/pr3-out/ep64-4386490d/"$1"
export HOME=$PWD/home ASCEND_PROCESS_LOG_PATH=$PWD/home/log DG_USE_LOCAL_VERSION=0 MAX_JOBS=3 PYTHONPATH=$PWD
mkdir -p "$ASCEND_PROCESS_LOG_PATH"
if ! test -e "$ASCEND_HOME_PATH/include/aclnnop/aclnn_gemm_syrk.h"; then
 sed -i '/aclnn_gemm_syrk.h/d; /^static void batched_syrk(/,/^}/d; /m.def("batched_syrk"/d' csrc/apis/aclnn.hpp
 sed -i 's/batched_syrk, batched_symm/batched_symm/' deep_gemm/__init__.py
 echo compat_syrk_disabled
fi
python3 setup.py build_ext --inplace
python3 -c 'import deep_gemm,deep_gemm._C as c;assert c.__file__.startswith("/run/pr3-out/ep64-4386490d/");print("import_ok",c.__file__,getattr(c,"_tilexr_fast_wqe_version",0))'
BUILD
 log=$w/$id-build.log
 if run timeout 550 bash /run/pr3-out/ep64-4386490d/$id/build.sh "$id" >"$log" 2>&1; then
   tar czf "$w/$id-built.tar.gz" --exclude=build --exclude=home -C "$h/$id" .
   echo "$id build_ok"; sha256sum "$w/$id-built.tar.gz"
 else echo "$id build_rc=$?"; fi
 grep -Ei 'compat_syrk_disabled|import_ok|error:|fatal:|not found|No such file|not installed|not a directory|permission denied' "$log" | head -7 | cut -c1-200 || :
done
NODE
"""
raise SystemExit(jump(code.replace('WORK',work),1200))

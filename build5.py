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
ls -d "$w"/../*gcc* "$w"/../*compat* "$w"/../*fmt* 2>/dev/null || :
cat > "$h/toolchain.sh" <<'TOOL'
cd /run/pr3-out/ep64-4386490d
export HOME=$PWD/home
mkdir -p "$HOME"
source /opt/pr3/runtime.env.sh >/dev/null 2>&1 || :
set +u
set +e
echo runtime_cxx="$CXX" path=$(command -v g++)
find /opt /usr/local /usr/include /run/pr3-ep32-build -name format -o -name 'g++*' -o -name 'fmt' 2>/dev/null | head -25
printf '#include <format>\nextern "C" int test_fmt(){return std::format("{}",42)!="42";}\n' > format.cpp
lib=$("$CXX" -print-file-name=libstdc++.so.6)
echo lib="$lib"
if ! test -f "$lib"; then lib=$(find "$ASCEND_HOME_PATH/tools/hcc" -name 'libstdc++.so.6.*' -type f | head -1); fi
export LD_PRELOAD="$lib"
for cc in "$CXX" g++ /opt/*/bin/g++ /usr/local/*/bin/g++ /usr/bin/g++-1[345] /opt/pr3/*/bin/g++; do
 command -v "$cc" >/dev/null || continue
 if "$cc" -std=c++20 -shared -fPIC format.cpp -o fmt-test.so 2>fmt.log && python3 -c 'import ctypes;assert ctypes.CDLL("./fmt-test.so").test_fmt()==0'; then
 echo compiler_ok "$cc"
 printf 'source /opt/pr3/runtime.env.sh >/dev/null 2>&1 || :\nset +u\nexport CXX=%q\nexport LD_PRELOAD=%q\n' "$cc" "$lib" > env.sh
 exit 0
 fi
done
head -2 fmt.log; ldd fmt-test.so | head -8
exit 1
TOOL
if ! run bash /run/pr3-out/ep64-4386490d/toolchain.sh; then echo compiler_unavailable; exit 0; fi
for id in 6bc6452 fd2f546; do
 sed -i '2i source /run/pr3-out/ep64-4386490d/env.sh; set -e' "$h/$id/build.sh"
 log=$w/$id-build5.log
 if run timeout 550 bash /run/pr3-out/ep64-4386490d/$id/build.sh "$id" >"$log" 2>&1; then
   tar czf "$w/$id-built.tar.gz" --exclude=build --exclude=home -C "$h/$id" .
   echo "$id build_ok"; sha256sum "$w/$id-built.tar.gz"
 else echo "$id build_rc=$?"; fi
 grep -Ei 'compat_syrk_disabled|import_ok|error:|fatal:|not found|No such file|not installed|not a directory|permission denied' "$log" | head -7 | cut -c1-200 || :
done
NODE
"""
raise SystemExit(jump(code.replace('WORK',work),1200))

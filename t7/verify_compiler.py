from connection import inputs, connect, execute
PROBE=r"""
set -eo pipefail
dir=$(mktemp -d /var/tmp/tilexr-compiler-check.XXXXXXXX)
cd "$dir"
for f in /usr/local/Ascend/cann-9.2.0/set_env.sh /usr/local/Ascend/cann/set_env.sh /usr/local/Ascend/ascend-toolkit/set_env.sh; do
 if test -r "$f"; then . "$f" >/dev/null 2>&1 || true; break; fi
done
printf 'T7 probe_dir %s\n' "$dir"
printf '%s\n' '#include <acl/acl.h>' '#include <cstdio>' 'int main(){int a=0,b=0,c=0; auto rc=aclGetVersion(&a,&b,&c); std::printf("T7 ACL %d.%d.%d rc=%d\n",a,b,c,int(rc)); return int(rc!=0);}' > probe.cpp
arch=$(uname -m)
if g++ -std=c++14 probe.cpp -I"$ASCEND_HOME_PATH/$arch-linux/include" -L"$ASCEND_HOME_PATH/$arch-linux/lib64" -Wl,-rpath,"$ASCEND_HOME_PATH/$arch-linux/lib64" -lascendcl -o probe > compile.log 2>&1 && ./probe; then
 printf 'T7 host_compile_link_run pass\n'
else
 printf 'T7 host_compile_link_run failed\n'; grep -Ei 'error|undefined|cannot' compile.log | head -3 | cut -c1-230 | sed 's/^/T7 /' || true
fi
for exe in "$dir"/../tilexr-t7-host-9e2917e9-0f0d98c0fb/tools/cmake/bin/cmake /usr/bin/cmake /usr/local/bin/cmake /opt/cmake*/bin/cmake; do
 if test -x "$exe"; then "$exe" --version | head -1 | sed 's/^/T7 host /'; break; fi
done
if command -v docker >/dev/null; then
 docker exec deepep_test sh -lc 'v=$(command -v cmake); test -n "$v" && printf "T7 container_cmake %s\n" "$(readlink -f "$v")" && cmake --version | head -1 | sed "s/^/T7 /"; command -v g++ | sed "s/^/T7 container_cxx /"; ls -d /usr/local/Ascend/cann* 2>/dev/null | head -5 | sed "s/^/T7 container_cann /"' || true
fi
base=/var/tmp/tilexr-t7-host-9e2917e9-0f0d98c0fb
if test -s "$base/build.log"; then tail -3 "$base/build.log" | cut -c1-220 | sed 's/^/T7 build /'; fi
"""
if __name__ == "__main__":
    args,nodes=inputs()
    with connect(args) as jump:
        print("\n".join(execute(jump,nodes[0],["bash","-s"],data=PROBE.encode(),timeout=35)))

"""Build the pinned T7 profiling binary on the leader while the NPUs are occupied."""
import concurrent.futures
import os
from pathlib import Path
import subprocess
from connection import inputs, connect, execute
from verify_compiler import PROBE

REV = "074f32cdf932b336bfe7b3f47dc0f771d5d63f90"
BASE = "/var/tmp/tilexr-t7-host-9e2917e9-" + REV[:10]
ROOT = Path.cwd() / ("t7-host-source-" + REV[:10])
ROOT.mkdir(exist_ok=True)
trees = [
    ("TileXR","https://github.com/LingquLab/TileXR.git",REV,"",
     ["CMakeLists.txt","cmake","include","src","tests","tools","scripts","examples/profiling","3rdparty/README.md"]),
    ("spdlog","https://github.com/gabime/spdlog.git","d5275e3343c4dca4feb9fa772199181509f2a657","3rdparty/spdlog/",[]),
    ("picojson","https://github.com/kazuho/picojson.git","25fc213cca61ea22b3c2e4db8def9927562ba5f7","3rdparty/picojson/",[]),
]

def pack(item):
    name,url,sha,prefix,paths = item
    prior = Path.cwd() / "t7-host-source-0f0d98c0fb"
    if name != "TileXR" and (prior/(name+".tar.gz")).is_file():
        if subprocess.run(["git","-C",str(prior/name),"cat-file","-e",sha+"^{commit}"],capture_output=True).returncode == 0:
            return prior/(name+".tar.gz")
    repo = ROOT/name
    repo.mkdir(exist_ok=True)
    cli = ["git","-C",str(repo)]
    def git(*opts):
        p = subprocess.run(cli+list(opts),stdout=subprocess.PIPE,stderr=subprocess.PIPE,
            env=dict(os.environ,GIT_TERMINAL_PROMPT="0"),timeout=160)
        if p.returncode:
            raise RuntimeError(f"git {opts[0]} failed for {name} ({p.returncode})")
        return p.stdout.decode("ascii", "replace").strip()
    git("init","--bare","--quiet")
    if subprocess.run(cli+["cat-file","-e",sha+"^{commit}"],capture_output=True).returncode:
        git(*(["-c","http.sslVerify=false"] if name!="TileXR" else []),"fetch","--quiet","--no-tags","--depth=1",url,sha)
    if git("rev-parse",sha+"^{commit}")!=sha:
        raise RuntimeError("unexpected commit for "+name)
    output=ROOT/(name+".tar.gz")
    git("archive","--format=tar.gz","--prefix="+prefix,"-o",str(output),sha, *paths)
    return output

BUILD = r"""
set -eo pipefail
base=$1
cd "$base"
for f in /usr/local/Ascend/cann/set_env.sh /usr/local/Ascend/cann-9.2.0/set_env.sh /usr/local/Ascend/ascend-toolkit/set_env.sh /usr/local/Ascend/ascend-toolkit/latest/set_env.sh; do
    if test -r "$f"; then source "$f" >/dev/null 2>&1 || true; break; fi
done
export PATH="$base/tools/cmake/bin:$PATH"
if ! command -v cmake >/dev/null; then printf 'T7 missing cmake on host\n'; exit 3; fi
if ! command -v c++ >/dev/null && ! command -v g++ >/dev/null && ! command -v clang++ >/dev/null; then
    for compiler in "$ASCEND_HOME_PATH"/compiler/ccec_compiler/bin/bisheng "$ASCEND_HOME_PATH"/bin/bisheng; do
        if test -x "$compiler"; then export CXX="$compiler"; break; fi
    done
fi
printf 'T7 build_env arch=%s cann=%s\n' "$(uname -m)" "$ASCEND_HOME_PATH"
record_error() {
    rc=$?
    if test "$rc" != 0; then
        printf 'T7 build failed rc=%s log=%s/build.log\n' "$rc" "$base"
        grep -im6 -E 'fatal error|CMake Error|error:|not found|undefined reference|no such file' build.log | cut -c1-260 | sed 's/^/T7 /' || true
    fi
}
trap record_error EXIT
cmake -S src -B build -DCMAKE_BUILD_TYPE=Release -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_EP=OFF -DBUILD_TESTING=ON -DTILEXR_BUILD_EP_COMBINE_HT=ON -DTILEXR_ENABLE_PROFILING:BOOL=ON -DTILEXR_EP_COMBINE_HT_SIM_SEND=OFF -DTILEXR_EP_COMBINE_HT_SST_FP32=OFF > build.log 2>&1
cmake --build build --target tilexr_combine_ht_test -j6 >> build.log 2>&1
binary=build/src/moonep/combine_ht/tilexr_combine_ht_test
test -x "$binary"
grep -q '^TILEXR_ENABLE_PROFILING:BOOL=ON' build/CMakeCache.txt
ldd "$binary" > build/linked-libraries.log
if grep -q 'not found' build/linked-libraries.log; then
    grep 'not found' build/linked-libraries.log | head -4 | sed 's/^/T7 missing library /'
    exit 6
fi
"$binary" --mode host >> build.log 2>&1
printf 'T7 executable host-contract pass\n'
printf 'T7 binary %s/%s\n' "$base" "$binary"
printf 'T7 sha256 %s\n' "$(sha256sum "$binary" | cut -d' ' -f1)"
printf 'T7 build-complete\n'
"""

BORROW_CMAKE = r"""
set -e
base=$1
if command -v cmake >/dev/null; then echo 'T7 host CMake ready'; exit 0; fi
if test -x "$base/tools/cmake/bin/cmake" && "$base/tools/cmake/bin/cmake" --version >/dev/null; then
    echo 'T7 task CMake ready'; exit 0
fi
src=$(docker exec deepep_test sh -lc 'readlink -f "$(command -v cmake)"')
version=$(docker exec deepep_test "$src" --version | awk 'NR==1{split($3,v,"."); print v[1]"."v[2]}')
share=$(printf '%s\n' 'message("${CMAKE_ROOT}")' | docker exec -i deepep_test sh -c 'f=$(mktemp); cat > "$f"; "$1" -P "$f" 2>&1; rc=$?; rm -f "$f"; exit "$rc"' sh "$src")
test -n "$version" && test -n "$share"
mkdir -p "$base/tools/cmake/bin" "$base/tools/cmake/share/cmake-$version"
docker cp -L "deepep_test:$src" "$base/tools/cmake/bin/cmake"
docker cp -L "deepep_test:$share/." "$base/tools/cmake/share/cmake-$version/"
"$base/tools/cmake/bin/cmake" --version | head -1 | sed 's/^/T7 copied /'
test -x "$base/tools/cmake/bin/cmake" && "$base/tools/cmake/bin/cmake" --version >/dev/null
"""

def main():
    args,nodes=inputs()
    with connect(args) as jump:
        leader=nodes[0]
        info=execute(jump,leader,["bash","-s"],data=PROBE.encode(),timeout=40)
        for line in info: print(line,flush=True)
        execute(jump,leader,["mkdir","-p",BASE+"/src"])
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            archives=list(pool.map(pack,trees))
        for file in archives:
            execute(jump,leader,["tar","-xzf","-","-C",BASE+"/src"],archive=file,timeout=100)
        host_cmd=["timeout","1100","bash","-s","--",BASE]
        try:
            execute(jump,leader,["bash","-s","--",BASE],data=BORROW_CMAKE.encode(),timeout=90)
            evidence=execute(jump,leader,host_cmd,data=BUILD.encode(),timeout=1150)
            build_location="host"
        except RuntimeError as error:
            print("Host build attempt:",str(error)[:1000],flush=True)
            execute(jump,leader,["docker","exec","deepep_test","mkdir","-p",BASE+"/src"])
            execute(jump,leader,["docker","cp",BASE+"/src/.","deepep_test:"+BASE+"/src/"],timeout=180)
            evidence=execute(jump,leader,["docker","exec","-i","deepep_test",*host_cmd],data=BUILD.encode(),timeout=1150)
            copy='set -e; cd "$1"; if test -d build; then mv build "host-build-attempt-$(date +%s)"; fi; mkdir build; docker cp "deepep_test:$1/build/." build/'
            execute(jump,leader,["bash","-c",copy,"t7",BASE],timeout=180)
            build_location="deepep_test"
        print("Build location:",build_location,flush=True)
        print("\n".join(evidence),flush=True)
        execute(jump,leader,["bash","-c",'set -e; cd "$1"; test -x build/src/moonep/combine_ht/tilexr_combine_ht_test; printf "%s %s\n" "$2" "$3" > build.ok',"t7",BASE,REV,build_location])

if __name__=="__main__":
    main()

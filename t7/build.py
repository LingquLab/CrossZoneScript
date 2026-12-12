"""Build the pinned T7 profiling binary on the leader while the NPUs are occupied."""
import concurrent.futures
import os
from pathlib import Path
import subprocess
from connection import inputs, connect, execute

REV = "0f0d98c0fbf68461652e9e4f8caae5ad3377c19c"
BASE = "/var/tmp/tilexr-t7-9e2917e9-" + REV[:10]
ROOT = Path.cwd() / ("t7-source-" + REV[:10])
ROOT.mkdir(exist_ok=True)
trees = [
    ("TileXR","https://github.com/LingquLab/TileXR.git",REV,"",
     ["CMakeLists.txt","cmake","include","src","tests","tools","scripts","examples/profiling","3rdparty/README.md"]),
    ("spdlog","https://github.com/gabime/spdlog.git","d5275e3343c4dca4feb9fa772199181509f2a657","3rdparty/spdlog/",[]),
    ("picojson","https://github.com/kazuho/picojson.git","25fc213cca61ea22b3c2e4db8def9927562ba5f7","3rdparty/picojson/",[]),
]

def pack(item):
    name,url,sha,prefix,paths = item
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

INSPECT = r"""
for tool in mpirun mpicc cmake python3 git msprof; do
    p=$(command -v "$tool") && printf 'T7 tool %s %s\n' "$tool" "$p"
done
for p in /usr/local/Ascend/*/set_env.sh /usr/local/Ascend/set_env.sh; do test ! -f "$p" || printf 'T7 cann %s\n' "$p"; done
for p in /shared /workspace /mnt/share /data /home/work; do
    if test -d "$p"; then printf 'T7 workspace %s ' "$p"; findmnt -T "$p" -n -o FSTYPE,TARGET | head -1; fi
done
findmnt -rn -t nfs,nfs4,lustre,ceph,beegfs,fuse.dpc,fuse.dpcfs -o TARGET,FSTYPE | head -15 | sed 's/^/T7 shared_mount /'
if command -v sshd >/dev/null; then sshd -T 2>/dev/null | awk '$1=="port"{print "T7 container_sshd_port",$2}'; fi
if test -r /usr/local/Ascend/driver/version.info; then grep -m1 '^Version=' /usr/local/Ascend/driver/version.info | sed 's/^/T7 driver /'; fi
df -Pm /var/tmp | awk 'NR==2{print "T7 scratch_free_MiB",$4}'
"""
BUILD = r"""
set -eo pipefail
base=$1
cd "$base"
for f in /usr/local/Ascend/cann/set_env.sh /usr/local/Ascend/cann-9.2.0/set_env.sh /usr/local/Ascend/ascend-toolkit/set_env.sh /usr/local/Ascend/ascend-toolkit/latest/set_env.sh; do
    if test -r "$f"; then source "$f" >/dev/null 2>&1 || true; break; fi
done
if ! command -v cmake >/dev/null; then printf 'T7 missing cmake in deepep_test\n'; exit 3; fi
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
printf 'T7 binary %s/%s\n' "$base" "$binary"
printf 'T7 sha256 %s\n' "$(sha256sum "$binary" | cut -d' ' -f1)"
printf 'T7 build-complete\n'
"""

def main():
    args,nodes=inputs()
    with connect(args) as jump:
        leader=nodes[0]
        info=execute(jump,leader,["bash","-lc",INSPECT])
        for line in info: print(line,flush=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            archives=list(pool.map(pack,trees))
        execute(jump,leader,["mkdir","-p",BASE+"/src"])
        for file in archives:
            execute(jump,leader,["tar","-xzf","-","-C",BASE+"/src"],archive=file,timeout=100)
        for line in execute(jump,leader,["timeout","1100","bash","-s","--",BASE],data=BUILD.encode(),timeout=1150):
            print(line,flush=True)

if __name__=="__main__":
    main()

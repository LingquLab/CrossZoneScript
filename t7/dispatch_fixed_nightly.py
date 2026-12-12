"""Build the pinned fixed benchmark and validate the timeout recovery and nightly separately."""
import hashlib
import json
from pathlib import Path
import shlex
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

REV = "df20b3b2223e58b50d7fbedf770e290b726dd3aa"
BASE = "/var/tmp/tilexr-dispatch-9e2917e9-8d90bdcbc22a"
OUT = "candidate-" + REV[:12]
PHASES = [("clock-control", 1), ("mem_split", 96), ("ratio_bs32_128", 378), ("pure_bs256_1024", 54)]

BUILD = r'''
set -eo pipefail
cd "$1"
prior=$2
test "$(cat "$prior/build.ok")" = 8d90bdcbc22a820deadccec80914555d83c454c1
source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null
if ! command -v cmake >/dev/null; then
    for cm in /var/tmp/tilexr-t7-cann92-build-9e2917e9-*/tools/cmake/bin/cmake; do
        if test -x "$cm"; then export PATH="$(dirname "$cm"):$PATH"; break; fi
    done
fi
trap 'rc=$?; echo "T7 build exit $rc"; if test -f build.log; then grep -im3 -E "error:|CMake Error|undefined reference" build.log | cut -c1-190 | sed "s/^/T7 /" || true; fi; exit "$rc"' ERR
cmake -S src/tools/urma_coalesce_bench -B build -DCMAKE_BUILD_TYPE=Release \
    -DASCEND_HOME_PATH="$ASCEND_HOME_PATH" -DTILEXR_INSTALL="$prior/install" >build.log 2>&1
cmake --build build --target urma_bench --parallel 8 >>build.log 2>&1
mkdir -p payload/build payload/control
cp build/urma_bench payload/build/
cp "$prior/build/urma_sgl/urma_coalesce_kernel.o" payload/build/
echo 'f04ddbaaa9044eed7a803ca6d550f1ac8ddc0548b54347a87d859b99e104cad7  payload/build/urma_coalesce_kernel.o' | sha256sum -c - >/dev/null
cp src/tools/urma_coalesce_bench/{run.py,run_dispatch_nightly.py} payload/
cat > once.cpp <<'EOF'
#include <tilexr/comm/types.h>
#include <tilexr/diagnostics/straggler.h>
extern "C" int __real_TileXRClockSynchronize(TileXRStraggler, aclrtStream, TileXRClockSyncResult *);
extern "C" int __wrap_TileXRClockSynchronize(TileXRStraggler d, aclrtStream s, TileXRClockSyncResult *r)
{
    static bool first = true;
    if (first) {
        first = false;
        return TileXR::TILEXR_ERROR_TIMEOUT;
    }
    return __real_TileXRClockSynchronize(d, s, r);
}
EOF
cxx="$(sed -n 's/^CMAKE_CXX_COMPILER:FILEPATH=//p' build/CMakeCache.txt)"
cxx=${cxx:-c++}
"$cxx" -std=c++17 -Isrc/include -I"$ASCEND_HOME_PATH/$(uname -m)-linux/include" \
    -I"$ASCEND_HOME_PATH/$(uname -m)-linux/pkg_inc" -c once.cpp -o build/once.o >>build.log 2>&1
python3 - <<'PY'
import pathlib,shlex,subprocess
cmd=shlex.split(pathlib.Path("build/CMakeFiles/urma_bench.dir/link.txt").read_text())
cmd[cmd.index("-o")+1]="../payload/control/urma_bench"
cmd[1:1]=["-Wl,--wrap=TileXRClockSynchronize","once.o"]
subprocess.run(cmd,cwd="build",check=True)
PY
cd payload
ln -s ../build/urma_coalesce_kernel.o control/urma_coalesce_kernel.o
sha256sum build/urma_bench build/urma_coalesce_kernel.o control/urma_bench run.py run_dispatch_nightly.py > checksums
tar -czf ../payload.tgz build control checksums run.py run_dispatch_nightly.py
echo "T7 build-complete"
'''


def node(mode, out, phase, index, port, leader):
    from pathlib import Path
    folder = Path(out).resolve()
    sys.path.insert(0,str(folder))
    import run as bench
    from run_dispatch_nightly import build_matrix, main
    idx = int(index)
    control = phase == "clock-control"
    matrix = build_matrix("mem_split" if control else phase)
    if control:
        matrix = [c for c in matrix if c.row_bytes==10240 and c.bs==64 and c.mesh_transport=="all_mem_chunk6144"]
        assert len(matrix)==1
    path = folder/"results"/phase
    if mode == "worker":
        if control:
            build = folder/"control"
            _, parsed = bench.parse_args(["--build",str(build),"--nodes","8","--node-index",index,
                "--comm-ip",leader,"--port",port,"--output",str(path),"--timeout","150","--npu-proc-name",""],True)
            return bench.run_dispatch_batches(parsed,matrix,build/"urma_bench",build/"urma_coalesce_kernel.o",
                                              list(range(idx*8,idx*8+8)))
        return main(["--build",str(folder/"build"),"--output",str(folder/"results"),"--phase",phase,
                     "--node-index",index,"--comm-ip",leader,"--port",port,"--resume","--max-cases-per-batch","16"])
    passed = sum(bench.is_case_completed(path,c,idx,64) for c in matrix)
    logs = list(path.glob("batches/*/rank*.log"))
    retry = 0
    errors = []
    for log in logs:
        for line in log.read_text(errors="replace").splitlines():
            if "MTE 设备时钟校准超时，全部 rank 重新训练一次" in line:
                retry += 1
            if line.startswith(("FAIL ","VALIDATION_FAIL ")):
                if line[:150] not in errors:
                    errors.append(line[:150])
    state_path = path/f"resume_state_node{idx}.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    print(json.dumps({"cases":passed,"rank_logs":len(logs),"retries":retry,
                      "failed":state.get("ran_failed"),"errors":errors[:2]}))
    return 0


def controller():
    from dispatch_cluster import ROOT, node_command, read_nodes, remote, run_node_phase, wait_idle
    nodes = read_nodes()
    build_dir = str(ROOT / (OUT+"-build"))
    self_source = Path(__file__).read_bytes()
    archive = remote(nodes[0],["cat",build_dir+"/payload.tgz"],capture_output=True).stdout
    digest = hashlib.sha256(archive).hexdigest()
    def stage(node):
        remote(node,node_command('mkdir -m 700 -- "$1" && cat > "$1/payload.tgz"',OUT),
               input=archive,capture_output=True)
        cmd = 'cd "$1" && echo "$2  payload.tgz" | sha256sum -c - >/dev/null && tar -xzf payload.tgz && sha256sum -c checksums >/dev/null && cat > candidate.py'
        remote(node,node_command(cmd,OUT,digest),input=self_source,capture_output=True)
    records = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(stage,nodes))
        for j,(phase,expected) in enumerate(PHASES):
            wait_idle(nodes,pool,OUT+"-"+phase)
            port = str(40210+200*j)
            def run(item):
                i,n = item
                params = [OUT,phase,str(i),port,nodes[0]]
                entry = OUT+"/candidate.py"
                rc = run_node_phase(n,OUT,phase,["python3","-Bu",entry,"worker",*params])
                response = remote(n,node_command('exec python3 -B "$@"',entry,"inspect",*params),capture_output=True)
                return {"exit":rc,**json.loads(response.stdout)}
            rows = list(pool.map(run,enumerate(nodes)))
            records[phase] = rows
            (ROOT/(OUT+"-state.json")).write_text(json.dumps(records))
            ok = all(x["exit"]==0 and x["cases"]==expected and x["failed"]==0 for x in rows)
            if phase=="clock-control":
                ok = ok and rows[0]["retries"]==1 and all(x["retries"]==0 for x in rows[1:])
            if not ok:
                print(json.dumps({"rev":REV,"phase":phase,"nodes":rows,"directory":str(ROOT/OUT)}),file=sys.stderr)
                return 1
    print(json.dumps({"rev":REV,"directory":str(ROOT/OUT),"validated":{p:r[0]["cases"] for p,r in records.items()},
                      "participating_nodes":len(nodes),"total_nightly":sum(records[p][0]["cases"] for p,_ in PHASES[1:])}))
    return 0


def bridge():
    from connection import connect, execute, inputs
    from dispatch_build import fetch_archive
    from dispatch_run import ROOT
    args,nodes = inputs()
    path = ROOT+"/"+OUT+"-build"
    with tempfile.TemporaryDirectory() as tmp, connect(args) as client:
        client.get_transport().set_keepalive(20)
        archive = fetch_archive(Path(tmp),"TileXR","https://github.com/LingquLab/TileXR.git",REV,"",
                                ["tools/urma_coalesce_bench","src/cmake","src/comm","include","3rdparty/open_source"])
        execute(client,nodes[0],["mkdir","-m","700","--",path])
        execute(client,nodes[0],["mkdir","--",path+"/src"])
        execute(client,nodes[0],["tar","-xzf","-","-C",path+"/src"],archive=archive,timeout=120)
        result = execute(client,nodes[0],["bash","-s","--",path,BASE],data=BUILD.encode(),timeout=900)
        if "build-complete" not in result:
            raise RuntimeError("Candidate build did not finish")
        remote_entry = ROOT+"/"+OUT+"-controller.py"
        with client.open_sftp() as sftp:
            with sftp.open(remote_entry,"wb") as dst:
                dst.write(Path(__file__).read_bytes())
        argv = ["bash","-c",'cd "$1" && exec flock -w 1200 controller.lock python3 -Bu "$2" controller',
                "candidate",ROOT,remote_entry]
        _,out,err = client.exec_command(shlex.join(argv),timeout=60000)
        buf = out.read()
        if out.channel.recv_exit_status():
            detail = err.read().decode(errors="replace").splitlines()
            print("Candidate validation stopped: "+str(detail[-1:])[:3400],file=sys.stderr)
            return 1
        print(json.dumps(json.loads(buf)))
    return 0


if __name__ == "__main__":
    if len(sys.argv)>1 and sys.argv[1] in ("worker","inspect"):
        sys.exit(node(*sys.argv[1:]))
    if len(sys.argv)>1 and sys.argv[1]=="controller":
        sys.exit(controller())
    sys.exit(bridge())

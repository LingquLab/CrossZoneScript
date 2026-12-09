"""Build the pinned native Full implementation on the user-selected A5 environment."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tarfile
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument("--args-file", type=Path, required=True)
args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
revision = args["revision"]
assert re.fullmatch("[a-f0-9]{40}", revision)
key = Path(args["key"])
assert key.is_file()
ssh = [shutil.which("ssh"), "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new", "-o", "IdentitiesOnly=yes", "-o", "UpdateHostKeys=no",
       "-o", "ConnectTimeout=12", "-o", "ServerAliveInterval=15", "-i", str(key),
       "-p", str(args["port"]), args["user"] + "@" + args["host"]]
os.environ.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", MSYS2_ARG_CONV_EXCL="*")
workspace = Path(tempfile.mkdtemp(prefix="full8p-build-", dir=Path.cwd())).resolve()
log = workspace / "driver.log"
state = {"revision": revision, "stage": "preflight", "root": None}
build = r"""set -eo pipefail
root=$1
revision=$2
cd "$root"
mkdir source
tar -xf source.tar -C source
for dep in spdlog picojson; do
    tar -xf "$dep.tar" -C "source/3rdparty/$dep"
done
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export ASCEND_HOME_PATH=${ASCEND_HOME_PATH:-/usr/local/Ascend/ascend-toolkit/latest}
export ASCEND_DRIVER_PATH=${ASCEND_DRIVER_PATH:-/usr/local/Ascend/driver}
export TILEXR_SOC_NAME=Ascend950
if [[ ! -d "$ASCEND_DRIVER_PATH/kernel/inc" && -d "$ASCEND_HOME_PATH/aarch64-linux/include/driver" ]]; then
    mkdir -p driver-shim/kernel driver-shim/lib64
    ln -s "$ASCEND_HOME_PATH/aarch64-linux/include/driver" driver-shim/kernel/inc
    for name in driver common; do
        if [[ -d "$ASCEND_DRIVER_PATH/lib64/$name" ]]; then
            ln -s "$ASCEND_DRIVER_PATH/lib64/$name" "driver-shim/lib64/$name"
        fi
    done
    export ASCEND_DRIVER_PATH="$root/driver-shim"
fi
stage=configure
trap 'rc=$?; if ((rc)); then printf "BUILD_STAGE=%s\\nBUILD_EXIT=%s\\n" "$stage" "$rc"; fi' EXIT
nice -n 15 cmake -S source -B build-off -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_INSTALL_PREFIX="$root/install-off" -DCMAKE_INSTALL_LIBDIR=lib \
    -DTILEXR_BUILD_COLLECTIVES=ON -DTILEXR_BUILD_EP=OFF -DTILEXR_BUILD_UNITEST=ON \
    -DTILEXR_COLLECTIVES_SOC_TYPE=Ascend950 -DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950 \
    -DTILEXR_COLLECTIVES_ENABLE_PROFILING=OFF -DTILEXR_BUILD_TESTS=OFF -DBUILD_TESTING=OFF \
    >configure-off.log 2>&1
stage=compile
nice -n 15 cmake --build build-off --parallel 2 >build-off.log 2>&1
stage=install
cmake --install build-off >install-off.log 2>&1
stage=verify
python3 - "$revision" <<'VERIFY'
import hashlib
import json
from pathlib import Path
import sys
root=Path.cwd()
install=root/'install-off'
names=('libtilexr-collectives.so','libtile-comm.so','tilexr_alltoall_urma_jetty_peers_full_kernel.o','tilexr_unitest_worker')
artifacts={}
for name in names:
    paths=list(install.rglob(name))
    assert len(paths)==1, (name,len(paths))
    artifacts[name]=hashlib.sha256(paths[0].read_bytes()).hexdigest()
case=install/'share/tilexr-unitest/cases/alltoall_full_8p_512b_peer_npu.json'
assert json.loads(case.read_text())['world_size']==8
result={'revision':sys.argv[1],'root':str(root),'stage':'built','profiling':False,'files':artifacts}
(root/'manifest.json').write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps(result))
VERIFY
"""
def run(command, timeout, **kwargs):
    with log.open("ab") as errors:
        return subprocess.check_output(command, stderr=errors, timeout=timeout, **kwargs)

try:
    remote = run([*ssh, "test -r /usr/local/Ascend/ascend-toolkit/set_env.sh && command -v npu-smi >/dev/null && printf ready"], 40)
    assert remote.decode().strip() == "ready"
    state["stage"] = "source_fetch"
    source = workspace / "source"
    run(["git", "init", "--quiet", str(source)], 30)
    run(["git", "-C", str(source), "remote", "add", "origin", "https://github.com/LingquLab/TileXR.git"], 30)
    run(["git", "-C", str(source), "fetch", "--quiet", "--no-tags", "origin", revision], 240)
    assert run(["git", "-C", str(source), "rev-parse", revision+"^{commit}"], 30).decode().strip() == revision
    run(["git", "-C", str(source), "checkout", "--quiet", "--detach", revision], 60)
    run(["git", "-C", str(source), "submodule", "update", "--init", "--", "3rdparty/spdlog", "3rdparty/picojson"], 300)
    run(["git", "-C", str(source), "archive", "--format=tar", "-o",str(workspace/"source.tar"),revision],60)
    for name in ("spdlog","picojson"):
        pointer = run(["git","-C",str(source),"rev-parse",revision+":3rdparty/"+name],30).decode().strip()
        module=source/"3rdparty"/name
        assert run(["git","-C",str(module),"rev-parse","HEAD"],30).decode().strip()==pointer
        run(["git","-C",str(module),"archive","-o",str(workspace/(name+".tar")),pointer],60)
    state["stage"]="transfer"
    root=run([*ssh, 'umask 077; mktemp -d "$PWD/tilexr-full-8p.XXXXXXXX"'],30).decode().strip()
    assert re.fullmatch(r"/.*/tilexr-full-8p\.[A-Za-z0-9]+",root)
    state["root"]=root
    (workspace/"build.sh").write_bytes(build.encode("utf-8"))
    payload=workspace/"payload.tar.gz"
    with tarfile.open(payload,"w:gz") as archive:
        for name in ("source.tar","spdlog.tar","picojson.tar","build.sh"):
            archive.add(workspace/name,arcname=name)
    with payload.open("rb") as stream:
        run([*ssh,"tar -xzf - -C "+shlex.quote(root)],180,stdin=stream)
    state["stage"]="build"
    result=subprocess.run([*ssh,shlex.join(["bash",root+"/build.sh",root,revision])],capture_output=True,timeout=1200)
    (workspace/"build-output.log").write_bytes(result.stdout+result.stderr)
    state["build_exit"]=result.returncode
    if result.returncode==0:
        manifest=json.loads(result.stdout.decode("utf-8").splitlines()[-1])
        assert manifest["revision"]==revision and manifest["root"]==root and manifest["stage"]=="built"
        state.update(manifest)
    else:
        match=re.search(rb"BUILD_STAGE=([a-z_]+)",result.stdout)
        state["failed_stage"]=match.group(1).decode() if match else "unknown"
except (OSError, ValueError, AssertionError, subprocess.SubprocessError) as err:
    state["error_class"]=type(err).__name__
    if isinstance(err,subprocess.CalledProcessError): state["command_exit"]=err.returncode
    saved=log.read_bytes() if log.exists() else b""
    state["permission_denied"]=b"permission denied" in saved.lower()
    state["timeout"]=b"timed out" in saved.lower() or isinstance(err,subprocess.TimeoutExpired)
(workspace/"receipt.json").write_text(json.dumps(state,indent=2),encoding="utf-8")
print(json.dumps(state,separators=(",",":")))

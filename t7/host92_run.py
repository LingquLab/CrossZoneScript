"""Rebuild against host CANN 9.2.0, validate it, and run the two T7 cases."""
import hashlib
import io
from pathlib import Path
import ssl
import sys
import tarfile
import tempfile
from urllib.request import urlopen
import zipfile
from build import BUILD, REV, BASE as PREVIOUS
from connection import connect, execute, inputs
from profile_run import launch

BASE="/var/tmp/tilexr-t7-cann92-build-9e2917e9-"+REV[:10]
TOOL_SHA="5a7a6aa6098eb611a0a4ce5abea0c99d7394126b18bfc45f14f35aedf64ab8ac"
TOOL_URL=("https://files.pythonhosted.org/packages/2f/ba/39ee82fd963a0ad4efbeedcb57d688f6ce11dd9ac97f874ab21ea387db83/"
          "cmake-3.30.9-py3-none-manylinux_2_17_aarch64.manylinux2014_aarch64.whl")

PREPARE=r"""
set -eu
base=$1
prior=$2
test "$(cat "$prior/build.ok")" = "$3 deepep_test"
test -s "$prior/src/tests/moonep_combine_ht/perf_suite/T7_final_reduce/run.py"
mkdir -p "$base/tools/cmake"
if test ! -e "$base/src"; then ln -s "$prior/src" "$base/src"; fi
test "$(readlink -f "$base/src")" = "$(readlink -f "$prior/src")"
test "$(readlink -f /usr/local/Ascend/cann)" = /usr/local/Ascend/cann-9.2.0
"""

BORROW=r"""
set -e
base=$1
if test -x "$base/tools/cmake/bin/cmake" && "$base/tools/cmake/bin/cmake" --version >/dev/null; then exit 0; fi
data=$(docker exec deepep_test sh -c 'for d in /usr/local/python*/lib/python*/site-packages/cmake/data /usr/local/lib/python*/site-packages/cmake/data /opt/cmake; do test -x "$d/bin/cmake" && test -d "$d/share" && { echo "$d"; exit 0; }; done; exit 1')
docker cp -L "deepep_test:$data/." "$base/tools/cmake/"
"$base/tools/cmake/bin/cmake" --version
"""

def install_tool(jump,leader):
    try:
        execute(jump,leader,["bash","-s","--",BASE],data=BORROW.encode(),timeout=120)
        return
    except RuntimeError:
        pass
    # Standalone, checksum-pinned native CMake. Nothing is installed in a shared prefix.
    with urlopen(TOOL_URL,context=ssl._create_unverified_context(),timeout=50) as response:
        payload=response.read(26272948)
    if hashlib.sha256(payload).hexdigest()!=TOOL_SHA:
        raise ValueError("CMake wheel digest mismatch")
    with tempfile.TemporaryDirectory() as temp:
        pack=Path(temp)/"cmake.tar"
        with zipfile.ZipFile(io.BytesIO(payload)) as wheel, tarfile.open(pack,"w") as archive:
            prefix="cmake/data/"
            for item in wheel.infolist():
                if item.is_dir() or not item.filename.startswith(prefix):
                    continue
                name=item.filename[len(prefix):]
                info=tarfile.TarInfo(name)
                info.size=item.file_size
                info.mode=0o755 if name.startswith("bin/") else 0o644
                with wheel.open(item) as data:
                    archive.addfile(info,data)
        execute(jump,leader,["tar","-xf","-","-C",BASE+"/tools/cmake"],archive=pack,timeout=240)
    execute(jump,leader,[BASE+"/tools/cmake/bin/cmake","--version"])

def main():
    args,nodes=inputs()
    leader=nodes[0]
    with connect(args) as jump:
        jump.get_transport().set_keepalive(20)
        execute(jump,leader,["bash","-s","--",BASE,PREVIOUS,REV],data=PREPARE.encode())
        install_tool(jump,leader)
        evidence=execute(jump,leader,["timeout","1200","bash","-s","--",BASE],data=BUILD.encode(),timeout=1250)
        if "build-complete" not in evidence:
            raise RuntimeError("host build did not pass its contract")
        mark='set -e; cd "$1"; sha256sum build/src/moonep/combine_ht/tilexr_combine_ht_test > binary.sha256; printf "%s host-cann-9.2.0\n" "$2" > build.ok'
        execute(jump,leader,["bash","-c",mark,"t7",BASE,REV])
        print("\n".join(evidence),flush=True)
    return launch(args,nodes)

if __name__=="__main__":
    try:
        rc=main()
    except Exception as error:
        # Bridge preserves bounded stderr when commands fail. Exclude command text and unrelated logs.
        message=str(error)[:950] if isinstance(error,(ValueError,RuntimeError)) else type(error).__name__
        print("Host 9.2 run failed: "+message,file=sys.stderr)
        rc=1
    sys.exit(rc)

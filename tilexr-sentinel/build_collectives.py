"""Build only the collectives test dependencies from the staged revision."""
from concurrent.futures import ThreadPoolExecutor
import subprocess
import sys

from stage import ROOT, REVISION, ssh

BUILD = rb'''
export LC_ALL=C
stage=toolkit
log=env.log
report() {
  printf 'STAGE=%s\n' "$stage"
  if test -f "$log"; then
    python3 - "$log" <<'EOF'
import re, sys
with open(sys.argv[1], encoding='utf-8', errors='replace') as stream:
    for line in stream:
        match = re.search(r'([A-Za-z0-9_.+-]+)(?::|\s+)(?:\s*)(command not found|Permission denied|Exec format error|No such file or directory)', line, re.I)
        if match:
            print('TOOL=' + match[1] + ' ERROR=' + match[2].lower().replace(' ', '_'))
            break
EOF
  fi
  exit 0
}
test -f toolkit.path && test -f src/CMakeLists.txt || report
source "$(cat toolkit.path)" > env-collectives.log 2>&1 || report
export TILEXR_SOC_NAME=Ascend950
stage=driver_headers
driver_root="${ASCEND_DRIVER_PATH:-/usr/local/Ascend/driver}"
driver_inc="$driver_root/kernel/inc"
if ! test -r "$driver_inc" || ! test -x "$driver_inc"; then
  toolkit_inc="$ASCEND_HOME_PATH/$(uname -m)-linux/include/driver"
  test -r "$toolkit_inc" && test -x "$toolkit_inc" || report
  shim="$PWD/driver-shim"
  mkdir -p "$shim/kernel" "$shim/lib64" || report
  ln -sfn "$toolkit_inc" "$shim/kernel/inc" || report
  ln -sfn "$driver_root/lib64/driver" "$shim/lib64/driver" || report
  if test -d "$driver_root/lib64/common"; then
    ln -sfn "$driver_root/lib64/common" "$shim/lib64/common" || report
  fi
  driver_root="$shim"
fi
stage=configure
log=configure-collectives.log
timeout -k 3s 30s cmake -S src -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PWD/install" -DASCEND_DRIVER_PATH="$driver_root" -DTILEXR_BUILD_EP=OFF -DTILEXR_BUILD_COLLECTIVES=ON -DTILEXR_BUILD_UNITEST=ON -DBUILD_TESTING=OFF > "$log" 2>&1 || report
stage=compile
log=build-collectives.log
timeout -k 4s 250s cmake --build build --target tilexr_unitest_worker -j8 > "$log" 2>&1 || report
stage=install
log=install-collectives.log
timeout -k 4s 20s cmake --install build > "$log" 2>&1 || report
test -x install/bin/tilexr-unitest || report
printf 'BUILD_OK\n'
'''

def build(port):
    try:
        output = ssh(port, f"cd {ROOT} && bash -s", stdin=BUILD, timeout=325).decode(errors="replace")
    except (OSError, subprocess.SubprocessError):
        return port, "STAGE=ssh", False
    markers = [line for line in output.splitlines()
               if line == "BUILD_OK" or line.startswith(("STAGE=", "TOOL="))]
    return port, " ".join(markers) or "STAGE=unknown", "BUILD_OK" in markers

if __name__ == "__main__":
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(build, (30138, 31414)))
    print(f"revision={REVISION}")
    for port, message, _ in results:
        print(f"port={port} {message}")
    sys.exit(0 if all(ok for _, _, ok in results) else 1)

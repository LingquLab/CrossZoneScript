set -eo pipefail
cd "$1"
revision=$2
leader=$3
stage=environment
on_error() {
    rc=$?
    printf 'T7 failure stage=%s exit=%s\n' "$stage" "$rc"
    if [[ -f "$stage.log" ]]; then
        grep -im4 -E 'fatal error|CMake Error|error:|not found|undefined reference' "$stage.log" | cut -c1-240 | sed 's/^/T7 /' || true
    fi
    exit "$rc"
}
trap on_error ERR
source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null
if ! command -v cmake >/dev/null; then
    for cm in /var/tmp/tilexr-t7-cann92-build-9e2917e9-*/tools/cmake/bin/cmake; do
        if test -x "$cm"; then export PATH="$(dirname "$cm"):$PATH"; break; fi
    done
fi
cmake --version | head -1 | sed 's/^/T7 /'
driver=/usr/local/Ascend/driver
platform="$ASCEND_HOME_PATH/$(uname -m)-linux"
if [[ ! -d "$driver/kernel/inc" && -d "$platform/include/driver" ]]; then
    mkdir -p driver-shim/kernel driver-shim/lib64
    ln -sfn "$platform/include/driver" driver-shim/kernel/inc
    ln -sfn "$driver/lib64/driver" driver-shim/lib64/driver
    if test -d "$driver/lib64/common"; then ln -sfn "$driver/lib64/common" driver-shim/lib64/common; fi
    driver="$PWD/driver-shim"
fi
stage=sdk_configure
cmake -S src -B build/sdk -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PWD/install" \
    -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_EP=OFF -DBUILD_TESTING=OFF \
    -DASCEND_DRIVER_PATH="$driver" -DTILEXR_BUILD_DIAGNOSTICS=ON -DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950 >"$stage.log" 2>&1
stage=sdk_build
cmake --build build/sdk --parallel 8 >"$stage.log" 2>&1
stage=sdk_install
cmake --install build/sdk >"$stage.log" 2>&1
stage=bench_configure
cmake -S src/tools/urma_coalesce_bench -B build/urma_sgl -DCMAKE_BUILD_TYPE=Release \
    -DASCEND_HOME_PATH="$ASCEND_HOME_PATH" -DTILEXR_INSTALL="$PWD/install" >"$stage.log" 2>&1
stage=bench_build
cmake --build build/urma_sgl --target urma_bench --parallel 8 >"$stage.log" 2>&1
stage=verify
export LD_LIBRARY_PATH="$PWD/install/lib:$PWD/install/lib64:$LD_LIBRARY_PATH"
binary=build/urma_sgl/urma_bench
kernel=build/urma_sgl/urma_coalesce_kernel.o
test -x "$binary" && test -s "$kernel"
ldd "$binary" >verify.log
if grep -q 'not found' verify.log; then cat verify.log | grep 'not found' | sed 's/^/T7 /'; exit 1; fi
grep -F 'libtile-comm.so' verify.log | grep -Fq "$PWD/install/"
grep -F 'libtilexr-diagnostics.so' verify.log | grep -Fq "$PWD/install/"
python3 -B src/tools/urma_coalesce_bench/run_dispatch_nightly.py --dry-run --build build/urma_sgl \
    --output results --comm-ip "$leader" > matrix.json
python3 -c 'import json; p=json.load(open("matrix.json")); assert [(x["nodes"],len(x["cases"])) for x in p["phases"]]==[(8,378),(8,54),(8,96)] and p["warmup"]==p["samples"]==5'
sha256sum "$binary" "$kernel" > artifacts.sha256
tar -czf dispatch-runtime.tar.gz "$binary" "$kernel" install src/tools/urma_coalesce_bench/run.py src/tools/urma_coalesce_bench/run_dispatch_nightly.py artifacts.sha256
printf '%s\n' "$revision" > build.ok
sed 's/^/T7 /' artifacts.sha256
printf 'T7 build-complete\n'

#!/usr/bin/env bash
set -eo pipefail
umask 077
cd "$1"
digest=$2
stage=archive_verify
trap 'rc=$?; printf "stage=%s exit=%s\n" "$stage" "$rc"; exit "$rc"' ERR
printf '%s  source.tar.gz\n' "$digest" | sha256sum --check --status
stage=archive_extract
test ! -e source
tar -xzf source.tar.gz
stage=cann_setup
shopt -s nullglob
mapfile -t toolkits < <(printf '%s\n' /usr/local/Ascend/cann*/set_env.sh | sort -Vr)
for env_script in "${ASCEND_HOME_PATH:-/nonexistent}/set_env.sh" "${toolkits[@]}" \
    /usr/local/Ascend/ascend-toolkit/set_env.sh /usr/local/Ascend/ascend-toolkit/latest/set_env.sh; do
    if [[ -f "$env_script" ]]; then
        printf '%s\n' "$env_script" > cann-path.txt
        source "$env_script" > cann.log 2>&1
        break
    fi
done
test -s cann-path.txt
test -d "$ASCEND_HOME_PATH"
case "$(realpath "$ASCEND_HOME_PATH")" in
    */cann-[0-9]*|*/ascend-toolkit/[0-9]*) printf 'cann=%s\n' "$(basename "$(realpath "$ASCEND_HOME_PATH")")" ;;
esac
driver=${ASCEND_DRIVER_PATH:-/usr/local/Ascend/driver}
if [[ ! -d "$driver/kernel/inc" && -d "$ASCEND_HOME_PATH/$(uname -m)-linux/include/driver" ]]; then
    mkdir -p driver-shim/kernel driver-shim/lib64
    ln -s "$ASCEND_HOME_PATH/$(uname -m)-linux/include/driver" driver-shim/kernel/inc
    ln -s "$driver/lib64/driver" driver-shim/lib64/driver
    if [[ -d "$driver/lib64/common" ]]; then
        ln -s "$driver/lib64/common" driver-shim/lib64/common
    fi
    driver="$PWD/driver-shim"
fi
stage=sdk_configure
cmake -S source -B build/sdk -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF \
    -DTILEXR_BUILD_EP=OFF -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_DIAGNOSTICS=ON -DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950 -DASCEND_DRIVER_PATH="$driver" \
    -DCMAKE_INSTALL_PREFIX="$PWD/install" > "$stage.log" 2>&1
stage=sdk_build
cmake --build build/sdk --parallel 8 > "$stage.log" 2>&1
stage=sdk_install
cmake --install build/sdk > "$stage.log" 2>&1
stage=probe_configure
cmake -S source/tools/urma_coalesce_bench -B build/urma_sgl \
    -DCMAKE_BUILD_TYPE=Release -DASCEND_HOME_PATH="$ASCEND_HOME_PATH" \
    -DTILEXR_INSTALL="$PWD/install" > "$stage.log" 2>&1
stage=probe_build
cmake --build build/urma_sgl --parallel 8 > "$stage.log" 2>&1
stage=artifacts
test -x build/urma_sgl/urma_probe
test -s build/urma_sgl/urma_coalesce_kernel.o
printf 'stage=built\n'

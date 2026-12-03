#!/usr/bin/env bash
# Build the pinned, profiling-enabled Combine HT executable on the bench host.
set -eo pipefail
cd "$1"

toolkit=/usr/local/Ascend/cann-9.2.0
if ! source "$toolkit/set_env.sh" >cann.log 2>&1; then
    printf 'stage=cann_setup_failed\n'
    exit 2
fi
driver=/usr/local/Ascend/driver
if [[ ! -d "$driver/kernel/inc" && -d "$ASCEND_HOME_PATH/$(uname -m)-linux/include/driver" ]]; then
    mkdir -p driver-shim/kernel driver-shim/lib64
    ln -s "$ASCEND_HOME_PATH/$(uname -m)-linux/include/driver" driver-shim/kernel/inc
    ln -s "$driver/lib64/driver" driver-shim/lib64/driver
    if [[ -d "$driver/lib64/common" ]]; then
        ln -s "$driver/lib64/common" driver-shim/lib64/common
    fi
    driver="$PWD/driver-shim"
fi

printf 'revision=%s\n' "$(cat revision.txt)"
printf 'toolkit=%s\n' "$(realpath "$ASCEND_HOME_PATH")"
if [[ -r /usr/local/Ascend/driver/version.info ]]; then
    sed -nE '/^[Vv]ersion=[[:alnum:].+_-]+$/p' /usr/local/Ascend/driver/version.info | head -n1
fi
printf 'msprof=%s\n' "$(command -v msprof || true)"
while IFS= read -r candidate; do
    version=$(timeout 5 "$candidate" --version 2>/dev/null | head -n1 || true)
    printf 'mpi=%s %s\n' "$candidate" "$version"
done < <(type -aP mpirun mpirun.openmpi mpiexec 2>/dev/null | sort -u)
if command -v findmnt >/dev/null 2>&1; then
    findmnt -rn -t nfs,nfs4,lustre,gpfs,ceph,beegfs,fuse.sshfs -o TARGET | head -n12 || true
fi

if ! cmake -S source -B build -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=ON \
    -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_EP=OFF \
    -DTILEXR_BUILD_COMBINE_HT=ON -DTILEXR_BUILD_EP_COMBINE_HT=ON \
    -DTILEXR_COMBINE_HT_SIM_SEND=OFF -DTILEXR_EP_COMBINE_HT_SIM_SEND=OFF -DTILEXR_ENABLE_PROFILING=ON \
    -DASCEND_DRIVER_PATH="$driver" >configure.log 2>&1; then
    printf 'stage=configure_failed\n'
    grep -E 'CMake Error|Could NOT find|does not exist' configure.log | head -n6 | cut -c1-450 || true
    exit 3
fi
if ! cmake --build build --target tilexr_combine_ht_test -j6 >build.log 2>&1; then
    printf 'stage=build_failed\n'
    grep -E 'fatal error:|error:|undefined reference|No rule to make target' build.log | head -n6 | cut -c1-450 || true
    exit 4
fi
binary=build/src/moonep/combine_ht/tilexr_combine_ht_test
test -x "$binary"
if ! "$binary" --mode host >host-contract.log 2>&1; then
    printf 'stage=host_contract_failed\n'
    head -n5 host-contract.log | cut -c1-450
    exit 5
fi
printf 'stage=built\n'
sha256sum "$binary" | awk '{print "binary_sha256=" $1}'

#!/usr/bin/env bash
set -eo pipefail
root=$1
digest=$2
node=$3
mkdir -p "$root"
cd "$root"
cat > inputs.tar.gz
echo "$digest  inputs.tar.gz" | sha256sum -c - >/dev/null
tar -xzf inputs.tar.gz
source /usr/local/Ascend/cann/set_env.sh >/dev/null 2>&1 || true
export LD_LIBRARY_PATH="$root/runtime/lib:$LD_LIBRARY_PATH"
exe=runtime/bin/tilexr_combine_ht_test
ldd "$exe" > deps.log
if grep -q 'not found' deps.log; then exit 71; fi
"$exe" --mode host > host-contract.log 2>&1
python3 -c 'import sys; assert sys.version_info >= (3, 10)'
scratch="/dev/shm/${root##*/}-$node"
available=$(df -Pm /dev/shm | awk 'NR==2{print $4}')
if test "$available" -ge 1536; then
    mkdir -p "$scratch/results"
    if test ! -e results; then ln -s "$scratch/results" results; fi
else
    mkdir -p results
fi
printf 'T7 runtime %s\n' "$(readlink -f /usr/local/Ascend/cann)"

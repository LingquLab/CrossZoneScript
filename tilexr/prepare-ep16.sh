set -eo pipefail
export LC_ALL=C
revision=$1
run_dir=$2
umask 077
mkdir -p "$run_dir"
exec 3>&1
exec >>"$run_dir/build.log" 2>&1

stage=source
prepared="$run_dir/prepared"
binary="$run_dir/install/bin/tilexr_combine_ht_test"
if [[ -r "$prepared" && -x "$binary" ]] && [[ $(cat "$prepared") == "$revision" ]] &&
   [[ $(git -C "$run_dir/src" rev-parse HEAD) == "$revision" ]]; then
    sha256sum "$binary" | awk '{print "binary_sha256=" $1}' >&3
    printf 'prepared=%s\n' "$revision" >&3
    exit 0
fi
finish() {
    rc=$?
    if (( rc != 0 )); then printf 'failed_stage=%s\nexit=%s\n' "$stage" "$rc" >&3; fi
}
trap finish EXIT

seed="$run_dir/source-seed"
if [[ -d "$seed/TileXR" ]] && ! git -C "$run_dir/src" cat-file -e "$revision^{commit}" 2>/dev/null; then
    if [[ -d "$run_dir/src" ]]; then mv "$run_dir/src" "$run_dir/src-direct-fetch"; fi
    git clone -q --local "$seed/TileXR" "$run_dir/src"
fi
if [[ ! -d "$run_dir/src/.git" ]]; then
    git init -q "$run_dir/src"
    git -C "$run_dir/src" remote add origin https://github.com/LingquLab/TileXR.git
fi
cd "$run_dir/src"
if ! git cat-file -e "$revision^{commit}" 2>/dev/null; then
    timeout 100 git -c http.https://github.com/.sslVerify=false fetch --no-tags --depth 1 origin "$revision"
fi
git checkout --detach -q "$revision"
test "$(git rev-parse HEAD)" = "$revision"
stage=submodules
if [[ -d "$seed/spdlog" && -d "$seed/picojson" ]]; then
    for module in spdlog picojson; do
        git config "submodule.3rdparty/$module.url" "$seed/$module"
    done
fi
timeout 100 git -c protocol.file.allow=always -c http.https://github.com/.sslVerify=false \
    submodule update --init --depth 1 -- 3rdparty/spdlog 3rdparty/picojson

stage=cann
for env_file in "${ASCEND_HOME_PATH:-/nonexistent}/set_env.sh" /usr/local/Ascend/ascend-toolkit/set_env.sh /usr/local/Ascend/ascend-toolkit/latest/set_env.sh /usr/local/Ascend/cann/set_env.sh; do
    if [[ -r "$env_file" ]]; then
        source "$env_file"
        break
    fi
done
source scripts/common_env.sh
test -d "$ASCEND_HOME_PATH"

stage=configure
timeout 45 cmake -S . -B "$run_dir/build" \
    -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$run_dir/install" \
    -DCMAKE_INSTALL_LIBDIR=lib -DBUILD_TESTING=ON \
    -DTILEXR_BUILD_COMBINE_HT=ON -DTILEXR_BUILD_UNITEST=OFF \
    -DTILEXR_COMBINE_HT_SIM_SEND=OFF -DTILEXR_COMBINE_HT_SST_FP32=OFF \
    -DTILEXR_ENABLE_PROFILING=OFF
stage=build
timeout --kill-after=10 485 nice -n 10 cmake --build "$run_dir/build" -j 4
stage=install
timeout 35 cmake --install "$run_dir/build"
stage=host_contract
timeout 15 "$run_dir/install/bin/tilexr_combine_ht_test" --mode host --world 16 --tokens 33 --hidden 256 --topk 4
printf '%s\n' "$revision" >"$prepared"
sha256sum "$binary" | awk '{print "binary_sha256=" $1}' >&3
printf 'prepared=%s\n' "$revision" >&3

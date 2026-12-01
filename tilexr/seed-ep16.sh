set -euo pipefail
run_dir=$1
expected_sha=$2
umask 077
mkdir -p "$run_dir"
archive=$(mktemp "$run_dir/source.XXXXXXXX.tar.gz")
trap 'rm -f "$archive"' EXIT
cat >"$archive"
test "$(sha256sum "$archive" | cut -d ' ' -f 1)" = "$expected_sha"
if [[ -r "$run_dir/source-seed.sha256" ]] && [[ $(cat "$run_dir/source-seed.sha256") == "$expected_sha" ]]; then
    exit 0
fi
test ! -e "$run_dir/source-seed"
staging=$(mktemp -d "$run_dir/source-seed.XXXXXXXX")
tar -xzf "$archive" -C "$staging"
mv "$staging" "$run_dir/source-seed"
printf '%s\n' "$expected_sha" >"$run_dir/source-seed.sha256"

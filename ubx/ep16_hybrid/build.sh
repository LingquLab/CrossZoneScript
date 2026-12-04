set -eo pipefail
root=$1
runtime=$2
toolkit=$3
revision=$4
digest=$5
clock_root=${6:-}
profile_mode=${7:-full}
exec 3>&1 >"$root/build.log" 2>&1
phase=setup
trap 'code=$?; printf "%s %s\n" "$phase" "$code" > "$root/build-status.txt"; exit "$code"' EXIT
source "$toolkit"
printf '%s  %s\n' "$digest" "$root/source.tar.gz" | sha256sum --check --status
python3 - "$root/source.tar.gz" "$revision" <<'PY'
import sys
import tarfile
with tarfile.open(sys.argv[1], 'r:gz') as archive:
    assert archive.pax_headers['comment'] == sys.argv[2]
PY
mkdir -p "$root/source"
tar -xzf "$root/source.tar.gz" -C "$root/source"
release="$root/source/dispatch/dispatch-release"
if [[ "$profile_mode" == core-total ]]; then
    phase=profile-harness
    python3 - "$release/tests/hardware" <<'PYTHON'
from pathlib import Path
import sys

directory = Path(sys.argv[1])

def edit(name, changes):
    path = directory / name
    source = path.read_text()
    for old, new in changes:
        assert source.count(old) == 1, (name, old)
        source = source.replace(old, new)
    path.write_text(source)

edit('dispatch_hardware_ep16.cpp', [
    ('!hybrid || (full && rdmaPercent', '!hybrid || (rdmaPercent'),
    ('sharedEvents=hybrid?', 'sharedEvents=hybrid && full?'),
])
edit('run_dispatch_ep16.py', [
    ("    for core, (offset, count) in enumerate(row['event_ranges']):",
     "    for core, (offset, count) in enumerate(row.get('event_ranges', ())):"),
    ("                export_last_rank(trace, events.read_bytes(), rows[-1], model)",
     "                export_last_rank(trace, events.read_bytes(), rows[-1], model)\n"
     "        elif hybrid:\n"
     "            export_last_rank(trace, b'', rows[-1], model)"),
    ("if (not args.nics or args.port > 64000 or args.tick_hz % 1000\n"
     "                or args.profile_mode == 'core-total'):",
     "if not args.nics or args.port > 64000 or args.tick_hz % 1000:"),
    ('clock frequency divisible by 1000 and full profiling', 'clock frequency divisible by 1000'),
    ("        args.profile_mode = 'full'", "        args.profile_mode = args.profile_mode or 'full'"),
])
PYTHON
fi
phase=runtime-verify
python3 - "$release/third_party/TileXR/include" "$runtime/include" <<'PY'
from pathlib import Path
import sys

vendor, installed = map(Path, sys.argv[1:])
for name in ('tilexr_api.h', 'comm_args.h', 'tilexr_rdma.h', 'tilexr_sdma_types.h',
             'tilexr_rdma_device_types.h', 'tilexr_udma_fullmesh.h'):
    expected = (vendor / name).read_bytes().replace(b'\r\n', b'\n')
    actual = (installed / name).read_bytes().replace(b'\r\n', b'\n')
    assert expected == actual, name
PY
clock_args=()
if [[ -n "$clock_root" ]]; then
    phase=clock-verify
    test -s "$clock_root/clock-source/.ubx-clock-revision"
    test -s "$clock_root/clock-install/include/tilexr_straggler.h"
    clock_args=(-DUBX_BUILD_CLOCK_CALIBRATOR=ON
        "-DUBX_CLOCK_TILEXR_SOURCE=$clock_root/clock-source"
        "-DUBX_CLOCK_TILEXR_INSTALL=$clock_root/clock-install")
fi
phase=build
cmake -S "$release" -B "$root/dispatch-build" -DCMAKE_BUILD_TYPE=Release \
    -DBUILD_TESTING=OFF -DUBX_EP_SIZE=16 -DUBX_BUILD_HARDWARE_TESTS=ON -DTILEXR_INSTALL="$runtime" "${clock_args[@]}"
phase=nda-verify
if ! grep -q '^UBX_HAVE_NDA:INTERNAL=1$' "$root/dispatch-build/CMakeCache.txt"; then
    printf '%s\n' 'error: UBX_HAVE_NDA is disabled. Verify Ascend driver ibv_extend.h and the candidate provider sources.' >&2
    exit 1
fi
phase=build
cmake --build "$root/dispatch-build" -j8
phase=fixture
python3 "$release/testcase/generate_cases.py" --mode ep16 --output "$root/fixtures"
phase=complete
printf '%s\n' "$revision" > "$root/build-revision"
printf '{"built":true}\n' >&3

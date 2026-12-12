"""Inspect the T7 controller host and node-local staging space while compilation runs."""
from concurrent.futures import ThreadPoolExecutor
import json
from connection import connect, execute, inputs

args, nodes = inputs()
check = r"""
LC_ALL=C
for p in /var/tmp /dev/shm; do
    df -Pm "$p" | awk -v p="$p" 'NR==2{print "T7 disk",p,$4,"MiB"}'
done
df -P -m -t ext4 -t xfs -t btrfs 2>/dev/null | awk 'NR>1 && $6 ~ /^\/(mnt|data|scratch|work|home|nvme|local|disk)/{print "T7 local_mount",$6,$4,"MiB"}' | head -20
for f in /var/tmp/tilexr-t7-host-9e2917e9-0f0d98c0fb/build.log /var/tmp/tilexr-t7-host-9e2917e9-0f0d98c0fb/build/src/moonep/combine_ht/tilexr_combine_ht_test; do
    if test -f "$f"; then printf 'T7 build_file %s %s\n' "$f" "$(stat -c %s "$f")"; fi
done
"""
with connect(args) as jump:
    _, out, _ = jump.exec_command("uname -m; command -v python3; python3 --version; command -v mpirun || true; df -Pm /var/tmp | awk 'NR==2 {print $4}'", timeout=8)
    jrows=out.read(512).decode("utf-8","replace").splitlines()
    with ThreadPoolExecutor(max_workers=4) as pool:
        gauges=dict(pool.map(lambda h: (h,execute(jump,h,["bash","-s"],data=check.encode(),timeout=15)),nodes))
print(json.dumps({"jump":jrows,"nodes":gauges},separators=(",",":")))

"""Run the pinned SST image with a private rootfs when Docker is unavailable."""

import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


IMAGE_ID = "19e063d4eebab9785ad24b175ee1567dfb24c1180698f67fe0ab32a731a19cd5"
STORE = Path("/var/lib/docker")

PRIVATE_ROOT = r"""
set -euo pipefail
mount --make-rprivate /
root=$1
work=$2
options=$3
shift 3
mount -t overlay overlay -o "$options" "$root"
mkdir -p "$root/work"
mount --bind "$work" "$root/work"
mount -t proc proc "$root/proc"
mount -t tmpfs -o mode=0755,nosuid tmpfs "$root/dev"
for device in null zero random urandom
do
    touch "$root/dev/$device"
    mount --bind "/dev/$device" "$root/dev/$device"
done
mkdir "$root/dev/shm"
mount -t tmpfs -o mode=1777,size=256m,nosuid,nodev tmpfs "$root/dev/shm"
exec chroot "$root" /usr/bin/setpriv --bounding-set=-all --inh-caps=-all +    --ambient-caps=-all --no-new-privs /usr/bin/env -i "$@"
"""


def image_layers():
    storage = STORE / "image/overlay2"
    data = (storage / "imagedb/content/sha256" / IMAGE_ID).read_bytes()
    if hashlib.sha256(data).hexdigest() != IMAGE_ID:
        raise ValueError("Docker image configuration digest differs from the pinned SST image")
    spec = json.loads(data)
    if spec["architecture"] != "arm64":
        raise ValueError("Expected the arm64 SST image")
    layers = []
    chain = None
    for diff in spec["rootfs"]["diff_ids"]:
        if not re.fullmatch("sha256:[0-9a-f]{64}", diff):
            raise ValueError("Invalid image layer digest")
        if chain is None:
            chain = diff
        else:
            chain = "sha256:" + hashlib.sha256(f"{chain} {diff}".encode()).hexdigest()
        cache = (storage / "layerdb/sha256" / chain.split(":")[1] / "cache-id").read_text().strip()
        if not re.fullmatch("[0-9a-f]{64}", cache):
            raise ValueError("Invalid cache layer ID")
        layer = STORE / "overlay2" / cache / "diff"
        if not layer.is_dir():
            raise FileNotFoundError(layer)
        layers.insert(0, str(layer))
    return layers, spec["config"]["Env"]


def run_image(work, args, log, timeout):
    image = "sha256:" + IMAGE_ID
    with log.open("wb") as output:
        docker = shutil.which("docker")
        if docker:
            check = subprocess.run([docker, "image", "inspect", image], capture_output=True, timeout=10)
            if check.returncode == 0:
                command = [docker, "run", "--rm", "--runtime=ascend", "--network", "none", "--ipc=shareable",
                           "--shm-size=256m", "--mount", f"type=bind,src={work},dst=/work", image, *args]
                result = subprocess.run(command, stdout=output, stderr=subprocess.STDOUT, timeout=timeout)
                return result.returncode, "docker"
        layers, env = image_layers()
        with tempfile.TemporaryDirectory(prefix="tilexr-sst-rootfs-", dir="/opt") as temporary:
            root = Path(temporary)
            for name in ("root", "upper", "scratch"):
                (root / name).mkdir()
            options = f"lowerdir={':'.join(layers)},upperdir={root}/upper,workdir={root}/scratch"
            command = ["unshare", "--mount", "--net", "--ipc", "--uts", "--pid", "--fork", "--kill-child",
                       "bash", "-c", PRIVATE_ROOT, "sst", str(root / "root"), str(work), options,
                       "HOME=/root", "LANG=C.UTF-8", *env, *args]
            result = subprocess.run(command, stdout=output, stderr=subprocess.STDOUT, timeout=timeout)
            return result.returncode, "private-image-rootfs"

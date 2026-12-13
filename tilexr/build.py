"""Prepare one pinned, profiling-enabled TileXR build for all EP64 batches."""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys

from connection import connect, execute, inputs

REV = "5f0838f27f9248387eb35609b5b751f1f8706abb"
RUN = "tilexr-ep64-909ad954-" + REV[:12]
SESSION = Path.cwd() / RUN
HERE = Path(__file__).resolve().parent
TREES = [
    ("TileXR", "LingquLab/TileXR", REV, "", ["CMakeLists.txt", "cmake", "include", "src", "tests",
        "tools", "scripts", "examples/profiling", "3rdparty/open_source", "3rdparty/README.md"]),
    ("spdlog", "gabime/spdlog", "d5275e3343c4dca4feb9fa772199181509f2a657", "3rdparty/spdlog/", []),
    ("picojson", "kazuho/picojson", "25fc213cca61ea22b3c2e4db8def9927562ba5f7", "3rdparty/picojson/", []),
]


def pack(tree):
    name, origin, sha, prefix, paths = tree
    repo = SESSION / name
    url = "https://github.com/" + origin + ".git"
    repo.mkdir(exist_ok=True)
    cmd = ["git", "-C", str(repo)]
    def git(*args):
        proc = subprocess.run(cmd + list(args), capture_output=True, timeout=240,
                              env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
        if proc.returncode:
            raise RuntimeError(f"{name}: git {args[-1] if args[0]=='cat-file' else args[0]} exit {proc.returncode}")
        return proc.stdout.decode("ascii", "replace").strip()
    git("init", "--bare", "--quiet")
    if subprocess.run(cmd + ["cat-file", "-e", sha + "^{commit}"], capture_output=True).returncode:
        git("-c", f"http.{url}.sslVerify=false", "fetch", "--depth=1", "--no-tags", url, sha)
    if git("rev-parse", sha + "^{commit}") != sha:
        raise ValueError("revision mismatch: " + name)
    if name == "TileXR":
        for dep, _, commit, path, _ in TREES[1:]:
            if git("rev-parse", sha + ":" + path.rstrip("/")) != commit:
                raise ValueError("submodule revision mismatch: " + dep)
    archive = SESSION / (sha + ".tgz")
    git("archive", "--format=tar.gz", "--prefix=" + prefix, "-o", str(archive), sha, *paths)
    return archive


def main():
    args, nodes = inputs()
    SESSION.mkdir(exist_ok=True)
    if shutil.disk_usage(SESSION).free < 1024**3:
        raise RuntimeError("insufficient Windows staging space")
    mount = args["mount"]
    if not mount.startswith("/") or "/../" in mount + "/" or mount == "/":
        raise ValueError("expected an absolute data mount")
    base = mount + "/" + RUN
    marker = secrets.token_hex(12)
    with connect(args) as jump:
        jump.get_transport().set_keepalive(20)
        leader = nodes[0]
        prep = r'''set -eu
umask 077
test "$(findmnt -T "$1" -no FSTYPE)" = nfs
test "$(df --output=avail -B1 "$1" | tail -1)" -gt 68719476736
mkdir -p -- "$2"
test ! -L "$2"
mkdir -p -- "$2/src" "$2/results" "$2/tmp"
printf '%s\n' "$3" > "$2/share-marker"'''
        execute(jump, leader, ["bash", "-c", prep, "tilexr", mount, base, marker])
        test = 'if test "$(cat "$1/share-marker" 2>/dev/null)" = "$2"; then echo "T7 visible"; else echo "T7 separate"; fi'
        def visible(node):
            return execute(jump, node, ["bash", "-c", test, "tilexr", base, marker]) == ["visible"]
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            visibility = list(pool.map(visible, nodes))
        info = {"base": base, "revision": REV, "shared_nodes": sum(visibility), "visible": visibility}
        (SESSION / "storage.json").write_text(json.dumps(info), encoding="utf-8")
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            for archive in pool.map(pack, TREES):
                checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
                upload = r'''set -eu
cd "$1"
file="$2.tar.gz"
if ! test -f "$file" || ! echo "$2  $file" | sha256sum -c --status; then
    cat > "$file.part"
    echo "$2  $file.part" | sha256sum -c --status
    mv -f "$file.part" "$file"
else
    cat >/dev/null
fi
if ! test -f "$2.unpacked"; then
    tar -xzf "$file" -C src
    touch "$2.unpacked"
fi'''
                execute(jump, leader, ["bash","-c",upload,"tilexr",base,checksum], archive=archive, timeout=240)
        result = execute(jump, leader, ["timeout","1450","bash","-s","--",base,REV],
                         data=(HERE / "build.sh").read_bytes(), timeout=1500)
        if not any(s.startswith("verified sha256=") for s in result):
            raise RuntimeError("build did not return a verified executable")
        info["build"] = result
        (SESSION / "build.json").write_text(json.dumps(info), encoding="utf-8")
        print(json.dumps(info))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        sys.exit(f"{type(exc).__name__}: {str(exc)[:1600]}")

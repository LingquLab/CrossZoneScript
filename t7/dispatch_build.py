"""Build the pinned dispatch nightly SDK, host executable and AIV object on the leader."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

from connection import connect, execute, inputs

REV = "8d90bdcbc22a820deadccec80914555d83c454c1"
BASE = "/var/tmp/tilexr-dispatch-9e2917e9-" + REV[:12]

def fetch_archive(directory, name, url, revision, prefix, paths):
    repo = directory / name
    subprocess.run(["git", "init", "--quiet", "--bare", str(repo)], check=True, capture_output=True)
    git = ["git", "-C", str(repo)]
    subprocess.run(git + ["-c", "http." + url + ".sslVerify=false", "fetch", "--quiet", "--depth=1", url, revision],
                   env=dict(os.environ, GIT_TERMINAL_PROMPT="0"), check=True, capture_output=True, timeout=200)
    actual = subprocess.check_output(git + ["rev-parse", "FETCH_HEAD"], text=True).strip()
    if actual != revision:
        raise ValueError("Unexpected source revision for " + name)
    archive = directory / (name + ".tar.gz")
    subprocess.run(git + ["archive", "--format=tar.gz", "--prefix=" + prefix, "-o", str(archive), revision, *paths],
                   check=True, capture_output=True)
    return archive

def main():
    args, nodes = inputs()
    script = Path(__file__).with_name("dispatch_build.sh").read_text(encoding="utf-8").encode()
    with connect(args) as jump, tempfile.TemporaryDirectory() as temp:
        jump.get_transport().set_keepalive(20)
        execute(jump, nodes[0], ["mkdir", "-p", BASE + "/src"])
        sources = [
            ("TileXR", "https://github.com/LingquLab/TileXR.git", REV, "",
             ["CMakeLists.txt", "LICENSE", "examples/profiling", "3rdparty/open_source", "include", "src", "tools", "cmake", "scripts"]),
            ("spdlog", "https://github.com/gabime/spdlog.git", "d5275e3343c4dca4feb9fa772199181509f2a657", "3rdparty/spdlog/", []),
            ("picojson", "https://github.com/kazuho/picojson.git", "25fc213cca61ea22b3c2e4db8def9927562ba5f7", "3rdparty/picojson/", []),
        ]
        if args.get("resume_install"):
            execute(jump, nodes[0], ["test", "-s", BASE + "/build/sdk/src/profiling/cmake_install.cmake"])
            sources = [(*sources[0][:-1], ["LICENSE", "examples/profiling"])]
        for item in sources:
            archive = fetch_archive(Path(temp), *item)
            execute(jump, nodes[0], ["tar", "-xzf", "-", "-C", BASE + "/src"], archive=archive, timeout=150)
        result = execute(jump, nodes[0], ["timeout", "1800", "bash", "-s", "--", BASE, REV, nodes[0]], data=script, timeout=1830)
        if "build-complete" not in result:
            raise RuntimeError("Build completion marker missing")
        print(json.dumps({"revision": REV, "directory": BASE, "build": result}))

if __name__ == "__main__":
    main()

"""Fetch pinned build inputs in Windows, then deploy them using SCP."""
import concurrent.futures
import json
import os
import pathlib
import ssl
import sys
import urllib.parse
import urllib.request

from common import ARTIFACTS, BASE, HOSTS, REPO, SHA, digest, emit, remote_python, run, scp, ssh


def main():
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    assert run(["git", "rev-parse", "HEAD"], "source-head", 15, REPO).strip() == SHA
    assert not run(["git", "status", "--porcelain", "--untracked-files=no"], "source-clean", 20, REPO).strip()
    names = ["shmem", "deep_jit", "fmt"]
    run(["git", "-c", "http.sslVerify=false", "submodule", "update", "--init", "--recursive", "--", *["third-party/" + name for name in names]], "fetch-dependencies", 600, REPO)
    manifest = {"revision": SHA, "dependencies": {}, "files": {}}
    for name in names:
        relative = "third-party/" + name
        expected = run(["git", "ls-tree", "HEAD", relative], "pin-" + name, 15, REPO).split()[2]
        actual = run(["git", "rev-parse", "HEAD"], "head-" + name, 15, REPO / relative).strip()
        assert actual == expected
        bundle = ARTIFACTS / (name + ".bundle")
        if not bundle.exists():
            run(["git", "bundle", "create", str(bundle), "HEAD"], "bundle-" + name, 90, REPO / relative)
        manifest["dependencies"][name] = expected
        manifest["files"][bundle.name] = digest(bundle)
    wheels = ARTIFACTS / "wheelhouse"
    wheels.mkdir(exist_ok=True)
    trusted = {"pypi.org", "files.pythonhosted.org"}
    for key in ("PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL"):
        for value in os.environ.get(key, "").split():
            host = urllib.parse.urlsplit(value).hostname
            if host:
                trusted.add(host)
    options = [option for host in sorted(trusted) for option in ("--trusted-host", host)]
    run([sys.executable, "-m", "pip", "download", "--only-binary=:all:", "--disable-pip-version-check", *options, "-r", str(REPO / "requirements-build.txt"), "-d", str(wheels)], "download-build-wheels", 300)
    for path in wheels.glob("*.whl"):
        manifest["files"]["wheelhouse/" + path.name] = digest(path)
    header = ARTIFACTS / "json.hpp"
    if not header.exists():
        url = "https://raw.githubusercontent.com/nlohmann/json/v3.11.3/single_include/nlohmann/json.hpp"
        with urllib.request.urlopen(url, context=ssl._create_unverified_context(), timeout=60) as response:
            content = response.read(2 * 1024 * 1024)
        assert content and b"NLOHMANN_JSON_VERSION_MAJOR" in content
        header.write_bytes(content)
    manifest["files"]["json.hpp"] = digest(header)
    (ARTIFACTS / "inputs.json").write_text(json.dumps(manifest), encoding="utf-8")
    scripts = pathlib.Path(__file__).parent

    def prepare_host(host):
        suffix = host.rsplit(".", 1)[1]
        ssh(host, "mkdir -p " + BASE + "/ops " + BASE + "/inputs", "mkdir-inputs-" + suffix, 25)
        scp(host, ARTIFACTS, BASE + "/inputs/", "scp-inputs-" + suffix, 300, recursive=True)
        scp(host, scripts / "remote_prepare.py", BASE + "/ops/remote_prepare.py", "scp-prepare-script-" + suffix)
        output = remote_python(host, "remote_prepare.py", "prepare-host-" + suffix, 240)
        report = json.loads(output.strip())
        assert report["revision"] == SHA and report["prepared"]
        emit({"host": host, **report})

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(prepare_host, HOSTS))
    emit({"phase": "prepare", "completed": True, "download_certificate_policy": "command-local bypass for Git dependency downloads, pip download hosts and raw.githubusercontent.com only"})


if __name__ == "__main__":
    main()

"""Prepare pinned candidate archives and an offline native AArch64 GCC 14 bundle."""
import concurrent.futures
import hashlib
import io
import json
import os
from pathlib import Path
import ssl
import subprocess
import tarfile
import time
import urllib.request
from prepare_843 import GIT, ENV, ROOT, REV

bundle = ROOT / "offline-build"
bundle.mkdir(exist_ok=True)
packages = bundle / "packages"
packages.mkdir(exist_ok=True)


def progress(stage):
    (bundle / "progress.json").write_text(json.dumps(dict(stage=stage, npu_workload_started=False)))


def download(url, path, expected=None, limit=400 * 1024**2):
    if path.is_file() and expected and hashlib.sha256(path.read_bytes()).hexdigest() == expected:
        return
    deadline = time.monotonic() + 150
    partial = path.with_suffix(path.suffix + ".partial")
    try:
        # Authorized command-local bypass for the green download proxy.
        with urllib.request.urlopen(url, timeout=30, context=ssl._create_unverified_context()) as response:
            size = 0
            with partial.open("wb") as out:
                while chunk := response.read(1024 * 1024):
                    size += len(chunk)
                    assert size <= limit and time.monotonic() < deadline, "Download limit exceeded"
                    out.write(chunk)
        if expected:
            assert hashlib.sha256(partial.read_bytes()).hexdigest() == expected, "Package checksum mismatch"
        partial.replace(path)
    except Exception as exc:
        raise RuntimeError("Dependency download failed: " + type(exc).__name__) from None


def git(*args):
    p = subprocess.run([GIT, "-c", "core.longpaths=true", *args], capture_output=True,
                       timeout=90, env=ENV)
    assert p.returncode == 0, "Candidate archive or identity verification failed"
    return p.stdout


def main():
    progress("verify_source")
    repo = ROOT / "candidate"
    assert git("-C", str(repo), "rev-parse", "HEAD").decode().strip() == REV
    assert not git("-C", str(repo), "status", "--porcelain").strip()
    submodules = {"deep-jit": "18fe520b0473fc45d32d2f0e86923da707de19ab",
                  "magic_enum": "b233b96e49d371bad00300f59b5ba581100b8745"}
    archives = [git("-C", str(repo), "archive", "--format=tar", REV)]
    for name, revision in submodules.items():
        assert git("-C", str(repo / "third-party" / name), "rev-parse", "HEAD").decode().strip() == revision
        archives.append(git("-C", str(repo / "third-party" / name), "archive", "--format=tar",
                            "--prefix=third-party/" + name + "/", revision))
    source = bundle / "source.tar.gz"
    with tarfile.open(source, "w:gz") as out:
        for body in archives:
            with tarfile.open(fileobj=io.BytesIO(body)) as archive:
                for member in archive:
                    assert not Path(member.name).is_absolute() and ".." not in Path(member.name).parts
                    if member.isfile():
                        out.addfile(member, archive.extractfile(member))
                    elif member.isdir():
                        out.addfile(member)
                    elif member.issym():
                        raise AssertionError("Candidate archive contains a symlink; inspect before deploying")
    progress("download_bootstrap")
    windows_archive = bundle / "micromamba-win.tar.bz2"
    download("https://micro.mamba.pm/api/micromamba/win-64/latest", windows_archive, limit=32 * 1024**2)
    executable = bundle / "micromamba.exe"
    with tarfile.open(windows_archive) as archive:
        executable.write_bytes(archive.extractfile("Library/bin/micromamba.exe").read())
    linux_archive = bundle / "micromamba-linux.tar.bz2"
    download("https://micro.mamba.pm/api/micromamba/linux-aarch64/latest", linux_archive, limit=32 * 1024**2)
    progress("solve_gcc14")
    env = dict(os.environ, CONDA_OVERRIDE_GLIBC="2.38", CONDA_OVERRIDE_LINUX="5.10",
               MAMBA_REMOTE_MAX_RETRIES="0")
    command = [str(executable), "--no-rc", "create", "--dry-run", "--json", "--ssl-verify", "false",
               "--platform", "linux-aarch64", "--override-channels", "-c",
               "https://conda.anaconda.org/conda-forge", "-r", str(bundle / "solver-cache"),
               "-p", str(bundle / "solver-prefix"), "gcc_impl_linux-aarch64=14", "gxx_impl_linux-aarch64=14"]
    p = subprocess.run(command, capture_output=True, timeout=300, env=env)
    (bundle / "solver.stdout").write_bytes(p.stdout)
    (bundle / "solver.stderr").write_bytes(p.stderr)
    assert p.returncode == 0, "GCC 14 dependency solver failed; inspect saved solver output"
    solved = json.loads(p.stdout.decode("utf-8-sig"))
    assert solved.get("success") is True
    records = solved["actions"]["LINK"]
    assert records and len(records) <= 40
    assert all(record.get("sha256") and record.get("url", "").startswith("https://conda.anaconda.org/") for record in records)
    assert sum(record.get("size", 0) for record in records) < 800 * 1024**2
    progress("download_packages")

    def fetch(record):
        name = record.get("fn") or record["url"].rsplit("/", 1)[1]
        assert Path(name).name == name
        download(record["url"], packages / name, record["sha256"])
        return dict(name=record["name"], version=record["version"], filename=name,
                    sha256=record["sha256"], md5=record.get("md5"))

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        verified = list(pool.map(fetch, records))
    manifest = dict(revision=REV, submodules=submodules, packages=verified,
                    source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                    linux_bootstrap_sha256=hashlib.sha256(linux_archive.read_bytes()).hexdigest(),
                    tls_bypass="command-local for micro.mamba.pm and conda.anaconda.org download requests",
                    npu_workload_started=False)
    (bundle / "toolchain-manifest.json").write_text(json.dumps(manifest, indent=2))
    package = ROOT / "offline-build.tar"
    with tarfile.open(package, "w") as out:
        for path in [source, linux_archive, bundle / "toolchain-manifest.json", *sorted(packages.iterdir())]:
            assert path.is_file() and not path.name.endswith(".partial")
            out.add(path, arcname=str(path.relative_to(bundle)))
    progress("ready_to_transfer")
    print(json.dumps(dict(revision=REV, stage="ready_to_transfer", archive=str(package),
                          bytes=package.stat().st_size, sha256=hashlib.sha256(package.read_bytes()).hexdigest(),
                          packages=verified, npu_workload_started=False)))


if __name__ == "__main__":
    main()

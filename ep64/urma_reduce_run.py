import json
import shlex
import subprocess
import tarfile

import resume as r

REV = "24bc7df6a89daed9d7f5ac25b3092ef164d0216c"
REPOSITORIES = [
    ("candidate", "https://github.com/sixer567/DeepGEMM-Ascend-public.git", REV),
    ("deep-jit", "https://github.com/deepseek-ai/DeepJIT.git", "18fe520b0473fc45d32d2f0e86923da707de19ab"),
    ("magic_enum", "https://github.com/Neargye/magic_enum.git", "b233b96e49d371bad00300f59b5ba581100b8745"),
]


def archive_one(spec):
    name, url, revision = spec
    repo = r.job / ("git-" + name)
    repo.mkdir(exist_ok=True)

    def git(*args):
        return subprocess.run(["git", "-C", str(repo), *args], check=True,
                              capture_output=True, timeout=180).stdout

    git("init", "--quiet")
    git("fetch", "--quiet", "--depth=1", "--no-tags", url, revision)
    assert git("rev-parse", "FETCH_HEAD").decode().strip() == revision, name
    path = r.job / (name + ".tar.gz")
    path.write_bytes(git("archive", "--format=tar.gz", "--prefix=" + name + "/", revision))
    return name, path


def archive():
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=3) as workers:
        files = list(workers.map(archive_one, REPOSITORIES))
    package = r.job / "source-with-deps.tar.gz"
    with tarfile.open(package, "w:gz") as out:
        with tarfile.open(files[0][1]) as main:
            prefix = main.getmembers()[0].name.split("/")[0]
            for entry in main:
                out.addfile(entry, main.extractfile(entry) if entry.isfile() else None)
        for name, path in files[1:]:
            with tarfile.open(path) as dep:
                for entry in dep:
                    parts = entry.name.split("/", 1)
                    if len(parts) != 2 or not parts[1].startswith("include/"):
                        continue
                    if entry.isfile():
                        entry.name = prefix + "/third-party/" + name + "/" + parts[1]
                        out.addfile(entry, dep.extractfile(entry))
    return package


SPACE = """set -e
for d in /tmp /dev/shm; do
    free=$(df -Pm "$d" | awk 'NR==2 {print $4}')
    if [ "$free" -ge 4096 ]; then
        printf '%s\\n' "$d"
        exit 0
    fi
done
exit 1
"""

# Both dependencies in the archive are already pinned and unpacked in the target.
BUILD = r.BUILD.replace('    cp -a "$source_dir/third-party/$dep/include" "third-party/$dep/"',
                        '    test -d "third-party/$dep/include"')
BUILD = BUILD.replace('export PATH=', 'export PYTHONDONTWRITEBYTECODE=1 PATH=')
PROBE = """from pathlib import Path
import deep_gemm
assert Path(deep_gemm._C.__file__).resolve().parent == Path.cwd() / 'deep_gemm'
print('extension_available')
"""
OFFLINE = """set -eo pipefail
cd "$1"
source "$2" >/dev/null
mkdir -p offline-compile
cat > offline-compile/check.asc <<'EOF'
#include <deep_gemm/mega_moe.hpp>
static void __instantiate() {
    constexpr deep_gemm::mega_moe::layout::Config c{64,384,1,BS,6,5120,2304};
    auto fn = reinterpret_cast<void*>(&deep_gemm::mega_moe::mega_moe_impl<64,384,1,BS,6,5120,2304,
        true,c.get_num_max_progress_blocks(),bfloat16_t,false,false,0,(BS<=32),6,BS,5120>);
}
EOF
for bs in 32 64 128 256 512 1024; do
    "$ASCEND_HOME_PATH/bin/bisheng" -O2 --npu-arch=dav-3510 --cce-aicore-only \
        -mllvm -enable-hiipu-vf-loop-unroll -mllvm -cce-aicore-dcpreload-args=false \
        --cce-disable-vf-stack-reserved-ubuf -std=c++17 -DDEEP_GEMM_COMBINE_URMA=1 -DBS="$bs" \
        -I"$PWD/deep_gemm/include" -I"$ASCEND_HOME_PATH/$(uname -m)-linux/asc/include/adv_api" \
        offline-compile/check.asc -o "offline-compile/bs$bs.o" > "offline-compile/bs$bs.log" 2>&1 ||
        { grep -m 4 'error:' "offline-compile/bs$bs.log"; exit 1; }
done
"""


def main():
    assert r.candidate == REV
    assert r.tokens == [32, 64, 128, 256, 512, 1024]
    assert r.hosts == ["7.248.102." + str(i) for i in range(57, 65)]
    assert r.cfg["container"] == "deepep_test"
    r.cfg.update(check_before_timing=False)
    r.record("downloading-pinned-source")
    package = archive()
    r.client = r.connect()
    try:
        locations = r.checked("scratch-check", r.many(lambda i: r.run_node(i, r.docker(SPACE), 30)))
        paths = {}
        for i, out in enumerate(locations):
            location = out.strip().splitlines()[-1]
            assert location in ("/tmp", "/dev/shm")
            work = location + "/dg-" + r.cfg["run"]
            paths[str(i)] = dict(tmpdir=work + "/tmp", output=work + "/results",
                                  checkouts={"urma-reduce": work + "/src"},
                                  caches={"urma-reduce": work + "/jit"})
        r.cfg["worker_paths"] = paths
        r.st["worker_paths"] = paths
        incoming = "/tmp/dg-" + r.cfg["run"] + "-source.tar.gz"
        with r.client.open_sftp() as sftp:
            sftp.put(str(package), incoming)
        r.record("building-and-distributing")
        def build(i):
            paths_i = paths[str(i)]
            dst = paths_i["checkouts"]["urma-reduce"]
            tmp = paths_i["tmpdir"]
            command = "\n".join([
                "set -e", "mkdir -p " + r.q(tmp), "export TMPDIR=" + r.q(tmp),
                shlex.join(["bash", "-c", BUILD, "build", dst, dst, r.cfg["python"], r.cfg["cann"]]),
                "cd " + r.q(dst), r.runtime_env,
                shlex.join([r.cfg["python"], "-c", PROBE]),
                shlex.join([r.cfg["python"], "-c", r.VERIFY_HEADER, r.cfg["kernel_sha256"]]),
            ])
            return r.run_node(i, r.docker(command, True), 2400, incoming)
        r.checked("candidate-build", r.many(build))
        r.record("offline-kernel-compile")
        dst = paths["0"]["checkouts"]["urma-reduce"]
        command = shlex.join(["bash", "-c", OFFLINE, "compile", dst, r.cfg["cann"]])
        r.checked("offline-kernel-compile", [r.run_node(0, r.docker(command), 1200)])
        r.record("built", {"workers": 8, "offline_compiled_bs": r.tokens})
        # sample() checks all 64 cards in parallel at five-second intervals.
        r.sample("latency", None, r.tokens, "urma-reduce",
                 checkout=dst, kernel_sha256=r.cfg["kernel_sha256"])
        r.record("complete")
        print(json.dumps({key: r.st[key] for key in (
            "candidate", "base", "stage", "latency_us", "correctness")}))
    except Exception:
        if not r.st["stage"].startswith("failed:"):
            r.record("failed:" + r.st["stage"])
        raise
    finally:
        r.client.close()


if __name__ == "__main__":
    main()


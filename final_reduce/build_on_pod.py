"""Stage pinned source and dependencies and compile the benchmark extension on node 0."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import tarfile

from pod_probe import run_jump

REV = '7cbde1b2080ff23eac3cfc1ac9e84dbf10784f7d'
ROOT = '/workspace/final-reduce-6989'
DEPS = [('third-party/deep-jit', 'deepseek-ai/DeepJIT'), ('third-party/magic_enum', 'Neargye/magic_enum')]


def git(repo, *cmd):
    result = subprocess.run(['git', '-C', str(repo), *cmd], capture_output=True, timeout=110,
                            env=dict(os.environ, GIT_TERMINAL_PROMPT='0'))
    if result.returncode:
        raise SystemExit('GIT_FAILED ' + repo.name + ' ' + cmd[0])
    return result.stdout.decode().strip()


def archive(repo, url, revision, output, prefix, subdir=None):
    repo.mkdir(exist_ok=True)
    git(repo, 'init', '-q')
    probe = subprocess.run(['git', '-C', str(repo), 'cat-file', '-e', revision+'^{commit}'], capture_output=True)
    if probe.returncode:
        git(repo, 'fetch', '--depth=1', 'https://github.com/' + url + '.git', revision)
    git(repo, 'archive', '--format=tar', '-o', str(output), '--prefix='+prefix, revision,
        *([subdir] if subdir else []))


def in_container(args, cmd, **kwargs):
    remote = shlex.join(['docker', 'exec', '-i', 'deepep_test', 'bash', '-lc', cmd])
    return run_jump(args, shlex.join(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
                                      'root@' + args['nodes'][0], remote]), **kwargs)


BUILD = r"""
set -eo pipefail
root=/workspace/final-reduce-6989
cd "$root/src"
if [[ -f /opt/deepgemm-ep64/etc/worker-env.sh ]]; then
    source /opt/deepgemm-ep64/etc/worker-env.sh
elif [[ -f /usr/local/Ascend/ascend-toolkit/set_env.sh ]]; then
    source /usr/local/Ascend/ascend-toolkit/set_env.sh
elif [[ -f /usr/local/Ascend/cann/set_env.sh ]]; then
    source /usr/local/Ascend/cann/set_env.sh
fi
for py in "${EP64_PYTHON:-python3}" python3 /usr/local/python3.12.13/bin/python3.12 /usr/local/bin/python3.11; do
    if command -v "$py" >/dev/null && "$py" -c 'import torch, torch_npu' >"$root/import.log" 2>&1; then break; fi
    py=""
done
if [[ -z "$py" ]]; then echo NO_TORCH_NPU_INTERPRETER; exit 0; fi
toolchain=${ASCEND_HOME_PATH:-${ASCEND_TOOLKIT_HOME:-/usr/local/Ascend/ascend-toolkit/latest}}/tools/hcc/bin/$(uname -m)-target-linux-gnu
if [[ -z ${CXX:-} && -x "$toolchain-g++" ]] && ! c++ -std=c++20 -E -x c++ - >/dev/null 2>&1 <<< '#include <format>'; then
    export CXX="$toolchain-g++" CC="$toolchain-gcc"
    if [[ -f /usr/include/elfutils/libdwfl.h ]]; then export CPATH="${CPATH:+$CPATH:}/usr/include"; fi
fi
ext=$("$py" -c 'import sysconfig; print("_C"+sysconfig.get_config_var("EXT_SUFFIX"))')
if ! DG_USE_LOCAL_VERSION=0 MAX_JOBS=2 "$py" setup.py build_ext --build-lib "$root/lib" --build-temp "$root/obj" >"$root/build.log" 2>&1; then
    echo BUILD_FAILED
    grep -iE 'fatal error:|error:|ModuleNotFoundError|RuntimeError|not found|No such file' "$root/build.log" | cut -c1-300 | tail -4 || true
    exit 0
fi
mapfile -t libs < <(find "$root/lib" -name "$ext" -type f)
test "${#libs[@]}" = 1
ln -sfn "${libs[0]}" "deep_gemm/$ext"
export PYTHONPATH="$PWD:${PYTHONPATH:-}"
if ! "$py" -c 'from pathlib import Path; import deep_gemm, torch, torch_npu; assert Path(deep_gemm.__file__).resolve().parent==Path.cwd()/"deep_gemm"; assert Path(deep_gemm._C.__file__).samefile(next(Path("deep_gemm").glob("_C*.so"))); print(torch.__version__,torch_npu.__version__)' >"$root/import.log" 2>&1; then
    echo EXTENSION_IMPORT_FAILED
    tail -n 1 "$root/import.log" | cut -c1-300
    exit 0
fi
command -v "$py" >"$root/python.txt"
echo "BUILD_AND_IMPORT_OK $(sha256sum "${libs[0]}" | cut -d' ' -f1)"
"""


def make_bundle(revision=REV):
    cache = Path.cwd() / 'reduce-6989-package'
    cache.mkdir(exist_ok=True)
    archive(cache/'repo', 'WUHUastronaut/DeepGEMM-Ascend-public', revision, cache/'source.tar', '')
    parts = [cache/'source.tar']
    for path, repo in DEPS:
        pin = git(cache/'repo', 'rev-parse', revision+':'+path)
        name = path.split('/')[-1]
        part = cache/(name+'.tar')
        archive(cache/name, repo, pin, part, path+'/', 'include')
        parts.append(part)
    bundle = cache/'sources.tgz'
    with tarfile.open(bundle, 'w:gz') as out:
        for part in parts:
            with tarfile.open(part) as src:
                for member in src:
                    out.addfile(member, src.extractfile(member) if member.isfile() else None)
    digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
    return bundle,digest


def stage_and_build(args, bundle, digest, root=ROOT, revision=REV):
    stage = ('set -eu; mkdir -p '+root+'/src; cd '+root+'; cat > sources.tgz; '
             'echo "'+digest+'  sources.tgz" | sha256sum -c - >/dev/null; '
             'tar xzf sources.tgz -C src; echo '+revision+' > revision.txt; echo SOURCE_OK')
    with bundle.open('rb') as stream:
        res = in_container(args, stage, input_file=stream, timeout=240)
    assert 'SOURCE_OK' in res
    result = in_container(args, 'timeout -k 10 680 bash -c '+shlex.quote(BUILD.replace(ROOT,root)), timeout=710)
    if 'BUILD_AND_IMPORT_OK' not in result:
        raise SystemExit('source verified at '+revision+'; '+result.strip()[-1300:])
    print(revision, result.strip())


def build(args):
    stage_and_build(args,*make_bundle())


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    build(args)

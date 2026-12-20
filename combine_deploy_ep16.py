"""Deploy the pinned Combine source to the two user-authorized POD3 hosts.

Run on the green Windows bridge. No NPU kernels, installs or existing-checkout
updates are performed. Raw command output remains in the green task directory.
"""
from pathlib import Path
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import tarfile

REVISION = "56ba20237be196b37ce9efb059483ab1669f0c3c"
BRANCH = "codex/megamoe-pooled-combine"
ORIGIN = "https://github.com/LingquLab/DeepGEMM-Ascend.git"
HOSTS = ("7.248.102.61", "7.248.102.62")
DESTINATION = "/home/cyj/DeepGEMM-Ascend-combine-" + REVISION[:12]
KEY = "C:/Users/c00838614/.ssh/codex_tilexr_ep_demo_ed25519"
LOG = Path.cwd() / "combine-deploy-commands.log"
REPORT = Path.cwd() / "combine-deploy-summary.json"


class StepFailure(Exception):
    pass


def run(label, argv, timeout, source=None, cwd=None):
    try:
        result = subprocess.run(
            argv, stdin=source if source is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
            cwd=cwd, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    except subprocess.TimeoutExpired:
        raise StepFailure(label + ":TIMEOUT_STATE_REQUIRES_CHECK") from None
    except OSError:
        raise StepFailure(label + ":START_FAILED") from None
    with LOG.open("ab") as log:
        log.write(("\nSTEP " + label + "\n").encode())
        log.write(result.stdout + result.stderr)
    if result.returncode:
        categories = re.findall(rb'CZD_ERROR ([A-Z_]+)', result.stderr)
        reason = categories[-1].decode() if categories else "EXIT_" + str(result.returncode)
        raise StepFailure(label + ":" + reason)
    return result.stdout.decode("utf-8", errors="replace")


def remote(ssh, host, script, timeout, source=None):
    common = ["-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
              "-o", "ConnectTimeout=8", "-o", "ConnectionAttempts=1",
              "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=3"]
    inner = shlex.join(["ssh", *common, "root@" + host,
                        "bash -lc " + shlex.quote(script)])
    return run(host, [ssh, "-p", "8120", "-i", KEY, "-o", "IdentitiesOnly=yes",
                      *common, "root@7.221.134.132", inner], timeout, source)


def verify_candidate(git, repository, tip):
    # Honor the explicitly requested immutable commit even if the branch moves.
    # The single-branch clone must contain it in the selected branch's history.
    if not re.fullmatch('[0-9a-f]{40}', REVISION):
        raise StepFailure('INVALID_CANDIDATE_REVISION')
    try:
        resolved = run('candidate-object', [git, '--git-dir', str(repository),
                       'rev-parse', '--verify', REVISION+'^{commit}'], 15).strip()
        if resolved != REVISION:
            raise StepFailure('CANDIDATE_OBJECT_MISMATCH')
        run('candidate-ancestry', [git, '--git-dir', str(repository),
            'merge-base', '--is-ancestor', REVISION, tip], 15)
    except StepFailure:
        raise StepFailure('CANDIDATE_NOT_ON_SELECTED_BRANCH') from None


PREFLIGHT = r'''set -eu
test -d /home/cyj
test -w /home/cyj
command -v python3 >/dev/null
python3 - <<'PY'
import glob, json, os, re, shutil, subprocess
from pathlib import Path
devices = [p for p in glob.glob('/dev/davinci[0-9]*') if re.fullmatch(r'/dev/davinci[0-9]+', p)]
info = {'arch': os.uname().machine, 'device_nodes': len(devices),
        'git_available': bool(shutil.which('git')), 'npu_smi': bool(shutil.which('npu-smi')), 'bisheng_on_path': bool(shutil.which('bisheng'))}
if info['npu_smi']:
    try:
        result = subprocess.run(['npu-smi', 'info', '-l'], capture_output=True, text=True, timeout=12)
        match = re.search(r'Total\s*Count\s*:\s*(\d+)', result.stdout, re.I)
        info['npu_reported_count'] = int(match.group(1)) if match else None
    except (OSError, subprocess.TimeoutExpired):
        info['npu_reported_count'] = None
candidates = [os.environ.get('ASCEND_HOME_PATH', ''), '/usr/local/Ascend/ascend-toolkit/latest',
              '/usr/local/Ascend/cann', '/usr/local/Ascend/latest']
info['cann_roots'] = sorted({p for p in candidates if p and Path(p).is_dir()})
info['tilexr_env_configured'] = bool(os.environ.get('TILEXR_INCLUDE_DIR'))
info['tilexr_roots'] = [p for p in ['/home/cyj/TileXR', '/home/cyj/tilexr'] if Path(p).is_dir()]
print('CZD_PREFLIGHT ' + json.dumps(info, sort_keys=True))
PY
'''


SNAPSHOT_INSTALL = r'''import hashlib, json, os, shutil, sys, tarfile, tempfile
from pathlib import Path, PurePosixPath
settings = json.loads(SETTINGS_JSON_LITERAL)
destination = Path(settings['destination'])
manifest_name = '.combine-deployment.json'
def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(1048576), b''):
            h.update(chunk)
    return h.hexdigest()
def verify(root, record):
    assert record['commit'] == settings['commit'], 'COMMIT_MISMATCH'
    assert record['archive_sha256'] == settings['archive_sha256'], 'ARCHIVE_MISMATCH'
    files = record['files']
    assert hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest() == settings['manifest_sha256'], 'MANIFEST_MISMATCH'
    actual = set()
    for path in root.rglob('*'):
        assert not path.is_symlink(), 'UNEXPECTED_SYMLINK'
        if path.is_file() and path != root / manifest_name:
            relative = path.relative_to(root).as_posix()
            actual.add(relative)
            assert relative in files and digest(path) == files[relative], 'SOURCE_MODIFIED'
    assert actual == set(files), 'FILE_SET_MISMATCH'
def install():
    if os.path.lexists(destination):
        assert destination.is_dir() and not destination.is_symlink(), 'DESTINATION_OCCUPIED'
        record = json.loads((destination / manifest_name).read_text())
        verify(destination, record)
        print('CZD_DEPLOY ALREADY_PRESENT')
        return
    stage = Path(tempfile.mkdtemp(prefix='.combine-deploy-56ba20237be1.', dir=destination.parent))
    try:
        payload = stage / 'source.tar'
        with payload.open('wb') as output:
            shutil.copyfileobj(sys.stdin.buffer, output)
        assert digest(payload) == settings['archive_sha256'], 'TRANSFER_HASH_MISMATCH'
        tree = stage / 'source'
        tree.mkdir()
        with tarfile.open(payload, 'r:') as archive:
            for member in archive:
                relative = PurePosixPath(member.name)
                assert not relative.is_absolute() and '..' not in relative.parts, 'UNSAFE_ARCHIVE_PATH'
                assert member.isdir() or member.isfile(), 'UNSUPPORTED_ARCHIVE_ENTRY'
                target = tree.joinpath(*relative.parts)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.extractfile(member) as source, target.open('xb') as output:
                        shutil.copyfileobj(source, output)
                    target.chmod(member.mode & 0o777)
        files = {path.relative_to(tree).as_posix(): digest(path)
                 for path in tree.rglob('*') if path.is_file()}
        record = {**settings, 'files': files, 'deployment_kind': 'source_snapshot',
                  'git_metadata_present': False}
        (tree / manifest_name).write_text(json.dumps(record, sort_keys=True, indent=2))
        verify(tree, record)
        owner = destination.parent.stat()
        for path in [tree, *tree.rglob('*')]:
            os.chown(path, owner.st_uid, owner.st_gid)
        assert not os.path.lexists(destination), 'DESTINATION_OCCUPIED'
        os.rename(tree, destination)
        verify(destination, record)
        print('CZD_DEPLOY CREATED')
    finally:
        shutil.rmtree(stage)
try:
    install()
except Exception as error:
    category = str(error) if isinstance(error, AssertionError) else type(error).__name__.upper()
    print('CZD_ERROR ' + category, file=sys.stderr)
    sys.exit(1)
'''


def main():
    ssh = shutil.which("ssh")
    git = shutil.which("git")
    if not ssh or not git or not Path(KEY).is_file():
        raise StepFailure("GREEN_SSH_GIT_OR_KEY_UNAVAILABLE")
    results = []
    for host in HOSTS:
        output = remote(ssh, host, PREFLIGHT, 35)
        records = [line[len("CZD_PREFLIGHT "):] for line in output.splitlines()
                   if line.startswith("CZD_PREFLIGHT ")]
        if len(records) != 1:
            raise StepFailure(host + ":PREFLIGHT_RESULT_MISSING")
        results.append({"host": host, "environment": json.loads(records[0])})

    # Export tracked source at the verified Git commit on green. Target hosts
    # need neither Git nor GitHub credentials; dependencies remain separate.
    with tempfile.TemporaryDirectory(prefix="combine-deploy-", dir=Path.cwd()) as temporary:
        root = Path(temporary)
        repository, archive = root / "candidate.git", root / "candidate.tar"
        run("candidate-clone", [git, "clone", "--quiet", "--bare", "--single-branch",
                                "--branch", BRANCH, ORIGIN, str(repository)], 150)
        tip = run("candidate-tip", [git, "--git-dir", str(repository), "rev-parse", "HEAD"], 15).strip()
        verify_candidate(git, repository, tip)
        run("candidate-archive", [git, "-c", "core.autocrlf=false", "-c", "core.eol=lf",
                                  "--git-dir", str(repository), "archive", "--format=tar",
                                  "--output=" + str(archive), REVISION], 45)
        archive_hash = hashlib.sha256(archive.read_bytes()).hexdigest()
        with tarfile.open(archive, 'r:') as contents:
            files = {member.name: hashlib.sha256(contents.extractfile(member).read()).hexdigest()
                     for member in contents.getmembers() if member.isfile()}
        settings = {'commit': REVISION, 'branch': BRANCH, 'origin': ORIGIN,
                    'destination': DESTINATION, 'archive_sha256': archive_hash,
                    'manifest_sha256': hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()}
        program = SNAPSHOT_INSTALL.replace('SETTINGS_JSON_LITERAL', repr(json.dumps(settings)))
        # Keep multiline Python out of the Windows/two-hop SSH command line.
        # One framed stdin stream carries its UTF-8 bytes followed by the tar.
        loader = 'import sys;exec(sys.stdin.buffer.read(int(sys.stdin.buffer.readline())))'
        command = 'python3 -c ' + shlex.quote(loader)
        packet = root / 'install.packet'
        program_bytes = program.encode('utf-8')
        with packet.open('wb') as output, archive.open('rb') as source:
            output.write(str(len(program_bytes)).encode('ascii') + b'\n')
            output.write(program_bytes)
            shutil.copyfileobj(source, output)
        for result in results:
            try:
                with packet.open("rb") as source:
                    output = remote(ssh, result["host"], command, 100, source)
                markers = [line for line in output.splitlines() if line.startswith("CZD_DEPLOY ")]
                if len(markers) != 1 or markers[0] not in ("CZD_DEPLOY CREATED", "CZD_DEPLOY ALREADY_PRESENT"):
                    raise StepFailure("DEPLOYMENT_RESULT_MISSING")
                result.update(status=markers[0].split()[1], path=DESTINATION,
                              commit=REVISION, branch=BRANCH, source_manifest_verified=True,
                              deployment_kind="source_snapshot", files=len(files), archive_sha256=archive_hash)
            except StepFailure as error:
                result.update(status="FAIL", reason=str(error))

    report = {"hosts": results, "tests_run": False, "dependencies_installed": False}
    REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    failed = any(result.get("status") == "FAIL" for result in results)
    print(json.dumps(report, sort_keys=True), file=sys.stderr if failed else sys.stdout)
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except StepFailure as error:
        print("DEPLOY_BLOCKED " + str(error) + "; no unreported success is claimed", file=sys.stderr)
        sys.exit(1)

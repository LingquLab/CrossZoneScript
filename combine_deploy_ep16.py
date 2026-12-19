"""Deploy the pinned Combine source to the two user-authorized POD3 hosts.

Run on the green Windows bridge. No NPU kernels, installs or existing-checkout
updates are performed. Raw command output remains in the green task directory.
"""
from pathlib import Path
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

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
        raise StepFailure(label + ":EXIT_" + str(result.returncode))
    return result.stdout.decode("utf-8", errors="replace")


def remote(ssh, host, script, timeout, source=None):
    common = ["-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
              "-o", "ConnectTimeout=8", "-o", "ConnectionAttempts=1",
              "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=3"]
    inner = shlex.join(["ssh", *common, "root@" + host,
                        "bash -lc " + shlex.quote(script)])
    return run(host, [ssh, "-p", "8120", "-i", KEY, "-o", "IdentitiesOnly=yes",
                      *common, "root@7.221.134.132", inner], timeout, source)


PREFLIGHT = r'''set -eu
test -d /home/cyj
test -w /home/cyj
command -v git >/dev/null
command -v python3 >/dev/null
python3 - <<'PY'
import glob, json, os, re, shutil, subprocess
from pathlib import Path
devices = [p for p in glob.glob('/dev/davinci[0-9]*') if re.fullmatch(r'/dev/davinci[0-9]+', p)]
info = {'arch': os.uname().machine, 'device_nodes': len(devices),
        'npu_smi': bool(shutil.which('npu-smi')), 'bisheng_on_path': bool(shutil.which('bisheng'))}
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


DEPLOY = r'''set -eu
dest=DESTINATION_VALUE
revision=REVISION_VALUE
branch=BRANCH_VALUE
origin=ORIGIN_VALUE
check_checkout() {
    test -d "$dest/.git"
    test "$(git -C "$dest" rev-parse HEAD)" = "$revision"
    test "$(git -C "$dest" symbolic-ref --short HEAD)" = "$branch"
    test "$(git -C "$dest" remote get-url origin)" = "$origin"
    test -z "$(git -C "$dest" status --porcelain)"
    test -f "$dest/tests/megamoe_pooled/run_combine.sh"
    test -f "$dest/docs/specs/megamoe-pooled/05-combine-validation.md"
}
if test -e "$dest" || test -L "$dest"; then
    check_checkout
    printf 'CZD_DEPLOY ALREADY_PRESENT\n'
    exit 0
fi
stage=$(mktemp -d /home/cyj/.combine-deploy-56ba20237be1.XXXXXX)
trap 'rm -rf -- "$stage"' EXIT
cat > "$stage/source.bundle"
git clone --quiet --single-branch --branch "$branch" "$stage/source.bundle" "$stage/repo"
git -C "$stage/repo" remote set-url origin "$origin"
test "$(git -C "$stage/repo" rev-parse HEAD)" = "$revision"
test -z "$(git -C "$stage/repo" status --porcelain)"
chown -R --reference=/home/cyj "$stage/repo"
mv -T -n -- "$stage/repo" "$dest"
test ! -e "$stage/repo"
check_checkout
printf 'CZD_DEPLOY CREATED\n'
'''
for name, value in [("DESTINATION_VALUE", DESTINATION), ("REVISION_VALUE", REVISION),
                    ("BRANCH_VALUE", BRANCH), ("ORIGIN_VALUE", ORIGIN)]:
    DEPLOY = DEPLOY.replace(name, shlex.quote(value))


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

    # Transfer only public candidate Git objects from blue through green. Hosts
    # need no GitHub credentials or direct outbound GitHub access.
    with tempfile.TemporaryDirectory(prefix="combine-deploy-", dir=Path.cwd()) as temporary:
        root = Path(temporary)
        repository, bundle = root / "candidate.git", root / "candidate.bundle"
        run("candidate-clone", [git, "clone", "--quiet", "--bare", "--single-branch",
                                "--branch", BRANCH, ORIGIN, str(repository)], 150)
        tip = run("candidate-tip", [git, "--git-dir", str(repository), "rev-parse", "HEAD"], 15).strip()
        if tip != REVISION:
            raise StepFailure("BRANCH_ADVANCED_REPIN_REQUIRED")
        run("candidate-bundle", [git, "--git-dir", str(repository), "bundle", "create",
                                 str(bundle), "refs/heads/" + BRANCH], 45)
        for result in results:
            try:
                with bundle.open("rb") as source:
                    output = remote(ssh, result["host"], DEPLOY, 100, source)
                markers = [line for line in output.splitlines() if line.startswith("CZD_DEPLOY ")]
                if len(markers) != 1 or markers[0] not in ("CZD_DEPLOY CREATED", "CZD_DEPLOY ALREADY_PRESENT"):
                    raise StepFailure("DEPLOYMENT_RESULT_MISSING")
                result.update(status=markers[0].split()[1], path=DESTINATION,
                              commit=REVISION, branch=BRANCH, clean=True)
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

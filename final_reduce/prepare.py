"""Prepare a pinned benchmark snapshot on the Ascend test controller, without launching kernels."""
import json
import sys

from ssh_util import PodSSH


REMOTE = r'''
import json
import subprocess

container = 'deepep_test_ep64_94'
revision = '7cbde1b2080ff23eac3cfc1ac9e84dbf10784f7d'
prepare = r"""
set -eo pipefail
root=/workspace/final-reduce-6989
mkdir -p "$root"
cd "$root"
helper=/workspace/zzy/DeepGEMM-Ascend-public/scripts/megamoe_git.sh
gitcmd=(git)
if test -f "$helper"; then gitcmd=(bash "$helper"); fi
export GIT_TERMINAL_PROMPT=0
if ! test -d src/.git; then git init -q src; fi
"${gitcmd[@]}" -C src fetch --depth=1 https://github.com/WUHUastronaut/DeepGEMM-Ascend-public.git refs/heads/exp/final-reduce-readiness >fetch.log 2>&1 || { echo FETCH_FAILED; exit 2; }
test "$(git -C src rev-parse FETCH_HEAD)" = "$1"
git -C src checkout -q --detach "$1"
source /opt/deepgemm-ep64/etc/worker-env.sh
bash src/scripts/package_megamoe_run.sh "$root/src" "$1" "$EP64_PYTHON" "$root/cache" >build.log 2>&1 || { echo BUILD_FAILED; tail -n 4 build.log; exit 3; }
snap=$(tail -n 1 build.log)
test -d "$snap"
test -s "$snap.tar.gz"
printf '%s\n' "$snap" > snapshot.txt
echo "PACKAGE_READY $1"
"""
proc = subprocess.run(['timeout','-k','10','780','docker','exec',container,'bash','-lc',prepare,'prepare',revision],
                      stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=805)
print(json.dumps({'exit':proc.returncode,'stage':proc.stdout[-750:]}))
'''
result = PodSSH().run_python(0, REMOTE, timeout=835)
if not result.get('ok'):
    sys.exit('Controller preparation transport failed: ' + str(result.get('error', result.get('returncode'))))
report = json.loads(result['stdout'])
if report['exit'] or 'PACKAGE_READY' not in report['stage']:
    sys.exit(str(report))
print(report['stage'].strip())

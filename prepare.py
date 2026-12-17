from connection import jump
import subprocess as sp, tempfile, os, pathlib, hashlib
work='/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/work/ep64-4386490d'
def probe():
    return jump(r"""
for n in {57..64}; do
(
ssh -T -o BatchMode=yes -o ConnectTimeout=8 root@7.248.102.$n 'bash -s' 2>/dev/null <<'NODE' | sed "s/^/N$n /"
runc --root /run/pr3-portable-state list | awk '/deepep-tilexr-pr3/{print $1,$3}'
timeout 55 runc --root /run/pr3-portable-state exec deepep-tilexr-pr3 bash -c '
w=/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/work
for p in "$w" "$w/runtime.env.sh" "$w/TileXR/install" /tmp /run/pr3-ep32-build /etc/hccl_rootinfo.json /etc/hccn.conf; do
if test -w "$p"; then echo rw "$p"; elif test -r "$p"; then echo ro "$p"; else echo absent "$p"; fi; done
if test -r "$w/runtime.env.sh"; then source "$w/runtime.env.sh" >/dev/null 2>&1; fi
echo py $(command -v python3) compiler $(command -v g++) build $(command -v bisheng)
python3 -c "import torch,torch_npu;print(torch.__version__,torch_npu.__version__)" 2>/dev/null
' 2>/dev/null
echo exec_rc=$?
NODE
) &
done
wait
ssh -T -o BatchMode=yes root@7.248.102.57 'bash -s' <<'NODE'
python3 - <<'PY'
import json
for m in json.load(open('/run/deepep-tilexr-pr3/bundle/config.json'))['mounts']:
 if m['destination'].startswith(('/run','/share','/tmp','/opt','/work')):print('mount',m['source'],m['destination'],'ro' if 'ro' in m['options'] else 'rw')
PY
NODE
""")
def stage():
    url='https://github.com/LingquLab/DeepGEMM-Ascend.git'
    with tempfile.TemporaryDirectory() as td:
        for branch,sha in [('megamoe-comm-step-align','6bc6452d6f17374bff24a7558ff3b89c1beeefd5'),('urma-dispatch-fast-wqe-v2-sgl','fd2f5464e3a54dc46d51148019290728f1142bbe')]:
            def git(*args):
                return sp.run(['git','-c','http.'+url+'.sslVerify=false',*args],cwd=td,env=dict(os.environ,GIT_TERMINAL_PROMPT='0'),timeout=120,capture_output=True,check=True).stdout
            try:
                git('clone','--no-checkout','--depth','1','--branch','codex/'+branch,url,sha)
                assert git('-C',sha,'rev-parse','HEAD').decode().strip()==sha
                data=git('-C',sha,'archive','--format=tar.gz',sha)
                digest=hashlib.sha256(data).hexdigest()
                rc=jump(f"""ssh -T -o BatchMode=yes root@7.248.102.57 'umask 077; mkdir -p {work} && cd {work} && set -C && cat > {sha}.tar.gz && echo "{digest}  {sha}.tar.gz" | sha256sum -c -'""",120,data)
                print('transfer',sha,len(data),rc)
            except sp.CalledProcessError as err:
                print('git_rc',sha,err.returncode,next((k for k in ('Authentication failed','not found','timed out','Could not resolve','unable to access','could not read Username') if k.encode() in err.stderr),'other'))
if __name__=='__main__':
    probe()
    stage()

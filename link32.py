import os,pathlib,tempfile,subprocess as sp
def jump(script,timeout=50):
    creds=list((pathlib.Path(os.environ['LOCALAPPDATA'])/'GreenSSH').glob('ep64-*-8120.ssh.xml'))
    assert len(creds)==1
    host=creds[0].name.split('-')[1]
    with tempfile.TemporaryDirectory() as td:
        ask=pathlib.Path(td)/'ask.cmd'
        ask.write_text("""@echo off\r\npowershell.exe -NoProfile -NonInteractive -Command "$c=Import-Clixml -LiteralPath $env:EP_CRED; [Console]::WriteLine($c.GetNetworkCredential().Password)"\r\n""",encoding='ascii')
        env=dict(os.environ,SSH_ASKPASS=str(ask),SSH_ASKPASS_REQUIRE='force',DISPLAY='1',EP_CRED=str(creds[0]))
        r=sp.run(['ssh','-T','-p','8120','-o','StrictHostKeyChecking=yes','-o','NumberOfPasswordPrompts=1','-o','ConnectTimeout=12','root@'+host,'bash -s'],input=script.encode(),env=env,capture_output=True,timeout=timeout)
        print(r.stderr.decode(errors="replace").splitlines()[-1][:110] if r.returncode and r.stderr else "",r.stdout.decode(errors='replace').replace('\r','')[:3600])
        raise SystemExit(r.returncode)
prefix=r'''
set -e
base=$(ip -o -4 addr show bond0.700 | awk '{print $4}' | grep '\.53/' | head -1 | cut -d. -f1-3)
test -n "$base" || { echo no_bond; exit 1; }
node(){ local port=22 i=$1; shift; if [[ $i == 53 ]]; then port=2222; fi; ssh -T -o StrictHostKeyChecking=accept-new -o BatchMode=yes -o ConnectTimeout=7 -p "$port" root@$base.$i "$@"; }
'''

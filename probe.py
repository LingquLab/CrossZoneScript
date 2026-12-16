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
        print("jump_rc",r.returncode)
prefix=r'''
set +e
base=$(ip -o -4 addr show bond0.700 | awk '{print $4}' | grep '.53/' | head -1 | cut -d. -f1-3)
test -n "$base" || { echo no_bond; exit 1; }
node(){ local port=22 i=$1; shift; if [[ $i == 53 ]]; then port=2222; fi; ssh -T -o StrictHostKeyChecking=accept-new -o BatchMode=yes -o ConnectTimeout=7 -p "$port" root@$base.$i "$@"; }
'''
jump(prefix+r'''
for i in 65 66 67 68; do
echo node$i
node $i bash -s <<'NODE'
npu-smi info|grep -c 'No running'
docker ps -a --format '{{.Names}} {{.State}}'|grep -E 'deep_test_zzy|megamoe_hzy_p257'
docker exec deep_test_zzy bash -c 'ls -d /usr/local/Ascend/cann* /usr/local/python3*; which python3; ls /share/deepep-test-r207-*/workspace/urma-packet-probe-92a5508/deep_gemm/_C*.so; find /workspace -maxdepth 4 -name "_C*.so"|grep deep_gemm|head -2; df -h /dev/shm|tail -1'
NODE
echo rc=$?
done
''')

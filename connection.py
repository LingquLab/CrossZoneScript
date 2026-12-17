import base64, os, pathlib, re, subprocess, tempfile

def jump(script, timeout=100, payload=None):
    ps = "$c=Import-Clixml (Join-Path $env:LOCALAPPDATA 'GreenSSH/ep64-7.221.134.132-8120.ssh.xml'); [Console]::Write($c.GetNetworkCredential().Password)"
    enc = base64.b64encode(ps.encode('utf-16le')).decode()
    with tempfile.TemporaryDirectory() as td:
        ask = pathlib.Path(td)/'ask.cmd'
        ask.write_bytes(('@echo off\r\npowershell.exe -NoProfile -NonInteractive -EncodedCommand '+enc+'\r\n').encode('ascii'))
        env = dict(os.environ,SSH_ASKPASS=str(ask),SSH_ASKPASS_REQUIRE='force',DISPLAY='1')
        r = subprocess.run(['ssh','-T','-p','8120','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes','-o','PreferredAuthentications=password','-o','NumberOfPasswordPrompts=1','-o','ServerAliveInterval=30','root@7.221.134.132','bash -s' if payload is None else script],input=script.encode() if payload is None else payload,capture_output=True,env=env,timeout=timeout)
        for line in r.stdout.decode('ascii','ignore').splitlines()[:190]:
            print(re.sub('[^ -~]','',line)[:240])
        if r.returncode:
            print('ssh_rc',r.returncode)
        return r.returncode

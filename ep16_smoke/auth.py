from pathlib import Path
import re,os,shutil,subprocess,tempfile,sys,json,shlex
doc=Path('D:/project/moegaMoePod/环境信息/EP64-机器登录说明.md').read_text(encoding='utf-8-sig')
matches=list(dict.fromkeys(re.findall(r'密码\s*[:：]?\s*\x60([^\x60]+)\x60',doc)))
assert len(matches)==1,'documented jump password field is ambiguous or absent'
password=matches[0]
git=shutil.which('git');git_ssh=Path(git).resolve().parent.parent/'usr/bin/ssh.exe' if git else None
ssh=str(git_ssh) if git_ssh and git_ssh.is_file() else shutil.which('ssh')
assert ssh
def run_jump(remote,input_data=None,timeout=100):
    with tempfile.TemporaryDirectory(prefix='ep16-jump-auth-') as tmp:
        root=Path(tmp);helper=root/'prompt.py'
        helper.write_text("import os,sys\np=' '.join(sys.argv[1:]).lower()\nif 'password' not in p or '7.221.134.132' not in p: sys.exit(1)\nprint(os.environ['EP16_JUMP_AUTH'])\n",encoding='ascii')
        if git_ssh and git_ssh.is_file():
            ask=root/'ask.sh';ask.write_text('#!/bin/sh\nexec '+shlex.join([Path(sys.executable).as_posix(),helper.as_posix()])+' "$@"\n',encoding='utf-8',newline='\n')
        else:
            ask=root/'ask.cmd';ask.write_text('@echo off\n"'+sys.executable+'" "'+str(helper)+'" %*\n',encoding='utf-8')
        env=dict(os.environ,SSH_ASKPASS=ask.as_posix(),SSH_ASKPASS_REQUIRE='force',DISPLAY='ep16',EP16_JUMP_AUTH=password)
        argv=[ssh,'-T','-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=8','-o','ServerAliveInterval=15','-o','ServerAliveCountMax=3','-o','PreferredAuthentications=password','-o','PubkeyAuthentication=no','-o','NumberOfPasswordPrompts=1','-p','8120','root@7.221.134.132',remote]
        r=subprocess.run(argv,env=env,input=input_data,stdin=subprocess.DEVNULL if input_data is None else None,capture_output=True,timeout=timeout)
        if r.returncode:
            error=r.stderr.decode('utf-8',errors='replace').replace(password,'[redacted]')
            raise RuntimeError('jump command exit '+str(r.returncode)+': '+error[-600:])
        return r.stdout.decode('utf-8')

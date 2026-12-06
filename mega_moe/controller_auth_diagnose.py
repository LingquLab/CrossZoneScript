"""Read controller SSH policy and scoped authentication failure counters."""
import json
import logging
from pathlib import Path
import shlex
import sys
import time

from pod_common import connect

logging.disable(logging.CRITICAL)
sys.path.insert(0, str(Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8' / 'urma-bench/ssh-deps'))
for attempt in range(2):
    try:
        client = connect(0)
        break
    except Exception as exc:
        if type(exc).__name__ != 'AuthenticationException' or attempt:
            raise
        time.sleep(8)
source = r'''
import collections,json,os,pathlib,re,shutil,subprocess
report={'read_only':True,'npu_work_started':False}
sshd=shutil.which('sshd') or '/usr/sbin/sshd'
connection=os.environ.get('SSH_CONNECTION','').split()
args=[sshd,'-T']
if len(connection)==4:
 args+=['-C','user=root,addr='+connection[0]+',laddr='+connection[2]+',lport='+connection[3]]
p=subprocess.run(args,capture_output=True,text=True,timeout=10)
allowed={'pubkeyauthentication','passwordauthentication','kbdinteractiveauthentication','usepam','permitrootlogin','authenticationmethods','maxauthtries','maxstartups','persourcemaxstartups','logingracetime'}
report['policy_exit']=p.returncode
report['policy']={parts[0]:parts[1] for line in p.stdout.splitlines() if len(parts:=line.split(None,1))==2 and parts[0] in allowed}
p=subprocess.run(['journalctl','-u','sshd','-u','ssh','--since','-30 min','--no-pager','-n','1000','-o','cat'],capture_output=True,text=True,timeout=12)
report['journal_exit']=p.returncode
lines=p.stdout.splitlines()
source_ip=connection[0] if connection else None
scoped=[line for line in lines if source_ip and source_ip in line]
patterns={'password_rejected':r'Failed password','publickey_rejected':r'Failed publickey','password_accepted':r'Accepted password','publickey_accepted':r'Accepted publickey','pam_failure':r'pam_.*(fail|error)','account_locked':r'(account.*lock|pam_faillock|pam_tally)','auth_attempt_limit':r'(maximum authentication|Too many authentication)','connection_limit':r'(MaxStartups|drop connection|throttl)','policy_denied':r'(not allowed|not in Allow|listed in Deny|refused)'}
report['client_scoped_auth_counts']={name:sum(bool(re.search(pattern,line,re.I)) for line in scoped) for name,pattern in patterns.items()}
report['client_scoped_lines']=len(scoped)
report['journal_lines_in_window']=len(lines)
report['server_connection_limit_events']=sum(bool(re.search(patterns['connection_limit'],line,re.I)) for line in lines)
print(json.dumps(report))
'''
with client:
    stdin, out, err = client.exec_command(shlex.join(['python3', '-c', source]), timeout=35)
    stdin.close()
    raw, errors = out.read(16000), err.read(2048)
    assert out.channel.recv_exit_status() == 0 and not errors
    print(json.dumps(json.loads(raw)))

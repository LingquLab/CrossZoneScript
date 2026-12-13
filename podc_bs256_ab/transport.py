"""Green-PC operations through the existing bastion authentication; no server Git."""
from pathlib import Path
import hashlib,json,os,shlex,shutil,subprocess

WORK=Path('D:/7_server_check/crose-zone/podc-bs256-ab-948612e9')
ROOT='/home/hzy/test-runs/pr43-urma-bs256-ab-6ed077d-2141ad2-20261213'
CANN='/usr/local/Ascend/cann-9.3.0.P257'
COMMITS={'a':'6ed077d7fc75c46ca328fd1b08f9997caa4ca719','b':'2141ad22746e8f73b91269f172560acaf24e73aa'}
HOSTS=['7.248.102.'+str(n) for n in range(57,65)]

def ssh_program():
 p=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
 return str(p) if p.is_file() else shutil.which('ssh')

def run(argv,timeout=60,**kwargs):
 env=dict(os.environ,GIT_TERMINAL_PROMPT='0')
 p=subprocess.run(argv,capture_output=True,timeout=timeout,env=env,**kwargs)
 if p.returncode:raise RuntimeError(str(argv[0])+' failed: '+str(p.stderr)[-900:])
 return p.stdout

def jump(source,timeout=60):
 data=run([ssh_program(),'-T','-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8','-p','8120','root@7.221.134.132','python3 -'],timeout+15,input=source,text=True,encoding='utf-8',errors='replace')
 return json.loads(data)

def rpc(host,source,timeout=60):
 compile(source,'host_rpc','exec')
 wrapper='import subprocess,sys\np=subprocess.run('+repr(['ssh','-T','-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8','root@'+host,'python3 -'])+',input='+repr(source)+',capture_output=True,text=True,timeout='+str(timeout)+')\nsys.stdout.write(p.stdout)\nsys.stderr.write(p.stderr)\nraise SystemExit(p.returncode)\n'
 return jump(wrapper,timeout+10)

def inside(host,source,timeout=60):
 compile(source,'container_rpc','exec')
 argv=['docker','exec','-i','deepep_test','bash','-c','. '+CANN+'/set_env.sh >/dev/null 2>&1 && exec python3 -']
 wrapper='import subprocess,sys\np=subprocess.run('+repr(argv)+',input='+repr(source)+',capture_output=True,text=True,timeout='+str(timeout)+')\nsys.stdout.write(p.stdout)\nsys.stderr.write(p.stderr)\nraise SystemExit(p.returncode)\n'
 return rpc(host,wrapper,timeout+15)

def put_file(host,source,target):
 data=Path(source).read_bytes();digest=hashlib.sha256(data).hexdigest()
 stage=ROOT+'/staging/'+Path(source).name
 code='import pathlib,sys,hashlib,json\np=pathlib.Path('+repr(stage)+');p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(sys.stdin.buffer.read());assert hashlib.sha256(p.read_bytes()).hexdigest()=='+repr(digest)+'\nprint(json.dumps(dict(pass_=True)))\n'
 run([ssh_program(),'-T','-o','BatchMode=yes','-o','ConnectTimeout=8','-p','8120','root@7.221.134.132','python3 -c '+shlex.quote(code)],100,input=data)
 wrapper='import subprocess,json\np=subprocess.run('+repr(['ssh','-o','BatchMode=yes','root@'+host,'mkdir -p '+shlex.quote(str(Path(target).parent).replace('\\','/'))])+',capture_output=True,text=True,timeout=15);assert p.returncode==0\np=subprocess.run('+repr(['scp','-o','BatchMode=yes',stage,'root@'+host+':'+target])+',capture_output=True,text=True,timeout=80);assert p.returncode==0,p.stderr[-700:]\nprint(json.dumps(dict(pass_=True)))\n'
 jump(wrapper,100)

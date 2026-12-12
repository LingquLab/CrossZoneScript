"""本会话的绿区SSH传输；密码仅复用绿区本地既有记录。"""
import ast,json,os,pathlib,shlex,subprocess,tempfile
HOSTS=['7.248.102.'+str(i) for i in range(57,65)]
HELPER='using System;\nusing System.IO;\npublic class TaskAskPass {\n    public static int Main(string[] args) {\n        string prompt=string.Join(" ",args);\n        if(prompt.IndexOf("password",StringComparison.OrdinalIgnoreCase)<0) return 1;\n        string found=null;\n        foreach(string host in Environment.GetEnvironmentVariable("TASK_SSH_ALLOWED_HOSTS").Split(\',\')) if(prompt.Contains(host)) {found=host;break;}\n        if(found==null) return 1;\n        try {using(var f=new FileStream(Path.Combine(Environment.GetEnvironmentVariable("TASK_SSH_PROMPTS"),found),FileMode.CreateNew)) {}}\n        catch(IOException) {return 1;}\n        Console.WriteLine(Environment.GetEnvironmentVariable("TASK_SSH_LOGIN_PASSWORD"));\n        return 0;\n    }\n}'
class SessionSSH:
    def __init__(self,output):
        self.output=pathlib.Path(output);self.output.mkdir(parents=True,exist_ok=True)
    def __enter__(self):
        path=pathlib.Path.cwd()/'runs/greenpc-proxyjump-without-batchmode-20261212/1/execution/script.py'
        tree=ast.parse(path.read_text(encoding='utf-8'))
        self.secret=next(n.value.value for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='secret' for t in n.targets) and isinstance(n.value,ast.Constant) and isinstance(n.value.value,str))
        self.temporary=tempfile.TemporaryDirectory(prefix='pr3-green64-ssh-');self.root=pathlib.Path(self.temporary.name)
        source=self.root/'AskPass.cs';self.helper=self.root/'AskPass.exe';source.write_text(HELPER,encoding='utf-8')
        command="Add-Type -Path '"+str(source).replace("'","''")+"' -OutputAssembly '"+str(self.helper).replace("'","''")+"' -OutputType ConsoleApplication -ErrorAction Stop"
        with (self.output/'helper-build.log').open('wb') as log:
            r=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',command],stdin=subprocess.DEVNULL,stdout=log,stderr=log,timeout=25,creationflags=subprocess.CREATE_NO_WINDOW)
        if r.returncode or not self.helper.is_file():raise RuntimeError('SSH helper build failed; see green-local log')
        return self
    def __exit__(self,*unused):
        self.secret=None;self.temporary.cleanup()
    def run(self,host,script,label,timeout=120,args=None):
        if host not in HOSTS:raise ValueError('host outside authorized inventory')
        prompts=self.root/label;prompts.mkdir()
        out=self.output/(label+'.stdout');err=self.output/(label+'.stderr')
        env=os.environ.copy();env.update(SSH_ASKPASS=str(self.helper),SSH_ASKPASS_REQUIRE='force',DISPLAY='cross-zone-ssh',TASK_SSH_LOGIN_PASSWORD=self.secret,TASK_SSH_PROMPTS=str(prompts),TASK_SSH_ALLOWED_HOSTS=','.join(['7.221.134.132']+HOSTS))
        command=['ssh','-o','UpdateHostKeys=no','-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=8','-o','NumberOfPasswordPrompts=1','-o','ServerAliveInterval=15','-o','ServerAliveCountMax=2','-J','root@7.221.134.132:8120','root@'+host,shlex.join(['python3','-',*(args or [])])]
        with out.open('wb') as stdout,err.open('wb') as stderr:
            process=subprocess.Popen(command,env=env,stdin=subprocess.PIPE,stdout=stdout,stderr=stderr,creationflags=subprocess.CREATE_NO_WINDOW)
            try:process.communicate(input=script.encode('utf-8'),timeout=timeout)
            except subprocess.TimeoutExpired:
                subprocess.run(['taskkill.exe','/PID',str(process.pid),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=6,creationflags=subprocess.CREATE_NO_WINDOW)
                process.wait(timeout=4)
                raise RuntimeError('SSH task timeout; check green-local state before retrying')
        text=out.read_text(encoding='utf-8',errors='replace')
        try:last=json.loads(text.splitlines()[-1])
        except (ValueError,IndexError):last={}
        if process.returncode:
            detail=last.get('error') or last.get('detail') or err.read_text(encoding='utf-8',errors='replace')[-2000:]
            raise RuntimeError(str(detail)[-2400:].replace(self.secret,'[REDACTED]'))
        if not isinstance(last,dict) or not last:raise RuntimeError('SSH returned no structured result')
        return last

    def upload(self,host,source,remote,label,timeout=600):
        """在绿区内部上传固定归档；二进制不经蓝区返回。"""
        if host not in HOSTS:raise ValueError('host outside authorized inventory')
        source=pathlib.Path(source)
        prompts=self.root/label;prompts.mkdir()
        env=os.environ.copy();env.update(SSH_ASKPASS=str(self.helper),SSH_ASKPASS_REQUIRE='force',DISPLAY='cross-zone-ssh',TASK_SSH_LOGIN_PASSWORD=self.secret,TASK_SSH_PROMPTS=str(prompts),TASK_SSH_ALLOWED_HOSTS=','.join(['7.221.134.132']+HOSTS))
        executable=pathlib.Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/scp.exe'
        if not executable.is_file():raise RuntimeError('Windows OpenSSH scp is unavailable')
        command=[str(executable),'-o','UpdateHostKeys=no','-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=8','-o','NumberOfPasswordPrompts=1','-o','ServerAliveInterval=15','-o','ServerAliveCountMax=2','-J','root@7.221.134.132:8120',source.name,'root@'+host+':'+remote]
        with (self.output/(label+'.log')).open('wb') as log:
            process=subprocess.Popen(command,cwd=str(source.parent),env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
            try:rc=process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                subprocess.run(['taskkill.exe','/PID',str(process.pid),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=6,creationflags=subprocess.CREATE_NO_WINDOW);process.wait(timeout=4)
                rc=124
        if rc:
            message=(self.output/(label+'.log')).read_text(encoding='utf-8',errors='replace')[-1800:].replace(self.secret,'[REDACTED]')
            raise RuntimeError('SCP failed rc='+str(rc)+' '+message)

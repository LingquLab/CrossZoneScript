"""在绿区取得指定提交，只读验证 79 服务器的 MEM decoder 入口。"""
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile

REVISION = "95aefd0eaa6507bdb43c51f63f81a78d2126dddd"
HOST = "root@90.90.93.79"
RELATIVE = "dispatch/dispatch-release/tests/hardware/mem/read_decoder.py"
work = Path(tempfile.mkdtemp(prefix="mem-decoder79-", dir=Path.cwd()))
phase = "source"


def run(argv, timeout=35, input=None):
    result = subprocess.run(argv, input=input, capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=timeout)
    return result


try:
    # 源码仅由绿区访问 GitHub，日志留在当前任务目录，远端不访问外网。
    for command in (
        ["git", "init", str(work / "source")],
        ["git", "-C", str(work / "source"), "remote", "add", "origin", "https://github.com/Choasp/UBX.git"],
        ["git", "-C", str(work / "source"), "fetch", "--depth", "1", "origin", REVISION],
    ):
        result = run(command, 100)
        if result.returncode:
            raise RuntimeError("git preparation failed")
    result = run(["git", "-C", str(work / "source"), "show", REVISION + ":" + RELATIVE])
    assert result.returncode == 0
    source = work / "read_decoder.py"
    source.write_bytes(result.stdout.replace("\r\n", "\n").encode())
    source_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    phase = "ssh"
    options = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
               "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2"]
    result = run(["ssh", *options, HOST, "mktemp -d /tmp/ubx-mem-decoder-95aefd0-XXXXXX"], 25)
    if result.returncode:
        message = result.stderr.lower()
        reason = "authentication_failed" if "permission denied" in message else (
            "host_key_verification_failed" if "host key verification failed" in message else "ssh_failed")
        raise RuntimeError(reason)
    remote = result.stdout.strip()
    assert remote.startswith("/tmp/ubx-mem-decoder-95aefd0-") and len(remote.splitlines()) == 1
    local_arg = str(source)
    if os.name == "nt":
        converted = run(["cygpath", "-u", local_arg])
        assert converted.returncode == 0
        local_arg = converted.stdout.strip()
    phase = "upload"
    result = run(["scp", *options, local_arg, HOST + ":" + remote + "/read_decoder.py"], 35)
    assert result.returncode == 0, "scp failed"
    phase = "decoder"
    # 远端只读 proc，唯一写入为本任务的两份快照，不建立通信域或启动 NPU 任务。
    program = """
import hashlib, json, os, stat, subprocess, sys
from pathlib import Path
root=Path(ROOT)
script=root/'read_decoder.py'
assert hashlib.sha256(script.read_bytes()).hexdigest()==EXPECTED
node=Path('/proc/asdrv_ub/decoder')
result={'host':'90.90.93.79','revision':REVISION,'read_only':True,
        'npu_workload_launched':False,'directory':str(root),'node_exists':node.exists()}
if node.exists():
    s=node.stat()
    result['node_mode']=stat.filemode(s.st_mode)
    result['node_readable']=os.access(node,os.R_OK)
for name in ('before','after'):
    cmd=['python3',str(script),'--tag','readonly-'+name,'--output',str(root/(name+'.json'))]
    if name=='after':
        cmd+=['--before',str(root/'before.json')]
    p=subprocess.run(cmd,capture_output=True,text=True,timeout=15)
    data=json.loads((root/(name+'.json')).read_text())
    fields={'exit_code':p.returncode,'status':data['status'],
            'checked_at_utc':data['checked_at_utc'],'hostname':data['hostname'],'kernel':data['kernel'],
            'metadata':{k:data.get('metadata',{}).get(k) for k in
                        ('version','super_pod_size','mem_id','total_nonlinear_pa_num','update_cnt')},
            'counters':data.get('counters',{}),'warnings':data.get('warnings',[]),
            'entries':[{k:e.get(k) for k in ('remote_id','to_host','linear_val','onepath')}
                       for e in data.get('entries',[])[:64]]}
    if 'error' in data: fields['error']=data['error']
    if 'comparison' in data: fields['comparison']=data['comparison']
    result[name]=fields
    if p.returncode or data['status']!='ok':
        result['passed']=False
        print(json.dumps(result,ensure_ascii=False))
        sys.exit(1)
result['passed']=result['after']['comparison']['valid']
print(json.dumps(result,ensure_ascii=False))
sys.exit(0 if result['passed'] else 1)
"""
    program = "ROOT=" + repr(remote) + "\nEXPECTED=" + repr(source_sha) + "\nREVISION=" + repr(REVISION) + "\n" + program
    result = run(["ssh", *options, HOST, "python3 -"], 50, program)
    (work / "remote.stdout.json").write_text(result.stdout, encoding="utf-8")
    (work / "remote.stderr.log").write_text(result.stderr, encoding="utf-8")
    if not result.stdout.strip():
        raise RuntimeError("remote execution produced no summary")
    summary = json.loads(result.stdout)
    assert len(json.dumps(summary).encode()) < 16000
    if result.returncode != 0 or not summary.get("passed"):
        print(json.dumps(summary, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
    print(json.dumps(summary, ensure_ascii=False))
except Exception as error:
    print(json.dumps({"passed":False,"phase":phase,"revision":REVISION,
                      "error":str(error)[:180],"evidence_directory":str(work)},ensure_ascii=False),
          file=sys.stderr)
    sys.exit(1)

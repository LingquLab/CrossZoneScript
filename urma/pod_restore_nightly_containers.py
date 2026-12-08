"""核对八节点指定测试容器；仅可恢复明确的常驻shell/sleep命令，不初始化NPU。"""
import argparse
import concurrent.futures
import json
from pathlib import Path

from pod_transport import PodTransport

REMOTE=r'''
import json,subprocess,shlex,pathlib
name='deepep_test_zzy'
p=subprocess.run(['docker','inspect',name],capture_output=True,text=True,timeout=15)
if p.returncode:
 print(json.dumps({'status':'OBSERVED','container_present':False,'npu_test_run':False}))
else:
 data=json.loads(p.stdout)[0];state=data['State'];config=data['Config']
 entry=tuple(config.get('Entrypoint') or []);cmd=tuple(config.get('Cmd') or []);argv=entry+cmd
 safe=argv in {('/bin/bash',),('bash',),('/bin/sh',),('sh',),('sleep','infinity'),
  ('/bin/bash','-c','sleep infinity'),('/bin/sh','-c','sleep infinity'),('tail','-f','/dev/null')}
 known={'bash','/bin/bash','/usr/bin/bash','sh','/bin/sh','-c','-l','-i','-lc','--login','sleep','infinity','tail','-f','/dev/null','while','true','do','done',';','&&','exec','service','sshd','ssh','start','/usr/sbin/sshd','-D','-e','/usr/bin/sleep','/usr/bin/tail','1','10','60','3600','1000000','--','-n'}
 structure=[]
 for value in argv:
  try:words=shlex.split(value,punctuation_chars=True)
  except (ValueError,TypeError):
   try:words=list(shlex.shlex(value,posix=True,punctuation_chars=True))
   except ValueError:words=[]
  structure.append([word if word in known else '<unrecognized>' for word in words[:32]])
 before=state['Running'];started=False
 if RESTORE and not before and safe:
  p=subprocess.run(['docker','start',name],capture_output=True,text=True,timeout=20)
  started=p.returncode==0
 p=subprocess.run(['docker','inspect','--format','{{.State.Running}}',name],capture_output=True,text=True,timeout=15)
 running=p.returncode==0 and p.stdout.strip()=='true'
 report=dict(status='OBSERVED',container=name,container_present=True,running_before=before,running=running,
  argv_structure=structure,entrypoint_basename=pathlib.Path(entry[0]).name if entry else None,
  safe_idle_command=safe,start_requested=bool(RESTORE and not before and safe),start_succeeded=started,
  exit_code=state.get('ExitCode'),oom_killed=state.get('OOMKilled'),entrypoint_tokens=len(entry),cmd_tokens=len(cmd),
  npu_test_run=False,npu_initialized=False)
 print(json.dumps(report))
'''


def main(args):
    work=Path.cwd()/'nightly-container-readiness';transport=PodTransport(args,work)
    body='RESTORE='+repr(args.get('restore_idle',False))+'\n'+REMOTE
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        rows=list(pool.map(lambda node:transport.call(node,body,75,'container-check'),range(8)))
    report=dict(scope='container inspection and optional restoration of exact idle commands only; no NPU initialization',
                status='OBSERVED',nodes=rows,all_running=all(row.get('running') for row in rows),npu_test_run=False)
    (work/'summary.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
    return 0


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))))

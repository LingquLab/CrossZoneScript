"""No hardware: shared-path copies and complete generated remote scripts."""
import ast,contextlib,hashlib,io,json,tempfile
from pathlib import Path
from unittest.mock import patch
import deploy_host,prepare_bastion,run,diagnostics


def main():
 for p in Path(__file__).parent.glob('*.py'):ast.parse(p.read_text(),filename=str(p))
 with tempfile.TemporaryDirectory() as directory:
  root=Path(directory);(root/'worker.py').write_text('prepared')
  digest=hashlib.sha256((root/'worker.py').read_bytes()).hexdigest()
  cfg=dict(script_hashes={'worker.py':digest},builds={'faststart':dict(existing_artifacts_reused=True,native_sha256='baseline')});(root/'deployment-input.json').write_text(json.dumps(cfg))
  calls=[]
  def command(argv,timeout=30):
   calls.append(argv)
   if argv[1]=='inspect':return json.dumps([dict(State=dict(Running=True),HostConfig=dict(NetworkMode='host'),Id='existing')])
   if '-c' in argv and 'import hashlib,pathlib;' in argv[-1]:
    code=argv[-1];ast.parse(code)
    with contextlib.redirect_stdout(io.StringIO()) as out:exec(code,{})
    return out.getvalue()
   if str(root/'verify_server.py') in argv[-1]:return json.dumps(dict(pass_=True))
   return '{}'
  with patch.object(deploy_host,'ROOT',root),patch.object(deploy_host,'command',side_effect=command),contextlib.redirect_stdout(io.StringIO()):deploy_host.main()
  assert not any(c[:2]==['docker','cp'] for c in calls),'Do not docker cp onto a visible shared file'
  calls.clear()
  def sync_command(argv,timeout):
   calls.append(argv)
   if argv[0]=='ssh':
    import shlex
    ast.parse(shlex.split(argv[-1])[-1]);return '[]'
   raise AssertionError('Shared file must not be copied again')
  with patch.object(prepare_bastion,'ROOT',root),patch.object(prepare_bastion,'command',side_effect=sync_command):prepare_bastion.sync('host',['worker.py'])
  assert len(calls)==2
  calls.clear()
  def reject_storage(argv,timeout):
   calls.append(argv);raise AssertionError('Insufficient original test storage')
  with patch.object(prepare_bastion,'ROOT',root),patch.object(prepare_bastion,'command',side_effect=reject_storage):
   try:prepare_bastion.sync('host',['worker.py'])
   except AssertionError:pass
   else:raise AssertionError('Low space must stop before copying')
  assert len(calls)==1 and calls[0][0]=='ssh'
  for module in [run,diagnostics]:
   def jump(source,timeout):ast.parse(source);return dict(pass_=True)
   with patch.object(module,'jump',side_effect=jump),contextlib.redirect_stdout(io.StringIO()):
    if module is run:
     with patch.object(run,'WORK',root):assert run.main()==0
    else:diagnostics.main()
 tree=ast.parse(Path(prepare_bastion.__file__).read_text())
 assignment=next(n for n in ast.walk(tree) if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='host_code' for t in n.targets))
 source=eval(compile(ast.Expression(assignment.value),'<host-template>','eval'),dict(ROOT=Path('/share/task'),build_files=['file.py'],CANN='/usr/local/Ascend/cann'))
 ast.parse(source)
 print(json.dumps(dict(pass_=True,npu_initialized=False,checks=['baseline reused without archive','low space stops before copying','all modules parse','shared container paths skip docker cp','shared host paths skip scp','build host template parses','run and diagnostic remote commands parse'])))

if __name__=='__main__':main()

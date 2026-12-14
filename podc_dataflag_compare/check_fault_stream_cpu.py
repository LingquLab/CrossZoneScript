"""No remote systems: exercise metadata, all 16 binary streams, archive checks and ZIP."""
from pathlib import Path
from unittest.mock import patch
import contextlib,io,json,subprocess,sys,tempfile,zipfile
import stream_fault


def main():
 real_run=subprocess.run
 with tempfile.TemporaryDirectory() as directory:
  root=Path(directory)/'task';work=Path(directory)/'pc';folder=root/'results'/stream_fault.RUN;folder.mkdir(parents=True);work.mkdir()
  for node in range(8):
   (folder/('node'+str(node)+'-worker.log')).write_bytes(b'worker\0\1\n')
   (folder/('host-node'+str(node)+'-ownership-monitor.json')).write_text('[]')
  (folder/'rank0000-error.txt').write_text('sample traceback\n')
  (root/'retry-state.json').write_text(json.dumps(dict(active_run=stream_fault.RUN,stage='stopped_kernel_execution_failure_suspected',commits={'dataflag':'test-commit','faststart':'baseline'},cases=[dict(bs=256),dict(bs=512)])))
  (root/'fault-manifest.json').write_text(json.dumps(dict(run_id=stream_fault.RUN)))
  def local_command(host,argv):
   assert host in stream_fault.HOSTS
   source=argv[-1]
   if argv[0]=='python3':
    source=source.replace('["docker","exec","deepep_test","python3","-c",code]',repr([sys.executable,'-c'])[:-1]+',code]')
    source=source.replace('["python3","-c",code]',repr([sys.executable,'-c'])[:-1]+',code]')
   return [sys.executable,'-c',source]
  def local_jump(source,timeout):
   p=real_run([sys.executable,'-c',source],capture_output=True,text=True,timeout=timeout,check=True)
   return json.loads(p.stdout)
  with patch.object(stream_fault,'ROOT',str(root)),patch.object(stream_fault,'WORK',work),patch.object(stream_fault,'ssh_command',side_effect=local_command),patch.object(stream_fault,'jump',side_effect=local_jump),contextlib.redirect_stdout(io.StringIO()) as capture:
   assert stream_fault.main()==0
  result=json.loads(capture.getvalue());assert result['pass_'] and result['component_count']==16
  assert result['files']==16*17 and result['rank_tracebacks']==16
  assert result['source_metadata'][0]['host']=='7.248.102.57' and isinstance(result['source_metadata'][0]['host_logs'],dict)
  assert result['test_relaunched'] is False and result['remote_files_written'] is False
  archive=Path(result['pc_archive'])
  with zipfile.ZipFile(archive) as check:assert check.testzip() is None and len(check.namelist())==18
  target=archive.parent
  assert all((target/('node'+str(n)+'-'+component+'.tar.gz')).is_file() for n in range(8) for component in ['container','host_logs'])
 print(json.dumps(dict(pass_=True,npu_initialized=False,remote_commands_executed=False,checks=['endpoint vs host log metadata','all 16 binary component streams','file counts and required logs','SHA256 and ZIP CRC','18 bundle members','no remote writes or NPU replay'])))

if __name__=='__main__':main()

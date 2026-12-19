# Copyright (c) 2026 TileXR Project.
# 等待当前验证结束，将编排日志和远端任务报告归档到绿区本地；只回传保存位置及校验信息。
import argparse
import datetime
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import time

parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
job=args['job_id'];revision=args['revision']
assert job=='b842e680-85cf-4dcd-84e1-1d6e514f605f' and revision=='5f16f81befb34e08111852e2a9532929a0f0db4b'
state=Path.cwd();source=state/('job-b842e680-validation-'+revision[:12])
base=Path('D:/work/TileXR-results')/job/revision[:12]
stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
destination=base/('capture-'+stamp);destination.mkdir(parents=True)
manifest=dict(job_id=job,revision=revision,saved_at_utc=stamp,results_pushed_to_tilexr=False,
              destination=str(destination),orchestration_terminal=False,remote_archive_status='NOT_ATTEMPTED')
deadline=time.monotonic()+3000
stages=['jb842-reuse-build','jb842-executable-modes','jb842-qualification','jb842-pure-small',
        'jb842-hybrid-small','jb842-control-small','jb842-ports-fullmesh','jb842-ports-hybrid']
while time.monotonic()<deadline:
    terminal=(source/(stages[-1]+'-stdout.log')).is_file()
    failed=None
    for name in stages:
        stderr=source/(name+'-stderr.log');stdout=source/(name+'-stdout.log')
        if stderr.is_file() and 'Traceback (most recent call last)' in stderr.read_text(errors='replace'):
            terminal=True;failed=name;break
        if stdout.is_file():
            for line in stdout.read_text(errors='replace').splitlines():
                try: value=json.loads(line)
                except ValueError: continue
                if value.get('status') in ('FAIL','NO_SUMMARY','UNKNOWN'):
                    terminal=True;failed=name;break
        if failed:break
    if terminal:
        manifest.update(orchestration_terminal=True,failed_stage=failed);break
    time.sleep(5)
if source.is_dir():shutil.copytree(source,destination/'orchestration')
if not manifest['orchestration_terminal']:
    manifest['remote_archive_status']='WAIT_TIMED_OUT'
else:
    key=Path('D:/work/盘古训练关键问题/pem/public_huabei3_fp8.pem');assert key.is_file()
    # 二进制边界标记之前允许登录 banner；tar 数据只在绿区主机之间传输并保存。
    code=r'''import io,json,os,sys,tarfile
from pathlib import Path
root=Path('/home/ma-user/modelarts/user-job-dir/clock/urma8p-5f16f81befb3')
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip()=='3ebfaddc-a148-426e-8783-08d4637690de'
directories=[root/'smoke-512-jb842-pure-small',root/'smoke-65540-jb842-hybrid-small',root/'smoke-65540-jb842-control-small',
             root/'ports-fullmesh-jb842-ports-fullmesh',root/'ports-hybrid-jb842-ports-hybrid']
alive=[]
for directory in directories:
 ledger=directory/('launch.json' if directory.name.startswith('ports-') else 'processes.json')
 if not ledger.is_file():continue
 value=json.loads(ledger.read_text())
 for rank,pid in enumerate(value.get('pids',[])):
  proc=Path('/proc')/str(pid)
  try:
   argv=(proc/'cmdline').read_bytes().split(bytes([0]))
   if argv and argv[0].decode(errors='replace')==value.get('binary') and (proc/'fd/1').resolve()==directory/('rank'+str(rank)+'.log'):
    alive.append(pid)
  except OSError:pass
for proc in Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 try:
  raw=(proc/'cmdline').read_bytes()
  if str(root).encode() in raw and b'jb842' in raw and (b'run_alltoall8_port_check.py' in raw or b'run_port_screen' in raw):alive.append(int(proc.name))
 except OSError:pass
if alive:
 print('__TILEXR_ARCHIVE_STATUS__'+json.dumps(dict(status='RUNNING',owned_process_count=len(set(alive)))))
 raise SystemExit(0)
files=[]
for name in ('build-manifest.json','build.log','job-b842e680-hccl-tool-build.log','job-b842e680-hccl-qualification.log',
             'qualification-job-b842e680/attempt.json','port-screen-fullmesh-jb842-ports-fullmesh.log','port-screen-hybrid-jb842-ports-hybrid.log'):
 path=root/name
 if path.is_file() and not path.is_symlink():files.append(path)
for directory in directories:
 if directory.is_dir():files.extend(p for p in directory.rglob('*') if p.is_file() and not p.is_symlink())
files=sorted(set(files));assert len(files)<=5000
assert sum(p.stat().st_size for p in files)<=256*1024*1024
assert all(p.stat().st_size<=64*1024*1024 and p.resolve().is_relative_to(root.resolve()) for p in files)
file_index=[dict(path=str(p.relative_to(root)),bytes=p.stat().st_size) for p in files]
sys.stdout.buffer.write(b'__TILEXR_RESULTS_TGZ_V1__\n');sys.stdout.buffer.flush()
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|gz') as archive:
 for path in files:archive.add(path,arcname=str(path.relative_to(root)),recursive=False)
 payload=json.dumps(dict(job_id='b842e680-85cf-4dcd-84e1-1d6e514f605f',files=file_index),indent=2).encode()
 info=tarfile.TarInfo('export-index.json');info.size=len(payload);info.mode=0o600;archive.addfile(info,io.BytesIO(payload))
'''
    ssh=['ssh','-T','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=10',
         '-i',str(key),'-p','30851','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com','python3 -']
    while time.monotonic()<deadline:
        try:result=subprocess.run(ssh,input=code.encode(),capture_output=True,timeout=100)
        except subprocess.TimeoutExpired:
            manifest['remote_archive_status']='TRANSFER_TIMED_OUT';break
        (destination/'archive-transfer-stderr.log').write_bytes(result.stderr)
        if result.returncode:
            manifest.update(remote_archive_status='UNAVAILABLE',ssh_exit=result.returncode);break
        marker=b'__TILEXR_RESULTS_TGZ_V1__\n'
        before,separator,payload=result.stdout.partition(marker)
        if separator:
            assert len(before)<=16384 and payload.startswith(b'\x1f\x8b') and len(payload)<=256*1024*1024
            archive_path=destination/'remote-results.tar.gz';archive_path.write_bytes(payload)
            extracted=destination/'remote';extracted.mkdir()
            with tarfile.open(fileobj=io.BytesIO(payload),mode='r:gz') as archive:
                members=archive.getmembers();assert len(members)<=5001
                assert sum(m.size for m in members)<=257*1024*1024
                for member in members:
                    path=Path(member.name)
                    assert not path.is_absolute() and '..' not in path.parts and (member.isfile() or member.isdir())
                archive.extractall(extracted,members=members)
            manifest.update(remote_archive_status='SAVED',archive=str(archive_path),
                archive_sha256=hashlib.sha256(payload).hexdigest(),remote_file_count=len(members),archive_bytes=len(payload))
            break
        if b'__TILEXR_ARCHIVE_STATUS__' not in result.stdout:
            manifest['remote_archive_status']='NO_ARCHIVE_MARKER';break
        time.sleep(5)
    else:manifest['remote_archive_status']='REMOTE_STILL_RUNNING'
files=[p for p in destination.rglob('*') if p.is_file()]
manifest.update(local_file_count=len(files),local_bytes=sum(p.stat().st_size for p in files))
(destination/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(dict(stage='green_local_results_saved',status=manifest['remote_archive_status'],
    destination=str(destination),manifest=str(destination/'manifest.json'),local_file_count=manifest['local_file_count'],
    local_bytes=manifest['local_bytes'],archive_sha256=manifest.get('archive_sha256'),results_pushed_to_tilexr=False)),flush=True)

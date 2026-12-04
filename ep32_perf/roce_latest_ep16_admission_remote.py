"""Verify existing captured input and execute CPU-only original admission; never bootstrap NPU."""
import pathlib,json,subprocess,os,hashlib,tarfile,io,time,datetime
R=pathlib.Path('/root/deepep-build-validation/roce-latest-2cc9e6f-ep16-admission-host79-v1');assert not R.exists(),'Inspect saved admission receipt before replay'
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 try:
  cmd=(proc/'cmdline').read_bytes().decode(errors='replace')
  assert 'test_ep_low_latency.py' not in cmd,'Formal device test active; defer CPU compilation'
 except (OSError,PermissionError):pass
R.mkdir();assert hashlib.sha256(ARCHIVE).hexdigest()==ARCHIVE_SHA
with tarfile.open(fileobj=io.BytesIO(ARCHIVE),mode='r:gz') as tar:
 for member in tar:
  assert not pathlib.PurePosixPath(member.name).is_absolute() and '..' not in pathlib.PurePosixPath(member.name).parts and not member.issym() and not member.islnk()
 tar.extractall(R/'source')
affinity=sorted(os.sched_getaffinity(0));os.sched_setaffinity(0,affinity[-2:]);os.nice(15)
P=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5abd8cb157e1-host79-v1')
def occupancy(name):
 p=subprocess.run(['/usr/bin/python3',str(P/'check_npu_status.py'),str(P/'env_list.json'),'--wait-timeout','1','--interval','1'],capture_output=True,text=True,timeout=30);(R/(name+'.json')).write_text(p.stdout+p.stderr);return p.returncode
pre=occupancy('occupancy-before');dataset='/root/tilexr-build-validation/ep16-deepep-input-b0406146962c-host79-v1/logical-inputs';command=['/usr/bin/python3',str(R/'source/tests/hardware/roce_ep16_admission.py'),'--dataset',dataset]
p=subprocess.run(command,capture_output=True,text=True,timeout=120);(R/'process.stdout').write_text(p.stdout);(R/'process.stderr').write_text(p.stderr);assert p.returncode==0,'CPU admission or fixture verification failed; inspect saved logs'
r=json.loads(p.stdout);assert r['status']=='EP16_RDMA_UNSUPPORTED_HOST_ADMISSION' and r['logical_sha256']=='53c4d760eeed2dcb56bbc94748707b0907dd353539cf262bc428dabc82460de9' and r['native_binding_invoked'] is False and r['device_launch'] is False
post=occupancy('occupancy-after');r.update(host='90.90.93.79',sample_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat(),adapter_revision='a68cb98e29b5bceea001487b0842c17369e4abd3',root=str(R),occupancy_before_exit=pre,occupancy_after_exit=post,bootstrap=False,installed_wheel_built=False,source_archive_sha256=ARCHIVE_SHA)
(R/'result.json').write_text(json.dumps(r,indent=2));print(json.dumps(r,separators=(',',':')))
